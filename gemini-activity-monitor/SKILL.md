---
name: gemini-activity-monitor
description: Shows a live status dot for the current Gemini conversation in the Antigravity toolbar on Windows. Use it to check prolonged Working states, time since the last progress, errors, and whether a turn has finished.
---

# Gemini Activity Indicator

When the user wants to see Gemini’s status inside Antigravity, use the toolbar indicator. If it is already installed, check the current conversation. To install or restore it, run the following command from this skill folder on Windows with Python 3.10+ and .NET Framework 4.x.

~~~powershell
py -3 -X utf8 -B scripts/install_dot.py --start
~~~

The dot follows the conversation open in the desktop window. Blue means the turn is active. Green means a reply was returned and the main conversation is idle. Gray labels identify a new, idle, or stopped conversation, or an unknown status. The badge uses English labels.

During an active turn, 30 seconds without recorded progress turns the dot yellow. At 90 seconds it turns orange. At three minutes it turns red and displays *Possibly stalled* with the elapsed time. Fresh model or tool activity resets the timer. Heartbeats and failed retries leave it running. A recent error can turn the dot orange immediately. An idle conversation whose last event was an error shows *Stopped after an error*. A request for approval or input shows *Waiting for input*.

For details, use `py -3 -X utf8 -B scripts/monitor.py --snapshot --conversation <UUID>`. Add `--file <path>` to check the size and modification time of an expected output. Open the separate activity window by running `monitor.py` without `--snapshot` only when the user wants a timeline. Report the most recent progress time and any recorded error. Verify the actual output file when the user asks whether a deliverable is complete.

The global Antigravity sidecar is named `gemini-activity-indicator`. To turn it off at the user’s request, run `py -3 -X utf8 -B scripts/install_dot.py --disable`. Monitoring stays on the local machine.
