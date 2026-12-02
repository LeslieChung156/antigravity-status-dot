# Antigravity Status Dot

A small badge in the Antigravity desktop title bar shows the status of the Gemini conversation you have open. It fits between the menus and the window controls, shrinks to a colored dot when space is tight, and hides when the dot no longer fits.

Hover over the badge or dot for about half a second to see the Chinese diagnostics. The first line explains the current state. The lines below show the latest recorded progress and, when available, the error cause, HTTP status, or attempt number. If work continued after an error, the card identifies that later progress.

![Sample retry diagnostic showing the Retry recorded badge, a request timeout and the second attempt](docs/status-dot.png)

| Badge | What it means |
| --- | --- |
| Running tool / Waiting for tool | A tool call was logged and its result is pending, or Antigravity explicitly reports a tool wait. |
| Waiting for input | Antigravity is waiting for your input or approval. |
| Recent error / Retry recorded | The run reported an error, or the records show an explicit retry or a subsequent attempt. |
| No progress · 30s / No progress · 90s | The run is marked active. No new model or tool progress has been recorded for the displayed time. |
| Possibly stalled · 3m | Three minutes have passed without progress. The run is still marked active and may be waiting on a long-running tool. |
| Stopped / Failed | Antigravity recorded a cancellation, stop, or failure. |
| Stopped after an error | The main conversation is idle and the last recorded event was an execution error. |
| Turn complete | A model reply was recorded and the main conversation is idle or marked complete. |

Heartbeats and failed retries leave the progress timer running. When the index marks a turn active and the available log is insufficient to assess progress, the badge shows *Activity unverified*.

## Install or update on Windows

You need the Antigravity desktop app, Windows 10 version 1703 or later or Windows 11, CPython 3.10 or later with the Windows Python launcher, and .NET Framework 4.x with its C# compiler and WPF assemblies. The optional activity window also requires Tk. The installer builds the badge locally and uses the Python standard library.

1. Extract the source to a folder you plan to keep. For an update, pull the latest changes in your clone or extract the new source into your installation folder.
2. Open PowerShell in the folder containing this README and run the command below. It builds and starts the badge for your current Antigravity session.

~~~powershell
py -3 -X utf8 -B .\gemini-activity-monitor\scripts\install_dot.py --start
~~~

The installer registers a background component called a *sidecar* for the current Windows user. If you move the source folder or change Python installations, run the install command from the new location. [Antigravity sidecar documentation](https://antigravity.google/docs/sidecars)

To also enable the `/gemini-activity-monitor` skill, place the entire `gemini-activity-monitor` folder under `~/.gemini/config/skills/`. From that skill folder, run `py -3 -X utf8 -B scripts/install_dot.py --start`. The slash command becomes available in a new conversation. [Antigravity skill locations](https://antigravity.google/docs/skills)

## Privacy and compatibility

The indicator reads the current conversation ID from the local Antigravity window and opens the local conversation index in read-only mode. It reads recent entries from that conversation’s execution log. The title bar receives a short status and a diagnostic summary assembled from timestamps, tool categories, and recognized error details. The monitor makes no network requests and requires no credentials or API keys.

The optional activity window shows local conversation titles and the name of a file you choose to track. The command-line snapshot reports status, timestamps, counts, and event categories. When you supply `--file`, it also reports file size and modification time. Conversation titles, IDs, prompt text, command arguments, and filenames are omitted from the snapshot.

Conversation switching has been verified with Antigravity 2.36.0 on Windows 11. The source package has been compiled, registered, and tested under CPython 3.12.14 and 3.13.2 using separate test profiles, including installation paths with spaces and non-Latin characters. This version targets the Windows desktop app. Changes to Antigravity’s window layout or local data format can affect status detection.

## Diagnostics and removal

Run these commands from the folder containing this README.

~~~powershell
# Print a single status snapshot.
py -3 -X utf8 -B .\gemini-activity-monitor\scripts\monitor.py --snapshot

# Open the optional activity timeline.
py -3 -X utf8 -B .\gemini-activity-monitor\scripts\monitor.py

# Disable the sidecar and close the title-bar badge.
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
