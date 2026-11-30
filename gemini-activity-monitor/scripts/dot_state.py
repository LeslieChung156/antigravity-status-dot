"""Small line-based bridge from the native badge to the read-only monitor."""

import sqlite3
import sys
from uuid import UUID

from monitor import DEFAULT_DATA, DEFAULT_QUIET, Reader


def badge(snapshot):
    state = snapshot["state"]
    if snapshot["tone"] == "ok":
        return "finished"
    if snapshot["tone"] == "bad":
        if state == "Stopped after an error":
            return "error-idle"
        return "offline" if state == "Service offline" else "failed"
    if snapshot["tone"] == "live":
        return "tool" if state == "Running tool" else "running"
    if state in ("No progress", "Still no progress", "Possibly stalled"):
        stage = {"warn": "quiet", "late": "late", "stalled": "stalled"}[snapshot["tone"]]
        elapsed = max(0, int(snapshot["checked"] - snapshot["progress"]))
        return f"{stage}|{elapsed}"
    if state == "Recent error":
        return "retry"
    if state == "Waiting for input":
        return "waiting"
    if snapshot["tone"] == "warn":
        return "pending"
    return {"Stopped": "stopped", "Idle": "idle"}.get(state, "unknown")


def main():
    reader = Reader(DEFAULT_DATA)
    for line in sys.stdin:
        try:
            conversation = str(UUID(line.strip()))
            result = badge(reader.snapshot(conversation, DEFAULT_QUIET, include_choices=False))
        except (ValueError, OSError, sqlite3.Error):
            result = "unknown"
        print(result, flush=True)


if __name__ == "__main__":
    main()
