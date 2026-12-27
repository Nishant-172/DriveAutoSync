# DriveAutoSync

A lightweight Windows desktop app built with Python and PySide6 that automatically uploads files from two local folders (**`IMP`** and **`NORMAL`**) to your **Google Drive** on a daily schedule, verifies every upload (file size + MD5 checksum), and optionally deletes the local copy once safely backed up.

## Features
- **Two Organized Sync Folders:**
  - `IMP` (default: `Desktop\DriveSync\IMP`) → uploads to `IMP` in Google Drive
  - `NORMAL` (default: `Desktop\DriveSync\NORMAL`) → uploads to `NORMAL` in Google Drive
- **Nightly Automation:** Runs automatically at your chosen time (default `23:00`) via the System Tray app and Windows Task Scheduler.
- **Verified Uploads:** Checks both file size and MD5 checksum against Google Drive before removing the local file. Skips incomplete browser downloads (`.crdownload`, `.part`, `.tmp`).
- **System Tray Support:** Runs quietly in the background with quick **Sync Now** and **Open** actions.
- **Zero Hardcoded Secrets:** Uses your own Google Cloud OAuth `credentials.json` locally — `credentials.json`, `token.json`, and `config.json` are excluded via `.gitignore`.

## Requirements
- Windows 10 / 11
- Python 3.10+
- A Google account with the Google Drive API enabled

## Installation
```bash
git clone https://github.com/Nishant-172/DriveAutoSync.git
cd DriveAutoSync
pip install -r requirements.txt
```

## One-Time Google Drive Setup
1. Open [Google Cloud Console](https://console.cloud.google.com/) and create a new project (e.g., `DriveAutoSync`).
2. Go to **APIs & Services → Library**, search for **Google Drive API**, and click **Enable**.
3. Go to **APIs & Services → OAuth consent screen**:
   - Choose **External**, fill in your App Name (`DriveAutoSync`) and email.
   - Under **Test users**, add your own Gmail address.
4. Go to **APIs & Services → Credentials → Create Credentials → OAuth client ID**:
   - Application type: **Desktop app**
   - Click **Create** and **Download JSON**.
5. Rename the downloaded file to `credentials.json` and place it in the project root folder (`DriveAutoSync/credentials.json`).

## Usage
- Double-click **`Launch DriveAutoSync.vbs`**, or run:
  ```bash
  python app.py
  ```
- Click **Connect Google Drive** once to authenticate.
- Drop files into `Desktop\DriveSync\IMP` or `Desktop\DriveSync\NORMAL`.
- Customize your schedule and tray settings inside the app (saved locally to `config.json`; see `config.example.json` for reference).

## Project Structure
- `app.py` — PySide6 GUI & system tray app
- `drive_sync.py` — Google Drive OAuth, upload, MD5 verification, and cleanup logic
- `config.py` — Local configuration and folder initialization
- `windows_startup.py` — Windows startup / Task Scheduler integration
- `Launch DriveAutoSync.vbs` — Windowless launcher for Windows

## License
MIT — see [LICENSE](LICENSE).
