"""Build the Windows indicator and register its Antigravity sidecar."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


HERE = Path(__file__).resolve().parent
NAME = "gemini-activity-indicator"


def build():
    source = HERE / "StatusDot.cs"
    digest = hashlib.sha256(
        b"\0".join(
            (HERE / f).read_bytes()
            for f in ("StatusDot.cs", "StatusDot.manifest", "dot_state.py", "monitor.py")
        )
    ).hexdigest()[:16]
    target = HERE / f"StatusDot-{digest}.exe"
    if target.is_file():
        return target
    framework = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319"
    if not (framework / "csc.exe").exists():
        framework = framework.parent.parent / "Framework/v4.0.30319"
    with tempfile.TemporaryDirectory(dir=HERE) as temp:
        out = Path(temp) / target.name
        references = ["WindowsBase.dll", "UIAutomationClient.dll", "UIAutomationTypes.dll"]
        subprocess.run(
            [
                str(framework / "csc.exe"),
                "/nologo",
                "/utf8output",
                "/codepage:65001",
                "/target:winexe",
                f"/out:{out}",
                "/r:System.Windows.Forms.dll",
                "/r:System.Drawing.dll",
                f"/win32manifest:{HERE / 'StatusDot.manifest'}",
                *(f"/r:{framework / 'WPF' / name}" for name in references),
                str(source),
            ],
            check=True,
        )
        if not target.exists():
            os.replace(out, target)
    return target


def write_json(path, content, previous):
    data = (json.dumps(content, ensure_ascii=False, indent=2) + "\n").encode("utf8")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        tmp = Path(temp.name)
        temp.write(data)
    try:
        if (path.read_bytes() if path.exists() else None) != previous:
            raise RuntimeError(f"Settings changed during installation. Run the installer again. File: {path}")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def load_json(path):
    original = path.read_bytes() if path.exists() else None
    return (json.loads(original.decode("utf-8-sig")) if original else {}), original


def console_python():
    executable = Path(sys.executable)
    return (
        executable.with_name("python.exe")
        if executable.name.lower() == "pythonw.exe"
        else executable
    )


def register(executable):
    config = Path.home() / ".gemini/config"
    descriptor = config / "sidecars" / NAME / "sidecar.json"
    worker = {
        "display_name": "Gemini Activity Indicator",
        "description": "Show an activity indicator in the current Antigravity conversation.",
        "command": str(executable),
        "args": [str(console_python())],
        "restart_policy": "on-failure",
    }
    old, original = load_json(descriptor)
    # Accept the descriptor written by the first, Chinese-language release.
    if old and old.get("display_name") not in (worker["display_name"], "Gemini 对话状态灯"):
        raise RuntimeError("Another sidecar already uses this name")
    if worker != old:
        if old:
            stop_running()
        write_json(descriptor, worker, original)
    path = config / "config.json"
    settings, original = load_json(path)
    entry = settings.setdefault("sidecars", {}).setdefault(NAME, {})
    if entry.get("enabled") is not True:
        entry["enabled"] = True
        write_json(path, settings, original)


def stop_running():
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenEventW.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
    kernel.OpenEventW.restype = wintypes.HANDLE
    kernel.OpenMutexW.argtypes = kernel.OpenEventW.argtypes
    kernel.OpenMutexW.restype = wintypes.HANDLE
    kernel.SetEvent.argtypes = kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.ReleaseMutex.argtypes = (wintypes.HANDLE,)
    handle = kernel.OpenEventW(2, False, r"Local\AntigravityGeminiActivityDotStop-v1")
    if handle:
        mutex = kernel.OpenMutexW(0x100001, False, r"Local\AntigravityGeminiActivityDot-v1")
        try:
            kernel.SetEvent(handle)
            if mutex:
                wait = kernel.WaitForSingleObject(mutex, 5000)
                if wait not in (0, 128):
                    raise RuntimeError("The previous indicator is still closing. Try again in a moment.")
                kernel.ReleaseMutex(mutex)
        finally:
            if mutex:
                kernel.CloseHandle(mutex)
            kernel.CloseHandle(handle)


def disable():
    path = Path.home() / ".gemini/config/config.json"
    settings, original = load_json(path)
    entry = settings.get("sidecars", {}).get(NAME)
    if entry is not None and entry.get("enabled") is not False:
        entry["enabled"] = False
        write_json(path, settings, original)
    stop_running()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build-only", action="store_true")
    parser.add_argument(
        "--start", action="store_true", help="Show the dot in the current app session too"
    )
    parser.add_argument(
        "--disable", action="store_true", help="Disable the sidecar and dismiss the dot"
    )
    args = parser.parse_args()
    if args.disable:
        disable()
        print("Gemini Activity Indicator disabled.")
        sys.exit(0)
    exe = build()
    if not args.build_only:
        register(exe)
    if args.start:
        python = console_python()
        subprocess.Popen(
            [str(exe), str(python)],
            close_fds=True,
            creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
        )
    print(exe if args.build_only else "Gemini Activity Indicator installed. Open a conversation in Antigravity to see its status.")
