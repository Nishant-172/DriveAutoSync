import argparse
import os
import re
import sys
import threading
from datetime import datetime
from pathlib import Path

import schedule
from PySide6.QtCore import QObject, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap, QPolygon
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSystemTrayIcon,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from config import CREDENTIALS_PATH, ensure_local_folders, load_config, save_config
from drive_sync import disconnect_drive, get_drive_service, is_authenticated, run_sync
from windows_startup import set_startup_enabled, sync_nightly_task

DARK_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #0f172a;
    color: #e2e8f0;
    font-family: "Segoe UI", sans-serif;
    font-size: 13px;
}
QFrame#Card {
    background-color: #1e293b;
    border: 1px solid #334155;
    border-radius: 10px;
}
QLineEdit {
    background-color: #0f172a;
    border: 1px solid #334155;
    border-radius: 6px;
    padding: 6px 10px;
    color: #f8fafc;
}
QPushButton {
    background-color: #2563eb;
    color: white;
    border: none;
    border-radius: 6px;
    padding: 7px 14px;
    font-weight: 600;
}
QPushButton:hover { background-color: #1d4ed8; }
QPushButton:disabled { background-color: #475569; color: #94a3b8; }
QPushButton#SecondaryBtn { background-color: #334155; }
QPushButton#SecondaryBtn:hover { background-color: #475569; }
QPushButton#SuccessBtn { background-color: #16a34a; }
QPushButton#SuccessBtn:hover { background-color: #15803d; }
QPushButton#DangerBtn { background-color: #dc2626; }
QPushButton#DangerBtn:hover { background-color: #b91c1c; }
QTextEdit {
    background-color: #0b1120;
    border: 1px solid #334155;
    border-radius: 8px;
    padding: 8px;
    font-family: Consolas, monospace;
    font-size: 12px;
    color: #cbd5e1;
}
QCheckBox { spacing: 8px; }
"""


def create_tray_icon() -> QIcon:
    """Create a crisp blue upload icon in memory."""
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor("#2563eb"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(4, 4, 56, 56, 14, 14)
    painter.setBrush(QColor("#ffffff"))
    arrow = QPolygon([
        QPoint(32, 14),
        QPoint(48, 32),
        QPoint(38, 32),
        QPoint(38, 48),
        QPoint(26, 48),
        QPoint(26, 32),
        QPoint(16, 32),
    ])
    painter.drawPolygon(arrow)
    painter.end()
    return QIcon(pixmap)


class WorkerSignals(QObject):
    log = Signal(str)
    sync_finished = Signal()
    auth_finished = Signal()


class DriveAutoSyncWindow(QMainWindow):
    def __init__(self, start_in_tray: bool = False):
        super().__init__()
        self.setWindowTitle("DriveAutoSync — IMP & NORMAL Drive Uploader")
        self.resize(780, 640)
        self.setMinimumSize(680, 560)

        self.config_data = load_config()
        self.sync_lock = threading.Lock()
        self.signals = WorkerSignals()
        self.signals.log.connect(self._append_log_ui)
        self.signals.sync_finished.connect(self._on_sync_finished)
        self.signals.auth_finished.connect(self._refresh_status)

        self.app_icon = create_tray_icon()
        self.setWindowIcon(self.app_icon)

        self._build_ui()
        self._setup_tray()
        self._refresh_status()
        self._configure_scheduler()

        self.sched_timer = QTimer(self)
        self.sched_timer.timeout.connect(schedule.run_pending)
        self.sched_timer.start(15000)

        if start_in_tray:
            QTimer.singleShot(100, self.hide)

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        header = QFrame(objectName="Card")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(16, 12, 16, 12)

        title_col = QVBoxLayout()
        title_lbl = QLabel("DriveAutoSync")
        title_lbl.setStyleSheet("font-size: 20px; font-weight: 700; color: #f8fafc;")
        sub_lbl = QLabel("Auto-upload IMP & NORMAL folders to Google Drive nightly, then permanently delete local files.")
        sub_lbl.setStyleSheet("color: #94a3b8; font-size: 12px;")
        title_col.addWidget(title_lbl)
        title_col.addWidget(sub_lbl)
        header_layout.addLayout(title_col, 1)

        self.auth_badge = QLabel("Checking...")
        self.auth_badge.setStyleSheet("padding: 6px 12px; border-radius: 8px; font-weight: 700;")
        header_layout.addWidget(self.auth_badge)
        root.addWidget(header)

        folders_card = QFrame(objectName="Card")
        f_grid = QGridLayout(folders_card)
        f_grid.setContentsMargins(16, 12, 16, 12)
        f_grid.setSpacing(8)

        f_title = QLabel("Local Folders (Drop files here to sync)")
        f_title.setStyleSheet("font-size: 14px; font-weight: 700;")
        f_grid.addWidget(f_title, 0, 0, 1, 4)

        self.imp_edit = QLineEdit(self.config_data["imp_folder"])
        self.imp_edit.setReadOnly(True)
        imp_browse = QPushButton("Browse", objectName="SecondaryBtn")
        imp_browse.clicked.connect(lambda: self._browse_folder("imp_folder", self.imp_edit))
        imp_open = QPushButton("Open", objectName="SecondaryBtn")
        imp_open.clicked.connect(lambda: self._open_folder(self.imp_edit.text()))

        f_grid.addWidget(QLabel("<b>IMP Folder:</b>"), 1, 0)
        f_grid.addWidget(self.imp_edit, 1, 1)
        f_grid.addWidget(imp_browse, 1, 2)
        f_grid.addWidget(imp_open, 1, 3)

        self.normal_edit = QLineEdit(self.config_data["normal_folder"])
        self.normal_edit.setReadOnly(True)
        norm_browse = QPushButton("Browse", objectName="SecondaryBtn")
        norm_browse.clicked.connect(lambda: self._browse_folder("normal_folder", self.normal_edit))
        norm_open = QPushButton("Open", objectName="SecondaryBtn")
        norm_open.clicked.connect(lambda: self._open_folder(self.normal_edit.text()))

        f_grid.addWidget(QLabel("<b>NORMAL Folder:</b>"), 2, 0)
        f_grid.addWidget(self.normal_edit, 2, 1)
        f_grid.addWidget(norm_browse, 2, 2)
        f_grid.addWidget(norm_open, 2, 3)
        f_grid.setColumnStretch(1, 1)
        root.addWidget(folders_card)

        sched_card = QFrame(objectName="Card")
        s_layout = QVBoxLayout(sched_card)
        s_layout.setContentsMargins(16, 12, 16, 12)
        s_layout.setSpacing(8)

        s_title = QLabel("Nightly Automation & Safety")
        s_title.setStyleSheet("font-size: 14px; font-weight: 700;")
        s_layout.addWidget(s_title)

        time_row = QHBoxLayout()
        self.sched_cb = QCheckBox("Daily Auto-Sync before sleep (24h HH:MM):")
        self.sched_cb.setChecked(bool(self.config_data.get("schedule_enabled", True)))
        self.sched_cb.toggled.connect(self._save_settings)
        self.time_edit = QLineEdit(self.config_data.get("schedule_time", "23:00"))
        self.time_edit.setFixedWidth(80)
        save_time_btn = QPushButton("Save Time", objectName="SecondaryBtn")
        save_time_btn.clicked.connect(self._save_settings)
        time_row.addWidget(self.sched_cb)
        time_row.addWidget(self.time_edit)
        time_row.addWidget(save_time_btn)
        time_row.addStretch()
        s_layout.addLayout(time_row)

        self.delete_cb = QCheckBox("Permanently delete local file after verified Drive upload (MD5 + size match)")
        self.delete_cb.setChecked(bool(self.config_data.get("delete_after_upload", True)))
        self.delete_cb.toggled.connect(self._save_settings)
        s_layout.addWidget(self.delete_cb)

        self.startup_cb = QCheckBox("Start minimized in System Tray on Windows login")
        self.startup_cb.setChecked(bool(self.config_data.get("run_on_startup", False)))
        self.startup_cb.toggled.connect(self._save_settings)
        s_layout.addWidget(self.startup_cb)

        root.addWidget(sched_card)

        btn_row = QHBoxLayout()
        self.auth_btn = QPushButton("Connect Google Drive")
        self.auth_btn.clicked.connect(self._toggle_auth)
        self.sync_btn = QPushButton("Sync Now", objectName="SuccessBtn")
        self.sync_btn.clicked.connect(lambda: self._run_sync_background(allow_interactive=True))
        tray_btn = QPushButton("Minimize to Tray", objectName="SecondaryBtn")
        tray_btn.clicked.connect(self.hide)

        btn_row.addWidget(self.auth_btn)
        btn_row.addWidget(self.sync_btn)
        btn_row.addStretch()
        btn_row.addWidget(tray_btn)
        root.addLayout(btn_row)

        log_card = QFrame(objectName="Card")
        log_layout = QVBoxLayout(log_card)
        log_layout.setContentsMargins(12, 10, 12, 12)
        log_title = QLabel("Activity Log")
        log_title.setStyleSheet("font-size: 14px; font-weight: 700;")
        self.log_box = QTextEdit()
        self.log_box.setReadOnly(True)
        log_layout.addWidget(log_title)
        log_layout.addWidget(self.log_box, 1)
        root.addWidget(log_card, 1)

        self._append_log_ui(f"Ready. IMP={self.imp_edit.text()} | NORMAL={self.normal_edit.text()}")

    def _setup_tray(self) -> None:
        self.tray = QSystemTrayIcon(self.app_icon, self)
        self.tray.setToolTip("DriveAutoSync")
        menu = QMenu()
        open_act = QAction("Open DriveAutoSync", self)
        open_act.triggered.connect(self._show_from_tray)
        sync_act = QAction("Sync Now", self)
        sync_act.triggered.connect(lambda: self._run_sync_background(allow_interactive=False))
        quit_act = QAction("Quit", self)
        quit_act.triggered.connect(self._quit_app)
        menu.addAction(open_act)
        menu.addAction(sync_act)
        menu.addSeparator()
        menu.addAction(quit_act)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _on_tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self._show_from_tray()

    def _show_from_tray(self) -> None:
        self.showNormal()
        self.activateWindow()
        self.raise_()

    def _append_log_ui(self, msg: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        self.log_box.append(f"[{ts}] {msg}")

    def _refresh_status(self) -> None:
        if is_authenticated():
            self.auth_badge.setText("Google Drive: Connected")
            self.auth_badge.setStyleSheet("background-color: #166534; color: white; padding: 6px 12px; border-radius: 8px; font-weight: 700;")
            self.auth_btn.setText("Disconnect Drive")
            self.auth_btn.setObjectName("DangerBtn")
        else:
            self.auth_badge.setText("Google Drive: Not Connected")
            self.auth_badge.setStyleSheet("background-color: #92400e; color: white; padding: 6px 12px; border-radius: 8px; font-weight: 700;")
            self.auth_btn.setText("Connect Google Drive")
            self.auth_btn.setObjectName("")
        self.auth_btn.style().unpolish(self.auth_btn)
        self.auth_btn.style().polish(self.auth_btn)

    def _browse_folder(self, key: str, line_edit: QLineEdit) -> None:
        selected = QFileDialog.getExistingDirectory(self, f"Select {key}", line_edit.text())
        if selected:
            line_edit.setText(selected)
            self.config_data[key] = selected
            ensure_local_folders(self.config_data)
            save_config(self.config_data)
            self.signals.log.emit(f"Updated {key}: {selected}")

    def _open_folder(self, path_str: str) -> None:
        Path(path_str).mkdir(parents=True, exist_ok=True)
        os.startfile(path_str)

    def _save_settings(self) -> None:
        time_str = self.time_edit.text().strip()
        if not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", time_str):
            QMessageBox.critical(self, "Invalid Time", "Enter time in 24-hour HH:MM format (e.g. 23:00).")
            self.time_edit.setText(self.config_data.get("schedule_time", "23:00"))
            return

        self.config_data["schedule_enabled"] = self.sched_cb.isChecked()
        self.config_data["schedule_time"] = time_str
        self.config_data["delete_after_upload"] = self.delete_cb.isChecked()
        self.config_data["run_on_startup"] = self.startup_cb.isChecked()
        save_config(self.config_data)

        set_startup_enabled(self.config_data["run_on_startup"])
        ok, msg = sync_nightly_task(self.config_data["schedule_enabled"], time_str)
        self._configure_scheduler()
        self.signals.log.emit(msg if ok else f"Task Scheduler note: {msg}")

    def _configure_scheduler(self) -> None:
        schedule.clear()
        if self.config_data.get("schedule_enabled", True):
            t = self.config_data.get("schedule_time", "23:00")
            schedule.every().day.at(t).do(self._run_sync_background, allow_interactive=False)
            self.signals.log.emit(f"Nightly auto-sync scheduled daily at {t}.")

    def _toggle_auth(self) -> None:
        if is_authenticated():
            disconnect_drive()
            self._refresh_status()
            self.signals.log.emit("Disconnected Google Drive account.")
            return

        if not CREDENTIALS_PATH.exists():
            QMessageBox.warning(
                self,
                "credentials.json Missing",
                f"Place your Google OAuth Desktop 'credentials.json' in:\n{CREDENTIALS_PATH.parent}\n\nSee README.md for setup steps.",
            )
            return

        def worker():
            try:
                self.signals.log.emit("Opening browser for Google Drive sign-in...")
                get_drive_service(allow_interactive=True)
                self.signals.log.emit("Google Drive connected successfully!")
            except Exception as exc:
                self.signals.log.emit(f"Sign-in failed: {exc}")
            finally:
                self.signals.auth_finished.emit()

        threading.Thread(target=worker, daemon=True).start()

    def _run_sync_background(self, allow_interactive: bool = True) -> None:
        if not self.sync_lock.acquire(blocking=False):
            self.signals.log.emit("Sync already in progress...")
            return

        self.sync_btn.setEnabled(False)
        self.sync_btn.setText("Syncing...")

        def worker():
            try:
                run_sync(self.config_data, allow_interactive=allow_interactive, log_cb=self.signals.log.emit)
            except Exception as exc:
                self.signals.log.emit(f"Sync error: {exc}")
            finally:
                self.sync_lock.release()
                self.signals.sync_finished.emit()

        threading.Thread(target=worker, daemon=True).start()

    def _on_sync_finished(self) -> None:
        self.sync_btn.setEnabled(True)
        self.sync_btn.setText("Sync Now")
        self._refresh_status()

    def closeEvent(self, event) -> None:
        if self.config_data.get("minimize_to_tray", True):
            event.ignore()
            self.hide()
            self.tray.showMessage("DriveAutoSync", "Running in the background. Right-click tray icon to open or quit.", QSystemTrayIcon.MessageIcon.Information, 2500)
        else:
            self._quit_app()

    def _quit_app(self) -> None:
        self.tray.hide()
        QApplication.quit()


def main() -> None:
    parser = argparse.ArgumentParser(description="DriveAutoSync Desktop App")
    parser.add_argument("--tray", action="store_true", help="Start minimized in system tray")
    parser.add_argument("--sync-now", action="store_true", help="Run headless sync once and exit")
    args = parser.parse_args()

    cfg = load_config()
    if args.sync_now:
        run_sync(cfg, allow_interactive=False)
        return

    qt_app = QApplication(sys.argv)
    qt_app.setQuitOnLastWindowClosed(False)
    qt_app.setStyleSheet(DARK_STYLESHEET)

    win = DriveAutoSyncWindow(start_in_tray=args.tray)
    if not args.tray:
        win.show()
    sys.exit(qt_app.exec())


if __name__ == "__main__":
    main()
