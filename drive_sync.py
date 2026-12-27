import hashlib
import logging
import mimetypes
import os
import time
from pathlib import Path
from typing import Callable, Optional

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaIoBaseUpload

from config import APP_DIR, CREDENTIALS_PATH, LOG_PATH, TOKEN_PATH

SYNC_LOCK_PATH = APP_DIR / ".sync.lock"

SCOPES = ["https://www.googleapis.com/auth/drive"]

SKIP_EXTENSIONS = {".crdownload", ".part", ".tmp", ".opdownload", ".partial"}
SKIP_FILENAMES = {"desktop.ini", "thumbs.db", ".ds_store"}
CHUNK_SIZE = 5 * 1024 * 1024  # 5 MB resumable chunks

logger = logging.getLogger("DriveAutoSync")
if not logger.handlers:
    logger.setLevel(logging.INFO)
    file_handler = logging.FileHandler(LOG_PATH, encoding="utf-8")
    file_handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    logger.addHandler(file_handler)


def is_authenticated() -> bool:
    """Return True if a valid or refreshable token exists."""
    if not TOKEN_PATH.exists():
        return False
    try:
        creds = Credentials.from_authorized_user_file(str(TOKEN_PATH), SCOPES)
        return bool(creds and (creds.valid or creds.refresh_token))
    except Exception:
        return False


def get_drive_service(allow_interactive: bool = True):
    """Authenticate and return a Google Drive v3 service client."""
    creds: Optional[Credentials] = None
    if TOKEN_PATH.exists():
        creds = Credentials.from_authorized_user_file(str(TOKEN_PATH), SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not allow_interactive:
                raise RuntimeError("Google Drive is not connected. Open the app and sign in first.")
            if not CREDENTIALS_PATH.exists():
                raise FileNotFoundError(
                    f"Missing {CREDENTIALS_PATH.name}. Place your Google OAuth Desktop credentials.json in {CREDENTIALS_PATH.parent}"
                )
            flow = InstalledAppFlow.from_client_secrets_file(str(CREDENTIALS_PATH), SCOPES)
            creds = flow.run_local_server(port=0)

        with open(TOKEN_PATH, "w", encoding="utf-8") as token_file:
            token_file.write(creds.to_json())

    return build("drive", "v3", credentials=creds, cache_discovery=False)


def disconnect_drive() -> None:
    """Remove saved OAuth token."""
    if TOKEN_PATH.exists():
        TOKEN_PATH.unlink()


def compute_md5(file_path: Path) -> str:
    """Compute MD5 hex digest for a local file."""
    hasher = hashlib.md5()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def is_file_ready(file_path: Path) -> bool:
    """Skip system/temp/incomplete files or files locked by another process."""
    if not file_path.is_file():
        return False
    name_lower = file_path.name.lower()
    if name_lower in SKIP_FILENAMES or name_lower.startswith("~$"):
        return False
    if file_path.suffix.lower() in SKIP_EXTENSIONS:
        return False
    try:
        # Attempt exclusive rename-in-place or read check to ensure download finished
        with open(file_path, "rb"):
            pass
        return True
    except OSError:
        return False


def find_or_create_folder(service, folder_name: str, parent_id: Optional[str] = None) -> str:
    """Find an existing non-trashed Drive folder by name, or create it."""
    escaped = folder_name.replace("'", "\\'")
    query = (
        f"name = '{escaped}' and mimeType = 'application/vnd.google-apps.folder' "
        f"and trashed = false"
    )
    if parent_id:
        query += f" and '{parent_id}' in parents"
    else:
        query += " and 'root' in parents"

    resp = service.files().list(q=query, spaces="drive", fields="files(id, name)", pageSize=5).execute()
    files = resp.get("files", [])
    if files:
        return files[0]["id"]

    metadata = {
        "name": folder_name,
        "mimeType": "application/vnd.google-apps.folder",
    }
    if parent_id:
        metadata["parents"] = [parent_id]

    created = service.files().create(body=metadata, fields="id").execute()
    return created["id"]


def upload_and_verify(
    service,
    local_path: Path,
    drive_folder_id: str,
    delete_after_upload: bool = True,
    log_cb: Optional[Callable[[str], None]] = None,
) -> bool:
    """Upload a single file to Drive, verify integrity, and permanently delete if verified."""
    local_size = local_path.stat().st_size
    local_md5 = compute_md5(local_path)
    mime_type, _ = mimetypes.guess_type(str(local_path))
    mime_type = mime_type or "application/octet-stream"

    file_metadata = {
        "name": local_path.name,
        "parents": [drive_folder_id],
    }

    # Open the file explicitly so the handle is guaranteed closed before os.remove() on Windows.
    response = None
    with open(local_path, "rb") as fh:
        media = MediaIoBaseUpload(fh, mimetype=mime_type, resumable=True, chunksize=CHUNK_SIZE)
        request = service.files().create(
            body=file_metadata,
            media_body=media,
            fields="id, name, size, md5Checksum",
        )
        while response is None:
            status, response = request.next_chunk()
            if status and log_cb:
                pct = int(status.progress() * 100)
                log_cb(f"Uploading {local_path.name}: {pct}%")

    drive_id = response.get("id")
    drive_size = int(response.get("size", -1))
    drive_md5 = response.get("md5Checksum")

    verified = bool(drive_id) and (drive_size == local_size) and (drive_md5 == local_md5)
    if not verified:
        msg = f"Verification failed for {local_path.name} (local={local_size}/{local_md5}, drive={drive_size}/{drive_md5}). Kept local file."
        logger.error(msg)
        if log_cb:
            log_cb(msg)
        return False

    if delete_after_upload:
        last_err: Optional[OSError] = None
        for delay in (0.0, 0.25, 0.5, 1.0):
            if delay:
                time.sleep(delay)
            try:
                os.remove(local_path)
                last_err = None
                break
            except PermissionError as exc:
                last_err = exc
        if last_err is not None:
            raise last_err
        msg = f"Uploaded & permanently deleted: {local_path.name}"
    else:
        msg = f"Uploaded (kept local): {local_path.name}"

    logger.info(msg)
    if log_cb:
        log_cb(msg)
    return True


def _sync_directory(
    service,
    local_dir: Path,
    drive_folder_id: str,
    delete_after_upload: bool,
    log_cb: Optional[Callable[[str], None]],
) -> tuple[int, int]:
    """Recursively upload all ready files in local_dir to drive_folder_id."""
    uploaded_count = 0
    failed_count = 0

    if not local_dir.exists():
        return 0, 0

    for entry in sorted(local_dir.iterdir()):
        if entry.is_dir():
            sub_drive_id = find_or_create_folder(service, entry.name, parent_id=drive_folder_id)
            up, fail = _sync_directory(service, entry, sub_drive_id, delete_after_upload, log_cb)
            uploaded_count += up
            failed_count += fail
            # Remove empty subfolder after all files inside are deleted
            if delete_after_upload:
                try:
                    if not any(entry.iterdir()):
                        entry.rmdir()
                except OSError:
                    pass
        elif is_file_ready(entry):
            try:
                ok = upload_and_verify(service, entry, drive_folder_id, delete_after_upload, log_cb)
                if ok:
                    uploaded_count += 1
                else:
                    failed_count += 1
            except (HttpError, OSError) as exc:
                failed_count += 1
                err_msg = f"Error uploading {entry.name}: {exc}"
                logger.error(err_msg)
                if log_cb:
                    log_cb(err_msg)

    return uploaded_count, failed_count


def _acquire_process_lock():
    """Acquire a non-blocking cross-process lock file so GUI timer and Task Scheduler don't collide."""
    fh = open(SYNC_LOCK_PATH, "a+", encoding="utf-8")
    try:
        if os.name == "nt":
            import msvcrt

            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fh
    except OSError:
        fh.close()
        return None


def _release_process_lock(fh) -> None:
    """Release the cross-process lock file."""
    if fh is None:
        return
    try:
        if os.name == "nt":
            import msvcrt

            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass
    finally:
        fh.close()


def run_sync(
    config: dict,
    allow_interactive: bool = True,
    log_cb: Optional[Callable[[str], None]] = None,
) -> dict:
    """Sync both IMP and NORMAL folders to Google Drive."""
    def emit(msg: str) -> None:
        logger.info(msg)
        if log_cb:
            log_cb(msg)

    lock_fh = _acquire_process_lock()
    if lock_fh is None:
        msg = "Sync already running in another instance. Skipping duplicate run."
        emit(msg)
        return {"uploaded": 0, "failed": 0, "summary": msg}

    try:
        emit("Starting sync...")
        service = get_drive_service(allow_interactive=allow_interactive)

        targets = [
            (Path(config["imp_folder"]), config.get("drive_imp_folder_name", "IMP"), "IMP"),
            (Path(config["normal_folder"]), config.get("drive_normal_folder_name", "NORMAL"), "NORMAL"),
        ]

        total_uploaded = 0
        total_failed = 0

        for local_folder, drive_name, label in targets:
            local_folder.mkdir(parents=True, exist_ok=True)
            drive_folder_id = find_or_create_folder(service, drive_name, parent_id=None)
            emit(f"Checking {label} folder: {local_folder}")
            up, fail = _sync_directory(
                service,
                local_folder,
                drive_folder_id,
                bool(config.get("delete_after_upload", True)),
                log_cb,
            )
            total_uploaded += up
            total_failed += fail

        summary = f"Sync complete: {total_uploaded} uploaded, {total_failed} failed."
        emit(summary)
        return {"uploaded": total_uploaded, "failed": total_failed, "summary": summary}
    finally:
        _release_process_lock(lock_fh)
