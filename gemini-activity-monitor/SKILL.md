---
name: gemini-activity-monitor
description: Shows a live status dot for the current Gemini conversation in the Antigravity title bar on Windows. Use it to check prolonged Working states, time since the last progress, errors, and whether a turn has finished.
---

# Gemini Activity Indicator

The indicator uses the gap between the Antigravity menus and the window controls. It shows a colored dot when only the dot fits and hides when that gap is unavailable. If it is already installed, check the current conversation. To install or restore it, run the following command from this skill folder on Windows with Python 3.10+ and .NET Framework 4.x.

~~~powershell
py -3 -X utf8 -B scripts/install_dot.py --start
~~~

The dot follows the conversation open in the desktop window. Hover over the badge or its compact dot to read a Chinese explanation of the current state, recent progress, and the latest recorded error when available. Moving the pointer away dismisses the details. The title bar uses short English labels.

An explicit wait, cancellation, failure, or completed reply has its own status. An error or a recorded retry can appear while a turn is still active. The details distinguish an earlier error followed by new work from the latest failure. During an active turn with a readable progress history, 30 and 90 seconds of silence trigger progress notices. At three minutes the badge shows *Possibly stalled*. When the log is unavailable, the details explain how much the conversation index alone establishes.

For details, use `py -3 -X utf8 -B scripts/monitor.py --snapshot --conversation <UUID>`. Add `--file <path>` to check the size and modification time of an expected output. Open the separate activity window by running `monitor.py` without `--snapshot` only when the user wants a timeline. Report the most recent progress time and any recorded error. Verify the actual output file when the user asks whether a deliverable is complete.

The global Antigravity sidecar is named `gemini-activity-indicator`. To turn it off at the user’s request, run `py -3 -X utf8 -B scripts/install_dot.py --disable`. Monitoring stays on the local machine.
