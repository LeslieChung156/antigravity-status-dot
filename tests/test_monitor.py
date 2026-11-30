"""Behavior and disclosure tests using a temporary Antigravity data directory."""

import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4


SCRIPTS = Path(__file__).resolve().parents[1] / "gemini-activity-monitor" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import dot_state
import install_dot
import monitor


START = 1700000000
MARKER = "synthetic-private-value"


def timestamp(seconds):
    return datetime.fromtimestamp(START + seconds, timezone.utc).isoformat()


def step(kind, seconds, **fields):
    return {"type": kind, "created_at": timestamp(seconds), **fields}


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name) / "测试 profile"
        self.data.mkdir()
        self.db = sqlite3.connect(self.data / "conversation_summaries.db")
        self.addCleanup(self.db.close)
        self.db.execute(
            "CREATE TABLE conversation_summaries(conversation_id, title, status, "
            "last_modified_time, last_user_input_time, killed, not_fully_idle)"
        )
        self.reader = monitor.Reader(self.data)
        self.reader.service = lambda: True

    def add_chat(self, status, steps=(), start=0):
        cid = str(uuid4())
        self.db.execute(
            "INSERT INTO conversation_summaries VALUES(?,?,?,?,?,?,?)",
            (cid, MARKER, status, timestamp(start), timestamp(start), 0, 0),
        )
        self.db.commit()
        log = self.data / "brain" / cid / monitor.TRANSCRIPT
        log.parent.mkdir(parents=True)
        log.write_text("".join(json.dumps(s) + "\n" for s in steps), encoding="utf-8")
        return cid, log

    def snapshot(self, cid, seconds):
        with patch.object(monitor.time, "time", return_value=START + seconds):
            return self.reader.snapshot(cid, monitor.DEFAULT_QUIET, include_choices=False)

    def test_idle_time_boundaries(self):
        cid, _ = self.add_chat("RUNNING", [step("USER_INPUT", 0)])
        for seconds, result in (
            (29, "running"),
            (30, "quiet|30"),
            (89, "quiet|89"),
            (90, "late|90"),
            (179, "late|179"),
            (180, "stalled|180"),
            (1800, "stalled|1800"),
        ):
            with self.subTest(seconds=seconds):
                self.assertEqual(dot_state.badge(self.snapshot(cid, seconds)), result)

    def test_error_and_heartbeat_do_not_reset_timer(self):
        cid, log = self.add_chat(
            "RUNNING",
            [
                step("USER_INPUT", 0),
                step("ERROR_MESSAGE", 1799, content="attempt 3: unexpected EOF"),
                step("SYSTEM_MESSAGE", 1800, content="heartbeat"),
            ],
        )
        self.assertEqual(dot_state.badge(self.snapshot(cid, 1800)), "stalled|1800")
        with log.open("a", encoding="utf-8") as stream:
            stream.write(
                json.dumps(
                    step(
                        "PLANNER_RESPONSE", 1801, status="DONE", tool_calls=[{"name": "read_file"}]
                    )
                )
                + "\n"
            )
        self.assertEqual(dot_state.badge(self.snapshot(cid, 1802)), "tool")

    def test_terminal_states_and_current_turn(self):
        err = step("ERROR_MESSAGE", 4, content="unexpected EOF")
        reply = step("PLANNER_RESPONSE", 5, status="DONE", content=MARKER)
        for state, steps, expected in (
            ("IDLE", [err], "error-idle"),
            ("IDLE", [err, reply], "finished"),
            ("WAITING_FOR_USER", [], "waiting"),
            ("CANCELLED", [], "stopped"),
            ("IDLE", [], "idle"),
            ("FUTURE_STATUS", [], "unknown"),
        ):
            with self.subTest(state=state, expected=expected):
                cid, _ = self.add_chat(state, steps)
                self.assertEqual(dot_state.badge(self.snapshot(cid, 30)), expected)
        cid, _ = self.add_chat("IDLE", [step("USER_INPUT", 0), err], start=20)
        self.assertEqual(self.snapshot(cid, 21)["errors"], 0)

    def test_monitored_chat_and_private_fields(self):
        other, _ = self.add_chat("RUNNING")
        cid, _ = self.add_chat(
            "IDLE",
            [
                step("USER_INPUT", 0, content=MARKER),
                step(
                    "PLANNER_RESPONSE",
                    1,
                    status="DONE",
                    content=MARKER,
                    tool_calls=[{"name": MARKER, "arguments": MARKER}],
                ),
                step("ERROR_MESSAGE", 2, content=MARKER + " unexpected EOF"),
                step("PLANNER_RESPONSE", 3, status="DONE", content=MARKER),
            ],
        )
        snapshot = self.snapshot(cid, 4)
        self.assertNotIn(other, json.dumps(snapshot))
        self.assertNotIn(MARKER, json.dumps(snapshot))
        file = self.data / (MARKER + ".txt")
        file.write_text(MARKER, encoding="utf-8")
        result = subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                "-B",
                str(SCRIPTS / "monitor.py"),
                "--snapshot",
                "--data-dir",
                str(self.data),
                "--conversation",
                cid,
                "--file",
                str(file),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        for secret in (MARKER, cid, other, str(self.data)):
            self.assertNotIn(secret, result.stdout + result.stderr)
        parsed = json.loads(result.stdout)
        self.assertEqual(parsed["file"]["size"], file.stat().st_size)
        self.assertEqual(parsed["tone"], "ok")
        self.assertEqual(parsed["state"], "Turn complete")
        self.assertEqual(parsed["events"][-1]["label"], "Reply received")

    def test_missing_schema_fails_without_changing_it(self):
        self.db.execute("ALTER TABLE conversation_summaries RENAME TO unsupported")
        self.db.commit()
        with self.assertRaises(ValueError):
            self.reader.snapshot(None, 30)
        with closing(self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")) as cur:
            self.assertEqual(cur.fetchall(), [("unsupported",)])

    def test_register_is_idempotent_and_preserves_unrelated_settings(self):
        home = self.data / "另一个用户"
        config = home / ".gemini/config/config.json"
        config.parent.mkdir(parents=True)
        config.write_text(
            '{"sidecars":{"example":{"enabled":false}},"theme":"dark"}', encoding="utf-8"
        )
        exe = self.data / "example installation" / "StatusDot.exe"
        with (
            patch.object(Path, "home", return_value=home),
            patch.object(install_dot, "stop_running") as stop,
        ):
            install_dot.register(exe)
            initial = config.read_bytes()
            install_dot.register(exe)
            self.assertEqual(initial, config.read_bytes())
            stop.assert_not_called()
            descriptor = config.parent / "sidecars" / install_dot.NAME / "sidecar.json"
            previous = json.loads(descriptor.read_text(encoding="utf-8"))
            previous["display_name"] = "Gemini 对话状态灯"
            descriptor.write_text(json.dumps(previous), encoding="utf-8")
            install_dot.register(exe)
            self.assertEqual(json.loads(descriptor.read_text(encoding="utf-8"))["display_name"], "Gemini Activity Indicator")
            stop.assert_called_once()
            stop.reset_mock()
            install_dot.disable()
            stop.assert_called_once()
        descriptor = config.parent / "sidecars" / install_dot.NAME / "sidecar.json"
        worker = json.loads(descriptor.read_text(encoding="utf-8"))
        self.assertEqual(worker["command"], str(exe))
        self.assertEqual(worker["args"], [str(install_dot.console_python())])
        settings = json.loads(config.read_text(encoding="utf-8"))
        self.assertEqual(settings["sidecars"]["example"], {"enabled": False})
        self.assertEqual(settings["theme"], "dark")
        self.assertFalse(settings["sidecars"][install_dot.NAME]["enabled"])


if __name__ == "__main__":
    unittest.main()
