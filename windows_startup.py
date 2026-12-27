import os
import subprocess
import sys
from pathlib import Path

from config import APP_DIR

STARTUP_DIR = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
STARTUP_VBS = STARTUP_DIR / "DriveAutoSync.vbs"
TASK_NAME = "DriveAutoSyncNightly"


def get_pythonw_exe() -> str:
    """Return pythonw.exe path so GUI/tray runs without a console window."""
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    return str(pythonw if pythonw.exists() else exe)


def _launch_cmd(flag: str) -> str:
    """Return command string to launch app in frozen EXE or Python mode."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" {flag}'
    pythonw = get_pythonw_exe()
    app_py = APP_DIR / "app.py"
    return f'"{pythonw}" "{app_py}" {flag}'


def set_startup_enabled(enabled: bool) -> None:
    """Enable or disable launching DriveAutoSync minimized to tray on Windows login."""
    if not STARTUP_DIR.exists():
        return
    if enabled:
        cmd = _launch_cmd("--tray").replace('"', '""')
        vbs_content = (
            'Set WshShell = CreateObject("WScript.Shell")\n'
            f'WshShell.Run "{cmd}", 0, False\n'
        )
        STARTUP_VBS.write_text(vbs_content, encoding="utf-8")
    else:
        if STARTUP_VBS.exists():
            STARTUP_VBS.unlink()


def sync_nightly_task(enabled: bool, time_str: str) -> tuple[bool, str]:
    """Register or remove a Windows Task Scheduler daily backup task."""
    if not enabled:
        subprocess.run(
            ["schtasks", "/Delete", "/TN", TASK_NAME, "/F"],
            capture_output=True,
            text=True,
        )
        return True, "Nightly Windows Task removed."

    cmd = _launch_cmd("--sync-now")
    result = subprocess.run(
        [
            "schtasks",
            "/Create",
            "/TN",
            TASK_NAME,
            "/TR",
            cmd,
            "/SC",
            "DAILY",
            "/ST",
            time_str,
            "/F",
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode == 0:
        return True, f"Windows Task scheduled daily at {time_str}."
    return False, (result.stderr or result.stdout or "Failed to schedule task.").strip()
