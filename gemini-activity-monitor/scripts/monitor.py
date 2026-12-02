"""Read-only activity monitor for the Antigravity desktop app. Python stdlib only."""

import argparse
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

DEFAULT_DATA = Path.home() / ".gemini" / "antigravity"
TRANSCRIPT = Path(".system_generated/logs/transcript_full.jsonl")
TAIL_BYTES = 4 * 1024 * 1024
DEFAULT_QUIET = 30
COLORS = {
    "ok": "#11634a",
    "live": "#225a91",
    "warn": "#915b06",
    "late": "#a04408",
    "stalled": "#b32b39",
    "bad": "#a13437",
    "muted": "#546372",
}
TOOL_NAMES = {
    "read_file": "Read file",
    "view_file": "Read file",
    "edit_file": "Edit file",
    "write_to_file": "Write file",
    "write_file": "Write file",
    "replace_file_content": "Edit file",
    "multi_replace_file_content": "Edit file",
    "run_command": "Run command",
    "command_status": "Check command status",
    "list_dir": "List directory",
    "update_focus": "Update task steps",
    "search_web": "Search the web",
    "grep_search": "Find text",
    "notify_user": "Send notification",
}


def epoch(value):
    try:
        value = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).timestamp()
    except (ValueError, TypeError, OverflowError):
        return None


HTTP_CAUSES = {
    400: "Service rejected the request",
    401: "Authentication failed",
    403: "Service denied access",
    408: "Request timed out",
    413: "Request is too large",
    429: "Service rate limit reached",
    500: "Internal service error",
    502: "Bad gateway",
    503: "Service unavailable",
    504: "Gateway timed out",
}
HTTP_CODE = re.compile(
    r"\b(?:https?(?:/\d(?:\.\d)?)?(?:\s+(?:error|status(?:\s+code)?))?|status(?:\s+code)?)"
    r"[\s:=\"']+(?P<code>[45]\d{2})\b", re.I
)
ATTEMPT = re.compile(r"\battempt\s*[:#]?\s*(\d{1,4})\b", re.I)
RETRY = re.compile(r"\b(?:retrying|will retry|scheduling (?:a )?retry|retry scheduled)\b", re.I)
NO_RETRY = re.compile(r"\b(?:not (?:currently )?retrying|never retrying|no retry scheduled|retrying (?:is )?disabled)\b", re.I)
PROGRESS_KINDS = {"input", "tool", "reply", "progress", "tool_result", "tool_warning"}


def error_label(message):
    text = message.lower().replace("_", " ")
    for needle, title in (
        ("unexpected eof", "Response stream ended early (EOF)"),
        ("forcibly closed", "Remote host closed the connection"),
        ("connection reset", "Connection reset"),
        ("connection refused", "Connection refused"),
        ("no such host", "Host name lookup failed"),
        ("name resolution", "Host name lookup failed"),
        ("timed out", "Request timed out"),
        ("timeout", "Request timed out"),
        ("deadline exceeded", "Request timed out"),
        ("resource exhausted", "Service quota or capacity reached"),
        ("quota exceeded", "Service quota or capacity reached"),
        ("rate limit", "Service rate limit reached"),
        ("too many requests", "Service rate limit reached"),
        ("unauthenticated", "Authentication failed"),
        ("permission denied", "Service denied access"),
        ("service unavailable", "Service unavailable"),
        ("context canceled", "Request canceled"),
        ("context cancelled", "Request canceled"),
        ("eof", "Connection ended early (EOF)"),
    ):
        if needle in text:
            return title
    http = HTTP_CODE.search(text)
    return HTTP_CAUSES.get(int(http["code"]), "Service returned an HTTP error") if http else "Antigravity reported an execution error"


def event(at, kind, label, detail=""):
    return {"at": at, "kind": kind, "label": label, "detail": detail}


def describe_step(row):
    """Return only status metadata. Prompts, model reasoning and commands stay out of the UI."""
    kind = str(row.get("type") or "")
    status = str(row.get("status", "")).upper()
    at = epoch(row.get("created_at"))
    body = row.get("content") or ""
    if not isinstance(body, str):
        body = ""
    if kind in ("GENERIC", "ERROR_MESSAGE", "SYSTEM_MESSAGE") and any(
        str(value).strip().lower().rstrip(".") in ("user canceled agent execution", "user cancelled agent execution")
        for value in (body, row.get("error"))
    ):
        return event(at, "cancel", "User canceled execution")
    if kind == "SYSTEM_MESSAGE":
        return None
    if status in ("CANCELED", "CANCELLED") or kind in ("CANCEL", "CANCELED", "CANCELLED"):
        return event(at, "cancel", "Execution canceled")
    if waits_for_input(status) or waits_for_input(kind):
        return event(at, "waiting", "Waiting for input")
    if status in ("RETRYING", "RETRY_SCHEDULED") or kind in ("RETRY", "RETRYING", "RETRY_SCHEDULED"):
        return event(at, "retry", "Retry recorded")
    if kind == "ERROR_MESSAGE" or status in ("ERROR", "FAILED"):
        err = str(row.get("error") or body)
        attempt = ATTEMPT.search(err)
        http = HTTP_CODE.search(err)
        parts = []
        if http:
            parts.append("HTTP " + http["code"])
        if attempt:
            parts.append("Attempt " + attempt[1])
        item = event(at, "error", error_label(err), " · ".join(parts))
        item["retry_recorded"] = bool((attempt and int(attempt[1]) > 1) or (RETRY.search(err) and not NO_RETRY.search(err)))
        return item
    if kind == "USER_INPUT":
        return event(at, "input", "Request received")
    if kind == "PLANNER_RESPONSE":
        calls = row.get("tool_calls") or []
        if isinstance(calls, list) and calls:
            names = []
            for call in calls:
                if not isinstance(call, dict):
                    continue
                name = str(call.get("name", ""))
                pretty = TOOL_NAMES.get(name, "Other tool")
                if pretty not in names:
                    names.append(pretty)
            return event(at, "tool", "Tool call started", ", ".join(names[:4]))
        if body.strip() and status == "DONE":
            tokens = row.get("output_tokens")
            return event(
                at,
                "reply",
                "Reply received",
                f"{tokens:,} output tokens" if isinstance(tokens, int) else "",
            )
        if status == "DONE":
            return event(at, "progress", "Model step finished")
    if kind == "GENERIC":
        if body.strip().lower() in ("heartbeat", "keepalive", "keep-alive"):
            return None
        completed = re.search(r"Completed At:\s*(\S+)", body[:750])
        if completed:
            at = epoch(completed[1]) or at
        rc = re.search(r"^Command exited with code[ \t]+(-?\d{1,10})\.?\s*$", body[:1800], re.I | re.M)
        if rc:
            return event(
                at,
                "tool_result" if rc[1] == "0" else "tool_warning",
                "Command finished" if rc[1] == "0" else "Command returned a nonzero exit code",
                "Exit code " + rc[1],
            )
        if "running as a background task" in body[:650].lower():
            return event(at, "tool_result", "Background task started")
        if completed or (status == "DONE" and body.strip()):
            return event(at, "tool_result", "Tool result received")
    return None


def read_events(path):
    size = path.stat().st_size
    with path.open("rb") as f:
        if size > TAIL_BYTES:
            f.seek(-TAIL_BYTES, 2)
            f.readline()
        lines = f.read().splitlines()
    events = []
    calls = 0
    turn_at = None
    previous_planner_error = None
    for line in lines:
        try:
            row = json.loads(line)
        except (ValueError, UnicodeDecodeError):
            continue
        if not isinstance(row, dict):
            continue
        if row.get("type") == "USER_INPUT":
            turn_at = epoch(row.get("created_at"))
            events.clear()
            calls = 0
        item = describe_step(row)
        # Antigravity logs a failed planner step followed by an ERROR_MESSAGE
        # wrapping the same error with the actual attempt number.
        err = row.get("error")
        if (item and row.get("type") == "ERROR_MESSAGE" and previous_planner_error
                and isinstance(err, str) and previous_planner_error in err and events):
            events[-1] = item
        elif item:
            events.append(item)
        previous_planner_error = (
            err if row.get("type") == "PLANNER_RESPONSE" and item
            and item["kind"] == "error" and isinstance(err, str) else None
        )
        if isinstance(row.get("tool_calls"), list):
            calls += len(row["tool_calls"])
    return events, calls, turn_at, size > TAIL_BYTES and turn_at is None


def waits_for_input(state):
    return any(marker in state for marker in (
        "WAITING_FOR_USER", "WAITING_FOR_INPUT", "AWAITING_INPUT", "AWAITING_USER", "INPUT_REQUIRED",
        "WAITING_FOR_APPROVAL", "AWAITING_APPROVAL", "PENDING_APPROVAL", "APPROVAL_REQUIRED",
    ))


def classify(row, events, now, quiet, service, progress):
    raw = str(row.get("status") or "").upper().removeprefix("CASCADE_RUN_STATUS_")
    last = events[-1] if events else {}
    last_kind = last.get("kind")
    if raw in ("CANCELED", "CANCELLED", "STOPPED") or row.get("killed"):
        return "muted", "Stopped", "Antigravity recorded a cancellation or stop."
    if raw in ("ERROR", "FAILED"):
        return "bad", "Failed", "Antigravity marked the run as failed."
    if last_kind == "cancel":
        return "muted", "Stopped", "The last event in this turn records a cancellation."
    if raw in ("DONE", "COMPLETED") and not row.get("not_fully_idle"):
        if last_kind == "reply":
            return "ok", "Turn complete", "The model replied and the index marks the run complete."
        return "muted", "Run ended", "The index marks the run complete. The available events do not confirm a final reply."
    if waits_for_input(raw) or (last_kind == "waiting" and raw in ("RUNNING", "RETRYING", "WAITING")):
        return "warn", "Waiting for input", "Antigravity is waiting for input or approval."
    if raw in ("PENDING", "QUEUED", "STARTING"):
        return "live", raw.title(), "The conversation index reports this stage. Model execution has yet to be confirmed."
    if raw in ("WAITING_FOR_TOOL", "AWAITING_TOOL"):
        return "live", "Waiting for tool", "The conversation index explicitly reports a tool wait."
    if raw == "WAITING":
        return "warn", "Waiting", "The index reports a wait. The reason is unspecified."
    if raw in ("RUNNING", "RETRYING"):
        if service is False:
            return "warn", "Service not detected", "The index still reports activity. The language service was absent at the last process check."
        last_at = last.get("at")
        recent_event = last_at is not None and 0 <= now - last_at < quiet
        if raw == "RETRYING" or (recent_event and (last_kind == "retry" or last.get("retry_recorded"))):
            return "late", "Retry recorded", "Antigravity recorded a retry or a subsequent attempt."
        if last_kind == "error" and recent_event:
            return "late", "Recent error", last["label"] + ". The index still reports activity."
        if progress is None or not events:
            return "muted", "Activity unverified", "The index reports activity. There is insufficient current-turn event history to assess progress."
        elapsed = max(0, int(now - progress))
        if elapsed >= quiet:
            note = f"No new progress recorded for {elapsed // 60}m {elapsed % 60}s."
            if last_kind == "error":
                note += f" Latest error: {last['label']}."
            elif last_kind == "tool":
                note += " A tool call is on record. Its result has yet to appear."
            elif last_kind == "input":
                note += " The request was received. No model or tool progress is recorded yet."
            note += " The index still reports activity. The log provides no confirmation of a stop."
            if elapsed >= 6 * quiet:
                return "stalled", "Possibly stalled", note
            if elapsed >= 3 * quiet:
                return "late", "Still no progress", note
            return "warn", "No progress", note
        if last_kind == "tool":
            return "live", "Running tool", "A tool call was recorded. Its result is pending."
        if last_kind == "tool_result" and last["label"] == "Background task started":
            return "live", "Background tool started", "A tool reported starting a background task. Its outcome is pending."
        if last_kind == "input":
            return "live", "Awaiting first progress", "The request was received. The first model or tool event is pending."
        return "live", "Running", "The index reports activity and the last recorded progress is recent."
    if raw in ("IDLE", "DONE", "COMPLETED"):
        if row.get("not_fully_idle"):
            return "warn", "Background activity", "The index marks the main conversation idle and background activity outstanding."
        if last_kind == "error":
            return "bad", "Stopped after an error", "The index is idle and the last recorded event was an execution error."
        if last_kind == "reply":
            return "ok", "Turn complete", "The model has replied and the main conversation is idle."
        if last_kind == "waiting":
            return "muted", "Idle", "The index is idle. The last event requested input. Its current disposition is unknown."
        return "muted", "Idle", "The index is idle. The available events do not confirm the outcome of this turn."
    return "muted", "Status unknown", "Antigravity reported an unrecognized state."


class Reader:
    def __init__(self, data_dir):
        self.home = Path(data_dir)
        self.cache = {}
        self.proc_checked = 0
        self.proc_live = None

    def conversations(self, selected=None, include_titles=True):
        uri = (self.home / "conversation_summaries.db").resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
            db.row_factory = sqlite3.Row
            cols = {r[1] for r in db.execute("pragma table_info(conversation_summaries)")}
            required = {"conversation_id", "status", "last_modified_time"}
            if not required.issubset(cols):
                raise ValueError("Unrecognized conversation index format")
            keys = [
                "conversation_id",
                "title",
                "status",
                "last_modified_time",
                "last_user_input_time",
                "killed",
                "not_fully_idle",
            ]
            select = ",".join(
                k if k in cols and (k != "title" or include_titles) else "NULL AS " + k
                for k in keys
            )
            where = " WHERE conversation_id = ?" if selected is not None else ""
            rows = db.execute(
                "SELECT "
                + select
                + " FROM conversation_summaries"
                + where
                + " ORDER BY last_modified_time DESC",
                (selected,) if selected is not None else (),
            ).fetchall()
        # Restrict paths to the UUID names generated by Antigravity.
        result = []
        for row in rows:
            try:
                if str(UUID(row["conversation_id"])) == row["conversation_id"]:
                    result.append(dict(row))
            except (TypeError, ValueError, AttributeError):
                continue
        return result

    def service(self):
        if os.name != "nt":
            return None
        if time.monotonic() - self.proc_checked < 15 and self.proc_checked:
            return self.proc_live
        self.proc_checked = time.monotonic()
        try:
            import ctypes

            sid = ctypes.c_uint32()
            if not ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(sid)):
                return None
            r = subprocess.run(
                [
                    str(Path(os.environ["SystemRoot"]) / "System32" / "tasklist.exe"),
                    "/FI",
                    "IMAGENAME eq language_server.exe",
                    "/FI",
                    f"SESSION eq {sid.value}",
                    "/FO",
                    "CSV",
                    "/NH",
                ],
                capture_output=True,
                check=False,
                timeout=4,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            self.proc_live = (
                b'"language_server.exe"' in r.stdout.lower() if r.returncode == 0 else None
            )
        except (OSError, subprocess.TimeoutExpired):
            self.proc_live = None
        return self.proc_live

    def snapshot(self, selected, quiet, *, include_choices=True):
        rows = self.conversations(
            None if include_choices else selected, include_titles=include_choices
        )
        if not rows:
            if selected and not include_choices:
                raise ValueError("Conversation not found in the desktop index")
            raise ValueError("The conversation index is empty")
        if selected:
            row = next((r for r in rows if r["conversation_id"] == selected), None)
            if row is None:
                raise ValueError("Conversation not found in the desktop index")
        else:
            row = next(
                (
                    r
                    for r in rows
                    if str(r["status"]).upper().removeprefix("CASCADE_RUN_STATUS_") == "RUNNING"
                ),
                rows[0],
            )
        ident = row["conversation_id"]
        transcript = self.home / "brain" / ident / TRANSCRIPT
        if not transcript.is_file():
            transcript = transcript.with_name("transcript.jsonl")
        try:
            stat = transcript.stat()
            signature = (str(transcript), stat.st_size, stat.st_mtime_ns)
            if self.cache.get(ident, (None,))[0] != signature:
                data = read_events(transcript)
                if len(self.cache) >= 12 and ident not in self.cache:
                    self.cache.pop(next(iter(self.cache)))
                self.cache[ident] = signature, data
            events, calls, turn_at, partial = self.cache[ident][1]
            available = True
        except OSError:
            events, calls, turn_at, partial = [], 0, None, False
            available = False
        started = epoch(row.get("last_user_input_time"))
        if started and (
            (turn_at and started > turn_at + 2)
            or (not turn_at and events and events[-1]["at"] and started > events[-1]["at"] + 2)
        ):
            events, calls, partial = [], 0, False
        now = time.time()
        service = self.service()
        stamps = [e["at"] for e in events if e["at"] and e["kind"] in PROGRESS_KINDS]
        if started:
            stamps.append(started)
        progress = max(stamps, default=None)
        tone, state, note = classify(row, events, now, quiet, service, progress)
        if not available:
            note += " No readable event log is available yet."
        if partial:
            note += " Counts cover only the most recent part of the log."
        last_error = None
        error_recovered = False
        last_progress_event = None
        for item in events:
            if item["kind"] in ("error", "tool_warning"):
                last_error = item
                error_recovered = False
            elif item["kind"] in PROGRESS_KINDS and last_error:
                error_recovered = True
            if (item["kind"] in PROGRESS_KINDS and item["at"] and
                    (last_progress_event is None or item["at"] >= last_progress_event["at"])):
                last_progress_event = item
        if last_error and last_error["label"] not in note:
            when = clock(last_error["at"])
            detail = f" ({last_error['detail']})" if last_error["detail"] else ""
            note += f" Last logged issue at {when}: {last_error['label']}{detail}."
        if error_recovered:
            note += " Subsequent model or tool activity was recorded."
        return {
            "id": ident,
            "title": row["title"] or ident[:8],
            "tone": tone,
            "state": state,
            "note": note,
            "checked": now,
            "raw": row["status"],
            "service": service,
            "progress": progress,
            "quiet_seconds": quiet,
            "last_progress_event": last_progress_event,
            "last_event": events[-1] if events else None,
            "last_error": last_error,
            "error_recovered": error_recovered,
            "log_available": available,
            "partial": partial,
            "calls": calls,
            "errors": sum(e["kind"] == "error" for e in events),
            "events": events[-55:],
            "conversations": [
                (r["conversation_id"], r["title"] or r["conversation_id"][:8]) for r in rows
            ],
        }


def clock(at):
    return datetime.fromtimestamp(at).strftime("%H:%M:%S") if at else "—"


def file_details(path):
    path = Path(path)
    try:
        stat = path.stat()
        return {
            "name": path.name,
            "readable": True,
            "size": stat.st_size,
            "modified": stat.st_mtime,
        }
    except OSError:
        return {"name": path.name, "readable": False}


def age(at):
    if not at:
        return "no record"
    seconds = max(0, int(time.time() - at))
    if seconds < 60:
        return f"{seconds}s ago"
    if seconds < 3600:
        return f"{seconds // 60}m {seconds % 60}s ago"
    return f"{seconds // 3600}h {(seconds % 3600) // 60}m ago"


def launch_window(reader, args):
    import tkinter as tk
    from tkinter import filedialog, ttk

    root = tk.Tk()
    root.title("Gemini Activity · Antigravity")
    root.geometry("780x670")
    root.minsize(635, 535)
    bg = "#f5f6f8"
    ink = "#202d36"
    muted = "#566773"
    root.configure(bg=bg)
    font = ("Segoe UI", 10)
    root.option_add("*Font", font)

    def label(parent, text="", **kwargs):
        return tk.Label(
            parent,
            text=text,
            bg=kwargs.pop("bg", bg),
            fg=kwargs.pop("fg", ink),
            anchor="w",
            **kwargs,
        )

    top = tk.Frame(root, bg=bg)
    top.pack(fill="x", padx=22, pady=(15, 5))
    label(top, "Gemini Activity", font=("Segoe UI", 17, "bold")).pack(side="left")
    pin = tk.BooleanVar(value=False)
    ttk.Checkbutton(
        top, text="Keep on top", variable=pin, command=lambda: root.attributes("-topmost", pin.get())
    ).pack(side="right")
    bar = tk.Frame(root, bg=bg)
    bar.pack(fill="x", padx=22, pady=(3, 8))
    label(bar, "Conversation").pack(side="left", padx=(0, 9))
    chooser = ttk.Combobox(bar, state="readonly")
    chooser.pack(side="left", fill="x", expand=True)
    select = {"id": args.conversation, "choices": [], "current": None}

    def follow():
        select["id"] = None
        chooser.set("Follow the active conversation")

    ttk.Button(bar, text="Auto-follow", command=follow).pack(side="left", padx=(7, 0))

    def choose(_):
        i = chooser.current()
        if 0 <= i < len(select["choices"]):
            select["id"] = select["choices"][i][0]

    chooser.bind("<<ComboboxSelected>>", choose)
    card = tk.Frame(root, bg="white", highlightthickness=1, highlightbackground="#d6dde0")
    card.pack(fill="x", padx=22, pady=5)
    stripe = tk.Frame(card, width=6, bg=muted)
    stripe.pack(side="left", fill="y")
    inside = tk.Frame(card, bg="white")
    inside.pack(fill="x", padx=15, pady=12, expand=True)
    title = label(inside, "Waiting for the conversation index", bg="white", fg=muted)
    title.pack(fill="x")
    status = label(inside, "Loading", bg="white", font=("Segoe UI", 20, "bold"))
    status.pack(fill="x", pady=2)
    reason = label(inside, "", bg="white", wraplength=650, justify="left")
    reason.pack(fill="x")
    metrics = label(root, "", fg=muted)
    metrics.pack(fill="x", padx=23, pady=(4, 8))
    files = {}
    if args.file:
        files[args.conversation or "initial"] = Path(args.file).resolve()
    filebar = tk.Frame(root, bg=bg)
    filebar.pack(fill="x", padx=22)
    artifact = label(filebar, "No file selected", fg=muted)
    artifact.pack(side="left", fill="x", expand=True)

    def pick_file():
        path = filedialog.askopenfilename(title="Select a file to track", parent=root)
        if path and select["current"]:
            files[select["current"]] = Path(path)

    ttk.Button(filebar, text="Track file…", command=pick_file).pack(side="right")
    label(root, "Recent activity", font=("Segoe UI", 11, "bold")).pack(
        fill="x", padx=23, pady=(13, 4)
    )
    table = tk.Frame(root, bg=bg)
    table.pack(fill="both", expand=True, padx=22)
    tree = ttk.Treeview(
        table, columns=("time", "kind", "detail"), show="headings", selectmode="browse"
    )
    for key, heading, width, stretch in [
        ("time", "Time", 85, False),
        ("kind", "Event", 170, False),
        ("detail", "Details", 265, True),
    ]:
        tree.heading(key, text=heading, anchor="w")
        tree.column(key, width=width, minwidth=65, stretch=stretch, anchor="w")
    style = ttk.Style()
    style.configure("Treeview", rowheight=27, font=font)
    style.configure("Treeview.Heading", font=("Segoe UI", 9, "bold"))
    for kind, color in [
        ("error", COLORS["bad"]),
        ("tool_warning", COLORS["warn"]),
        ("reply", COLORS["ok"]),
        ("waiting", COLORS["warn"]),
    ]:
        tree.tag_configure(kind, foreground=color)
    scroll = ttk.Scrollbar(table, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    tree.pack(fill="both", expand=True)
    footer = label(root, "", fg=muted, font=("Segoe UI", 9))
    footer.pack(fill="x", padx=22, pady=(6, 12))
    pool = ThreadPoolExecutor(max_workers=1)
    view = {"future": None, "event_key": None, "closed": False}
    file_history = {}

    def draw(s):
        ident = s["id"]
        select["current"] = ident
        choices = s["conversations"]
        if choices != select["choices"]:
            select["choices"] = choices
            chooser["values"] = [f"{t}  ·  {i[:6]}" for i, t in choices]
        if select["id"]:
            chooser.current(next(i for i, c in enumerate(choices) if c[0] == ident))
        else:
            chooser.set("Follow the active conversation")
        title.configure(text=s["title"])
        status.configure(text=s["state"], fg=COLORS[s["tone"]])
        stripe.configure(bg=COLORS[s["tone"]])
        reason.configure(text=s["note"])
        metrics.configure(
            text=f"Last progress  {clock(s['progress'])} ({age(s['progress'])})     Tool calls  {s['calls']}     Errors  {s['errors']}"
        )
        if "initial" in files:
            files[ident] = files.pop("initial")
        path = files.get(ident)
        rows = list(s["events"])
        if path:
            info = file_details(path)
            key = (ident, path)
            previous, changes = file_history.get(key, (info, []))
            if info["readable"]:
                ft = datetime.fromtimestamp(info["modified"]).strftime("%m-%d %H:%M:%S")
                artifact.configure(
                    text=f"{path.name}   ·   {info['size']:,} bytes   ·   Updated {ft}"
                )
                if previous != info:
                    changes = (
                        changes
                        + [
                            event(
                                time.time(),
                                "file",
                                "File updated",
                                f"{path.name} · {info['size']:,} bytes",
                            )
                        ]
                    )[-8:]
            else:
                artifact.configure(text=f"{path.name}   ·   File unavailable")
            file_history[key] = info, changes
            rows = sorted(rows + changes, key=lambda item: item["at"] or 0)
        else:
            artifact.configure(text="No file selected")
        ek = (ident, rows)
        if ek != view["event_key"]:
            view["event_key"] = ek
            tree.delete(*tree.get_children())
            for e in reversed(rows):
                tree.insert(
                    "", "end", values=(clock(e["at"]), e["label"], e["detail"]), tags=(e["kind"],)
                )
        proc = {True: "Service online", False: "Service offline", None: "Service status unknown"}[s["service"]]
        footer.configure(
            text=f"{proc}    ·    Last checked {clock(s['checked'])}    ·    Refreshes every 3 seconds"
        )

    def poll():
        if view["closed"]:
            return
        future = view["future"]
        if future is None:
            selected = select["id"]
            view["requested"] = selected
            view["future"] = pool.submit(reader.snapshot, selected, args.quiet_seconds)
            root.after(120, poll)
            return
        if not future.done():
            root.after(150, poll)
            return
        view["future"] = None
        if view["requested"] != select["id"]:
            root.after(0, poll)
            return
        try:
            draw(future.result())
        except (sqlite3.Error, OSError, ValueError) as exc:
            status.configure(text="Activity data unavailable", fg=COLORS["warn"])
            stripe.configure(bg=COLORS["warn"])
            reason.configure(text=str(exc)[:160])
            footer.configure(text=f"Read failed at {clock(time.time())}. Retrying automatically.")
        root.after(2700, poll)

    def close():
        view["closed"] = True
        pool.shutdown(wait=False, cancel_futures=True)
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", close)
    root.after(0, poll)
    root.mainloop()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data-dir", type=Path, default=DEFAULT_DATA)
    p.add_argument("--conversation", help="Pin an Antigravity conversation UUID")
    p.add_argument("--file", help="Local output file to watch in the panel")
    p.add_argument("--quiet-seconds", type=int, default=DEFAULT_QUIET)
    p.add_argument(
        "--snapshot", action="store_true", help="Emit one JSON snapshot without opening a window"
    )
    args = p.parse_args()
    if args.quiet_seconds < 1:
        p.error("--quiet-seconds must be positive")
    reader = Reader(args.data_dir)
    if args.snapshot:
        try:
            s = reader.snapshot(args.conversation, args.quiet_seconds, include_choices=False)
        except (sqlite3.Error, OSError, ValueError) as exc:
            print(
                json.dumps({"state": "Data unavailable", "error": type(exc).__name__}, ensure_ascii=False)
            )
            return 1
        for key in ("conversations", "id", "title", "raw"):
            s.pop(key)
        if args.file:
            s["file"] = file_details(args.file)
            s["file"].pop("name")
        print(json.dumps(s, ensure_ascii=False))
        return 0
    launch_window(reader, args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
