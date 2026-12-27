import json
import sys
from pathlib import Path

APP_DIR = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent
)
CONFIG_PATH = APP_DIR / "config.json"
CREDENTIALS_PATH = APP_DIR / "credentials.json"
TOKEN_PATH = APP_DIR / "token.json"
LOG_PATH = APP_DIR / "sync.log"

DEFAULT_BASE_DIR = Path.home() / "Desktop" / "DriveSync"

DEFAULT_CONFIG = {
    "imp_folder": str(DEFAULT_BASE_DIR / "IMP"),
    "normal_folder": str(DEFAULT_BASE_DIR / "NORMAL"),
    "drive_imp_folder_name": "IMP",
    "drive_normal_folder_name": "NORMAL",
    "schedule_enabled": True,
    "schedule_time": "23:00",
    "delete_after_upload": True,
    "minimize_to_tray": True,
    "run_on_startup": False,
}


def load_config() -> dict:
    """Load config from disk, merging missing keys with defaults."""
    config = dict(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict):
                config.update(saved)
        except (json.JSONDecodeError, OSError):
            pass
    ensure_local_folders(config)
    save_config(config)
    return config


def save_config(config: dict) -> None:
    """Persist config to disk."""
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2)


def ensure_local_folders(config: dict) -> None:
    """Create the IMP and NORMAL local folders if they do not exist."""
    for key in ("imp_folder", "normal_folder"):
        folder = Path(config[key])
        folder.mkdir(parents=True, exist_ok=True)
