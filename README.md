# Antigravity Status Dot

A colored dot in the Antigravity desktop toolbar shows what Gemini is doing in the conversation you have open. If the app keeps showing *Working*, the badge tells you how long it has been since the last recorded progress. It follows you when you switch conversations.

![A green Turn complete badge in the Antigravity toolbar](docs/status-dot.png)

| Badge | What it means |
| --- | --- |
| 🔵 Running / Running tool | The turn is active or a tool call is in progress. |
| 🟡 No progress · 30s | At least 30 seconds have passed since the last recorded progress. |
| 🟠 No progress · 90s / Recent error | The gap reached 90 seconds, or the latest request reported an error while the turn was active. |
| 🔴 Possibly stalled · 3m | The gap reached three minutes. The badge keeps counting and updates when progress resumes. |
| 🔴 Stopped after an error / Failed | The conversation is idle with an error as its last event, or Antigravity marked the run as failed. |
| 🟢 Turn complete | The model returned a reply and the main conversation is idle. |

The badge also identifies when a conversation is ready, idle, stopped, or waiting for input. Heartbeats and failed retries do not reset the timer. A long-running command can stay quiet while it works, so *Possibly stalled* is a prompt to check the conversation.

## Install on Windows

You need the Antigravity desktop app, Windows 10 version 1703 or later or Windows 11, CPython 3.10 or later with the Windows Python launcher, and .NET Framework 4.x with its C# compiler and WPF assemblies. The optional activity window also requires Tk. The installer builds the badge locally and uses the Python standard library.

1. Extract the source to a folder you plan to keep. Open PowerShell in the folder containing this README.
2. Run the command below, then open a conversation in Antigravity. The badge appears near the right end of the toolbar.

~~~powershell
py -3 -X utf8 -B .\gemini-activity-monitor\scripts\install_dot.py --start
~~~

The installer registers a background component called a *sidecar* for the current Windows user. If you move the source folder or change Python installations, run the install command from the new location. [Antigravity sidecar documentation](https://antigravity.google/docs/sidecars)

To also enable the `/gemini-activity-monitor` skill, place the entire `gemini-activity-monitor` folder under `~/.gemini/config/skills/`. From that skill folder, run `py -3 -X utf8 -B scripts/install_dot.py --start`. The slash command becomes available in a new conversation. [Antigravity skill locations](https://antigravity.google/docs/skills)

## Privacy and compatibility

The indicator reads the current conversation ID from the local Antigravity window and opens the local conversation index in read-only mode. It reads recent entries from that conversation’s execution log. The toolbar receives a status code and, when relevant, an elapsed time. The monitor makes no network requests and requires no credentials or API keys.

The optional activity window shows local conversation titles and the name of a file you choose to track. The command-line snapshot reports status, timestamps, counts, and event categories. When you supply `--file`, it also reports file size and modification time. Conversation titles, IDs, prompt text, command arguments, and filenames are omitted from the snapshot.

The toolbar and conversation switching have been verified with Antigravity 2.36.0 on Windows 11. The source package has been compiled, registered, and tested under CPython 3.12.14 and 3.13.2 using separate test profiles, including installation paths with spaces and non-Latin characters. This version targets the Windows desktop app. Changes to Antigravity’s window layout or local data format can affect status detection.

## Diagnostics and removal

Run these commands from the folder containing this README.

~~~powershell
# Print a single status snapshot.
py -3 -X utf8 -B .\gemini-activity-monitor\scripts\monitor.py --snapshot

# Open the optional activity timeline.
py -3 -X utf8 -B .\gemini-activity-monitor\scripts\monitor.py

# Disable the sidecar and close the toolbar badge.
py -3 -X utf8 -B .\gemini-activity-monitor\scripts\install_dot.py --disable
~~~

## Test the source

~~~powershell
# Run the tests against synthetic conversations.
py -3 -X utf8 -B -m unittest discover -s tests -v

# Check the Windows build without registering the sidecar.
py -3 -X utf8 -B .\gemini-activity-monitor\scripts\install_dot.py --build-only
~~~

Released under the [MIT License](LICENSE).
