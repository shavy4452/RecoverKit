from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QFont, QPixmap
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
    QLabel, QLineEdit, QMainWindow, QMessageBox, QPushButton, QPlainTextEdit,
    QProgressBar, QTabWidget, QVBoxLayout, QWidget, QSplitter, QSizePolicy,
)

from .recovery import find_winfr, run_recovery
from .repair import inspect_file, repair_file
from .engine import carve, hash_file, find_live, SECTOR_SIZE

from PIL import Image
from io import BytesIO


class RecoveryWorker(QThread):
    output = Signal(str)
    finished_code = Signal(int)
    preview_ready = Signal(str)
    progress = Signal(int)
    summary = Signal(int, int)

    def __init__(self, source: str, destination: Path, mode: str, patterns: list[str],
                 raw_volume=None):
        super().__init__()
        self.source = source
        self.destination = destination
        self.mode = mode
        self.patterns = patterns
        self.raw_volume = raw_volume
        self.saved_count = 0
        self.failed_count = 0

    def run(self):
        try:
            self.destination.mkdir(parents=True, exist_ok=True)
            if self.raw_volume is not None:
                source_path = Path(self.source)
                if source_path.is_file():
                    self.output.emit(f"Reading disk image: {source_path}")
                    data = source_path.read_bytes()
                else:
                    raise RuntimeError(
                        "Raw sector mode currently accepts a disk-image file. "
                        "Direct physical-volume access is not implemented in this build."
                    )
                sectors = len(data) // SECTOR_SIZE
                self.output.emit(f"Loaded {len(data):,} bytes ({sectors:,} sectors).")
                live = find_live(data)
                if live:
                    self.output.emit("Recognized signatures: " + ", ".join(
                        f"{name}: {count}" for name, count in live.items()
                    ))
                candidates = carve(data)
                self.output.emit(f"Found {len(candidates):,} file candidates.")
                total = max(len(candidates), 1)
                for idx, candidate in enumerate(candidates):
                    suffix = candidate["extension"]
                    out_path = self.destination / f"recovered_{idx + 1:04d}{suffix}"
                    try:
                        end = candidate.get("end_offset") or (
                            candidate["offset"] + candidate["size_estimate"]
                        )
                        out_path.write_bytes(data[candidate["offset"]:end])
                        digest = hash_file(out_path)
                        self.saved_count += 1
                        self.output.emit(
                            f"Saved {out_path.name} · {candidate['name']} · "
                            f"{out_path.stat().st_size:,} bytes · SHA-256 {digest[:16]}…"
                        )
                        self.preview_ready.emit(str(out_path))
                    except Exception as exc:
                        self.failed_count += 1
                        self.output.emit(f"Could not save candidate {idx + 1}: {exc}")
                    self.progress.emit(int((idx + 1) * 100 / total))
                self.summary.emit(self.saved_count, self.failed_count)
                self.finished_code.emit(0 if self.saved_count else 1)
            else:
                process = run_recovery(self.source, self.destination, self.mode, self.patterns)
                if process.stdout:
                    for line in process.stdout:
                        clean = line.rstrip()
                        if clean:
                            self.output.emit(clean)
                code = process.wait()
                self.finished_code.emit(code)
        except Exception as exc:
            self.output.emit(f"ERROR: {exc}")
            self.finished_code.emit(1)


class RecoverKit(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("RecoverKit | Recovery & Repair Studio")
        self.resize(1220, 860)
        self.setMinimumSize(980, 700)
        self.worker: RecoveryWorker | None = None
        self._last_repair_source: Path | None = None
        self._last_repair_output: Path | None = None
        self._apply_theme()

        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(26, 22, 26, 18)
        layout.setSpacing(16)

        header = QHBoxLayout()
        brand = QVBoxLayout()
        title = QLabel("RecoverKit")
        title.setObjectName("appTitle")
        subtitle = QLabel("FILE RECOVERY  /  DISK ANALYSIS  /  FILE REPAIR")
        subtitle.setObjectName("eyebrow")
        brand.addWidget(title)
        brand.addWidget(subtitle)
        header.addLayout(brand)
        header.addStretch()
        self.status_dot = QLabel("●")
        self.status_dot.setObjectName("statusDot")
        header.addWidget(self.status_dot)
        self.status = QLabel("Ready")
        self.status.setObjectName("statusText")
        header.addWidget(self.status)
        layout.addLayout(header)

        hero = QFrame()
        hero.setObjectName("hero")
        hero_layout = QHBoxLayout(hero)
        hero_layout.setContentsMargins(22, 18, 22, 18)
        hero_copy = QVBoxLayout()
        hero_title = QLabel("Recover with clarity.")
        hero_title.setObjectName("heroTitle")
        hero_desc = QLabel(
            "A local Windows workspace for recovering deleted data and checking damaged files. "
            "Review the source, destination and scan method before starting."
        )
        hero_desc.setObjectName("heroDesc")
        hero_desc.setWordWrap(True)
        hero_copy.addWidget(hero_title)
        hero_copy.addWidget(hero_desc)
        hero_layout.addLayout(hero_copy, 1)
        self.engine_badge = QLabel(
            "WINDOWS FILE RECOVERY  " + ("AVAILABLE" if find_winfr() else "NOT INSTALLED")
        )
        self.engine_badge.setObjectName("engineBadge")
        hero_layout.addWidget(self.engine_badge, 0, Qt.AlignVCenter)
        layout.addWidget(hero)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.addTab(self.make_recovery_tab(), "  Recover files  ")
        self.tabs.addTab(self.make_repair_tab(), "  Repair & inspect  ")
        layout.addWidget(self.tabs, 1)

        footer = QLabel(
            "SAFETY NOTE  ·  Stop using a drive as soon as you notice data loss. "
            "Save recovered files to a different physical drive. Always preserve the original "
            "when attempting repairs."
        )
        footer.setObjectName("footer")
        footer.setWordWrap(True)
        layout.addWidget(footer)

    def _apply_theme(self):
        self.setStyleSheet("""
            QMainWindow, QWidget {
                background: #0a1020; color: #e8edf8;
                font-family: 'Segoe UI'; font-size: 10pt;
            }
            QFrame#hero {
                background: #111d35; border: 1px solid #253b63; border-radius: 15px;
            }
            QFrame#panel {
                background: #101a2e; border: 1px solid #243653; border-radius: 13px;
            }
            QLabel#appTitle { color: #f4f7ff; font-size: 25pt; font-weight: 800; }
            QLabel#eyebrow { color: #7f9bc7; font-size: 8pt; font-weight: 700; letter-spacing: 1.4px; }
            QLabel#heroTitle { color: #f5f8ff; font-size: 17pt; font-weight: 750; }
            QLabel#heroDesc { color: #9eafcc; font-size: 9.5pt; }
            QLabel#engineBadge {
                background: #1b2c49; color: #a9c7ff; border: 1px solid #34517d;
                border-radius: 8px; padding: 10px 13px; font-size: 8pt; font-weight: 800;
            }
            QLabel#statusText { color: #a9bad5; font-weight: 700; }
            QLabel#statusDot { color: #4ade80; font-size: 15pt; }
            QLabel#muted { color: #91a2c0; }
            QLabel#fieldLabel { color: #d3def0; font-size: 9pt; font-weight: 700; }
            QLabel#sectionTitle { color: #f1f5ff; font-size: 12pt; font-weight: 750; }
            QLabel#sectionDesc { color: #8fa2c2; font-size: 9pt; }
            QLabel#metricValue { color: #f5f8ff; font-size: 19pt; font-weight: 800; }
            QLabel#metricLabel { color: #8ea2c2; font-size: 8pt; font-weight: 700; }
            QLabel#footer { color: #788ba9; font-size: 8.5pt; padding: 2px 4px; }
            QLineEdit, QComboBox, QPlainTextEdit {
                background: #0b1426; border: 1px solid #2b4063; border-radius: 8px;
                padding: 10px 11px; color: #edf3ff; selection-background-color: #326fe0;
            }
            QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus { border: 1px solid #5790ff; }
            QLineEdit:disabled, QComboBox:disabled { color: #64748b; }
            QComboBox::drop-down { border: 0; width: 28px; }
            QComboBox QAbstractItemView {
                background: #13213a; color: #edf3ff; selection-background-color: #285db7;
                border: 1px solid #344e78;
            }
            QPushButton {
                background: #326fe0; color: white; border: 0; border-radius: 8px;
                padding: 10px 17px; font-weight: 700; min-height: 20px;
            }
            QPushButton:hover { background: #4582f2; }
            QPushButton:pressed { background: #2459bc; }
            QPushButton:disabled { background: #25334c; color: #71819c; }
            QPushButton#secondary {
                background: #17243b; border: 1px solid #344b70; color: #c8d7f0;
            }
            QPushButton#secondary:hover { background: #213451; border-color: #5479b3; }
            QPushButton#danger {
                background: #3b1f2b; border: 1px solid #74384a; color: #ffc4cf;
            }
            QTabWidget::pane { border: 1px solid #243653; border-radius: 12px; top: -1px; }
            QTabBar::tab {
                background: #0e192c; color: #8397b8; padding: 12px 22px;
                margin-right: 5px; border-top-left-radius: 8px; border-top-right-radius: 8px;
                font-weight: 700;
            }
            QTabBar::tab:selected { background: #1b2c49; color: #f1f6ff; }
            QProgressBar {
                background: #0b1426; border: 1px solid #263b5c; border-radius: 5px;
                height: 9px; text-align: center; color: #dce8ff;
            }
            QProgressBar::chunk { background: #4b86f0; border-radius: 4px; }
        """)

    def panel(self, title: str, desc: str = ""):
        frame = QFrame()
        frame.setObjectName("panel")
        box = QVBoxLayout(frame)
        box.setContentsMargins(18, 16, 18, 18)
        box.setSpacing(11)
        heading = QLabel(title)
        heading.setObjectName("sectionTitle")
        box.addWidget(heading)
        if desc:
            description = QLabel(desc)
            description.setObjectName("sectionDesc")
            description.setWordWrap(True)
            box.addWidget(description)
        return frame, box

    def metric_card(self, label: str, value: str):
        card = QFrame()
        card.setObjectName("panel")
        box = QVBoxLayout(card)
        box.setContentsMargins(15, 12, 15, 12)
        value_label = QLabel(value)
        value_label.setObjectName("metricValue")
        label_widget = QLabel(label.upper())
        label_widget.setObjectName("metricLabel")
        box.addWidget(value_label)
        box.addWidget(label_widget)
        return card, value_label

    def make_recovery_tab(self):
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(13)

        metrics = QHBoxLayout()
        metrics.setSpacing(10)
        card, self.metric_mode = self.metric_card("Selected method", "Regular")
        metrics.addWidget(card, 1)
        card, self.metric_engine = self.metric_card("Recovery engine", "WinFR")
        metrics.addWidget(card, 1)
        card, self.metric_drive = self.metric_card("Source drive", "Not selected")
        metrics.addWidget(card, 1)
        card, self.metric_results = self.metric_card("Recovered items", "—")
        metrics.addWidget(card, 1)
        outer.addLayout(metrics)

        content = QSplitter(Qt.Horizontal)
        content.setChildrenCollapsible(False)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(12)

        frame, box = self.panel(
            "Recovery setup",
            "Choose where data is coming from, how deeply to scan, and where recovered files will be saved."
        )
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(10)

        grid.addWidget(self.field_label("SOURCE DRIVE"), 0, 0, 1, 2)
        self.source = QComboBox()
        self.source.addItems(self.drives())
        self.source.currentTextChanged.connect(self._refresh_recovery_summary)
        grid.addWidget(self.source, 1, 0, 1, 2)

        grid.addWidget(self.field_label("RECOVERY DESTINATION"), 2, 0, 1, 2)
        self.dest = QLineEdit()
        self.dest.setPlaceholderText(r"Example: E:\Recovered")
        grid.addWidget(self.dest, 3, 0)
        browse_dest = QPushButton("Browse")
        browse_dest.setObjectName("secondary")
        browse_dest.clicked.connect(self.browse_dest)
        grid.addWidget(browse_dest, 3, 1)

        grid.addWidget(self.field_label("SCAN METHOD"), 4, 0, 1, 2)
        self.mode = QComboBox()
        self.mode.addItems(["Regular", "Extensive", "Raw sector carve (disk image)"])
        self.mode.currentTextChanged.connect(self._refresh_recovery_summary)
        grid.addWidget(self.mode, 5, 0, 1, 2)

        grid.addWidget(self.field_label("FILE TYPE FILTERS"), 6, 0, 1, 2)
        self.filters = QLineEdit("*.docx *.pdf *.jpg *.png")
        self.filters.setPlaceholderText("Example: *.pdf *.jpg *.png")
        grid.addWidget(self.filters, 7, 0, 1, 2)

        self.destination_hint = QLabel(
            "For safety, choose a different physical drive from the source."
        )
        self.destination_hint.setObjectName("muted")
        self.destination_hint.setWordWrap(True)
        grid.addWidget(self.destination_hint, 8, 0, 1, 2)
        box.addLayout(grid)

        self.raw_note = QLabel(
            "RAW IMAGE MODE  ·  Select a disk image file (for example .img or .dd) as the source. "
            "Direct physical-drive raw scanning is not enabled in this version."
        )
        self.raw_note.setObjectName("muted")
        self.raw_note.setWordWrap(True)
        self.raw_note.setVisible(False)
        box.addWidget(self.raw_note)

        action_row = QHBoxLayout()
        self.scan_btn = QPushButton("Start recovery")
        self.scan_btn.clicked.connect(self.start_recovery)
        action_row.addWidget(self.scan_btn)
        self.clear_log_btn = QPushButton("Clear activity")
        self.clear_log_btn.setObjectName("secondary")
        self.clear_log_btn.clicked.connect(self.log_clear)
        action_row.addWidget(self.clear_log_btn)
        box.addLayout(action_row)
        left_layout.addWidget(frame)

        engine_frame, engine_box = self.panel("Engine status", "Requirements and selected scan details.")
        self.winfr_status = QLabel(
            "●  Windows File Recovery detected" if find_winfr()
            else "●  Windows File Recovery not found"
        )
        self.winfr_status.setObjectName("muted")
        engine_box.addWidget(self.winfr_status)
        self.scan_detail = QLabel("Select a scan method to see its requirements.")
        self.scan_detail.setObjectName("sectionDesc")
        self.scan_detail.setWordWrap(True)
        engine_box.addWidget(self.scan_detail)
        left_layout.addWidget(engine_frame)
        left_layout.addStretch()

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(12)

        activity_frame, activity_box = self.panel("Scan activity", "Live messages, engine output and recovery results.")
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setValue(0)
        self.progress.setVisible(False)
        activity_box.addWidget(self.progress)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setPlaceholderText("Your scan output will appear here. Start a scan to see live activity.")
        self.log.setMinimumHeight(250)
        activity_box.addWidget(self.log, 1)
        right_layout.addWidget(activity_frame, 3)

        preview_frame, preview_box = self.panel("File preview", "A quick look at the most recently recovered item.")
        self.preview_label = QLabel("No recovered file selected")
        self.preview_label.setObjectName("muted")
        self.preview_label.setAlignment(Qt.AlignCenter)
        preview_box.addWidget(self.preview_label)
        self.preview_img = QLabel("PREVIEW")
        self.preview_img.setAlignment(Qt.AlignCenter)
        self.preview_img.setMinimumHeight(150)
        self.preview_img.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.preview_img.setStyleSheet(
            "background:#0a1425;border:1px dashed #30496f;border-radius:9px;color:#7186a7;padding:12px;"
        )
        preview_box.addWidget(self.preview_img, 1)
        right_layout.addWidget(preview_frame, 2)

        content.addWidget(left)
        content.addWidget(right)
        content.setStretchFactor(0, 5)
        content.setStretchFactor(1, 6)
        outer.addWidget(content, 1)
        self._refresh_recovery_summary()
        return page

    def make_repair_tab(self):
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(13)

        summary = QFrame()
        summary.setObjectName("hero")
        summary_layout = QVBoxLayout(summary)
        summary_layout.setContentsMargins(18, 15, 18, 15)
        label = QLabel("Inspect first. Repair a copy.")
        label.setObjectName("heroTitle")
        desc = QLabel(
            "RecoverKit checks supported file structures and attempts format-aware repair. "
            "It does not recreate data that has been overwritten or completely lost."
        )
        desc.setObjectName("heroDesc")
        desc.setWordWrap(True)
        summary_layout.addWidget(label)
        summary_layout.addWidget(desc)
        outer.addWidget(summary)

        picker_frame, picker_box = self.panel(
            "Select a file",
            "Choose a damaged or questionable file to inspect. The source file remains unchanged."
        )
        row = QHBoxLayout()
        self.repair_path = QLineEdit()
        self.repair_path.setPlaceholderText("Choose a file to inspect or repair…")
        row.addWidget(self.repair_path, 1)
        browse = QPushButton("Browse files")
        browse.setObjectName("secondary")
        browse.clicked.connect(self.browse_repair)
        row.addWidget(browse)
        picker_box.addLayout(row)

        self.file_facts = QLabel("No file selected")
        self.file_facts.setObjectName("muted")
        self.file_facts.setWordWrap(True)
        picker_box.addWidget(self.file_facts)
        actions = QHBoxLayout()
        self.check_btn = QPushButton("Check integrity")
        self.check_btn.clicked.connect(self.check_file)
        actions.addWidget(self.check_btn)
        self.repair_btn = QPushButton("Attempt repair")
        self.repair_btn.clicked.connect(self.repair_selected)
        actions.addWidget(self.repair_btn)
        actions.addStretch()
        picker_box.addLayout(actions)
        outer.addWidget(picker_frame)

        result_frame, result_box = self.panel(
            "Inspection & repair report",
            "Results include the detected status, output path and SHA-256 when a repaired copy is created."
        )
        self.repair_status = QLabel("WAITING FOR FILE")
        self.repair_status.setObjectName("engineBadge")
        result_box.addWidget(self.repair_status, 0, Qt.AlignLeft)
        self.repair_result = QPlainTextEdit()
        self.repair_result.setReadOnly(True)
        self.repair_result.setPlaceholderText("Select a file and run an integrity check or repair.")
        self.repair_result.setMinimumHeight(210)
        result_box.addWidget(self.repair_result, 1)
        outer.addWidget(result_frame, 1)

        supported = QLabel(
            "FORMAT COVERAGE  ·  JPEG, PNG, BMP, TIFF, GIF, WEBP, PDF, ZIP / Office archives, "
            "OLE2 legacy Office, MP4 and WAV. Results are best-effort and format-dependent."
        )
        supported.setObjectName("footer")
        supported.setWordWrap(True)
        outer.addWidget(supported)
        self.repair_path.textChanged.connect(self._update_file_facts)
        return page

    @staticmethod
    def field_label(text: str):
        label = QLabel(text)
        label.setObjectName("fieldLabel")
        return label

    @staticmethod
    def drives():
        import string
        return [f"{drive}:" for drive in string.ascii_uppercase if os.path.exists(f"{drive}:\\")]

    def _refresh_recovery_summary(self, *_):
        if not hasattr(self, "mode"):
            return
        mode = self.mode.currentText()
        source = self.source.currentText() if self.source.count() else "No drive"
        raw = mode.startswith("Raw")
        self.metric_mode.setText("Raw image" if raw else mode)
        self.metric_engine.setText("Built-in carver" if raw else "WinFR")
        self.metric_drive.setText(source)
        self.raw_note.setVisible(raw)
        if raw:
            self.scan_detail.setText(
                "Disk-image signature carving. Choose a disk image in the source field workflow; "
                "physical drive scanning is disabled here."
            )
            self.destination_hint.setText(
                "Choose a destination with enough free space. Prefer another physical disk."
            )
            self.scan_btn.setText("Choose image & carve")
        else:
            self.scan_detail.setText(
                "Uses Microsoft Windows File Recovery. It may require an elevated (Administrator) session."
            )
            self.destination_hint.setText(
                "The destination must be on a different drive from the source. Do not recover to the source."
            )
            self.scan_btn.setText("Start recovery")
        self.scan_btn.setEnabled(True)

    def browse_dest(self):
        path = QFileDialog.getExistingDirectory(self, "Choose recovery destination")
        if path:
            self.dest.setText(path)

    def browse_repair(self):
        path, _ = QFileDialog.getOpenFileName(self, "Select file to inspect")
        if path:
            self.repair_path.setText(path)

    def log_clear(self):
        self.log.clear()
        self.metric_results.setText("—")

    def start_recovery(self):
        mode = self.mode.currentText()
        raw = mode.startswith("Raw")
        source = self.source.currentText()
        if raw:
            image_path, _ = QFileDialog.getOpenFileName(
                self, "Select disk image", "", "Disk images (*.img *.dd *.raw *.bin);;All files (*)"
            )
            if not image_path:
                return
            source = image_path

        destination_text = self.dest.text().strip()
        if not destination_text:
            QMessageBox.warning(self, "Destination required", "Choose a recovery destination folder.")
            return
        destination = Path(destination_text)
        try:
            destination.mkdir(parents=True, exist_ok=True)
            if not destination.is_dir():
                raise OSError("The destination is not a folder.")
        except OSError as exc:
            QMessageBox.warning(self, "Destination unavailable", str(exc))
            return

        if not raw:
            if not source:
                QMessageBox.warning(self, "Source unavailable", "No source drive is available.")
                return
            if destination.drive.casefold() == source.casefold():
                QMessageBox.critical(
                    self, "Unsafe destination",
                    "Choose a destination on a different drive from the source drive."
                )
                return
            if not find_winfr():
                QMessageBox.critical(
                    self, "Recovery engine missing",
                    "Windows File Recovery (winfr.exe) was not found. Install it from the Microsoft Store."
                )
                return
            patterns = self.filters.text().split() or ["*.*"]
            selected_mode = mode
        else:
            if Path(source).resolve() == destination.resolve() or (
                Path(source).is_file() and destination.resolve().is_relative_to(Path(source).resolve())
            ):
                QMessageBox.critical(self, "Unsafe destination", "Choose a separate output folder.")
                return
            patterns = []
            selected_mode = "Raw sector carve"

        self.log.clear()
        self.progress.setVisible(True)
        self.progress.setRange(0, 100 if raw else 0)
        self.progress.setValue(0)
        self.scan_btn.setEnabled(False)
        self.status.setText("Carving image…" if raw else "Scanning…")
        self.status_dot.setStyleSheet("color:#fbbf24;")
        self.metric_results.setText("Running")
        self.log.appendPlainText(f"Source: {source}")
        self.log.appendPlainText(f"Destination: {destination}")
        self.log.appendPlainText(f"Method: {selected_mode}")
        self.log.appendPlainText("Starting recovery. Avoid writing to the source media.")

        self.worker = RecoveryWorker(
            source, destination, selected_mode, patterns,
            raw_volume=source if raw else None
        )
        self.worker.output.connect(self.log.appendPlainText)
        self.worker.finished_code.connect(self.recovery_done)
        self.worker.preview_ready.connect(self.preview_updated)
        self.worker.progress.connect(self.progress.setValue)
        self.worker.summary.connect(self._recovery_summary)
        self.worker.start()

    def _recovery_summary(self, saved: int, failed: int):
        self.metric_results.setText(str(saved))
        self.log.appendPlainText(f"Saved: {saved}  |  Failed: {failed}")

    def recovery_done(self, code: int):
        self.scan_btn.setEnabled(True)
        self.progress.setVisible(False)
        self.status.setText("Completed" if code == 0 else "Needs attention")
        self.status_dot.setStyleSheet(
            "color:#4ade80;" if code == 0 else "color:#fbbf24;"
        )
        if self.metric_results.text() == "Running":
            self.metric_results.setText("Check log")
        self.log.appendPlainText(
            "\nProcess completed successfully." if code == 0
            else f"\nProcess exited with code {code}. Review the details above."
        )

    def preview_updated(self, path: str):
        file_path = Path(path)
        self.preview_label.setText(file_path.name)
        try:
            with Image.open(file_path) as img:
                img.thumbnail((520, 340), Image.Resampling.LANCZOS)
                buffer = BytesIO()
                img.save(buffer, format="PNG")
                pixmap = QPixmap()
                if pixmap.loadFromData(buffer.getvalue()):
                    self.preview_img.setPixmap(pixmap)
                    self.preview_img.setText("")
                    return
        except Exception:
            pass

        try:
            size = file_path.stat().st_size
            with file_path.open("rb") as stream:
                header = stream.read(48)
            details = (
                f"{file_path.suffix.upper() or 'UNKNOWN'} FILE\n"
                f"{size:,} bytes\n\n"
                f"HEADER BYTES\n{header.hex(' ').upper()}"
            )
            self.preview_img.setPixmap(QPixmap())
            self.preview_img.setText(details)
            self.preview_img.setStyleSheet(
                "background:#0a1425;border:1px solid #30496f;border-radius:9px;"
                "color:#9db2d3;padding:18px;font-family:Consolas;font-size:9pt;"
            )
        except OSError as exc:
            self.preview_img.setText(f"Preview unavailable\n{exc}")

    def _update_file_facts(self, value: str):
        path = Path(value.strip()) if value.strip() else None
        if not path or not path.is_file():
            self.file_facts.setText("No valid file selected")
            return
        try:
            stat = path.stat()
            self.file_facts.setText(
                f"{path.name}   ·   {stat.st_size:,} bytes   ·   "
                f"{stat.st_size / (1024 * 1024):.2f} MB   ·   {path.suffix.upper() or 'NO EXTENSION'}"
            )
        except OSError as exc:
            self.file_facts.setText(f"Unable to read file details: {exc}")

    def check_file(self):
        path = Path(self.repair_path.text().strip())
        if not path.is_file():
            QMessageBox.warning(self, "Select a file", "Choose an existing file first.")
            return
        try:
            ok, message = inspect_file(path)
            digest = hash_file(path)
            size = path.stat().st_size
            status_text = "INTEGRITY CHECK PASSED" if ok else "ISSUES DETECTED"
            self.repair_status.setText(status_text)
            self.repair_result.appendPlainText(
                f"FILE: {path}\n"
                f"SIZE: {size:,} bytes ({size / (1024 * 1024):.2f} MB)\n"
                f"SHA-256: {digest}\n"
                f"RESULT: {status_text}\n"
                f"DETAILS: {message}\n"
                + ("-" * 72)
            )
        except Exception as exc:
            self.repair_status.setText("INSPECTION FAILED")
            self.repair_result.appendPlainText(f"Could not inspect {path.name}: {exc}")

    def repair_selected(self):
        source = Path(self.repair_path.text().strip())
        if not source.is_file():
            QMessageBox.warning(self, "Select a file", "Choose an existing file first.")
            return
        suffix = source.suffix.lower()
        default_name = source.stem + "_repaired" + suffix if suffix else source.stem + "_repaired"
        destination, _ = QFileDialog.getSaveFileName(
            self, "Save repaired copy", str(source.with_name(default_name))
        )
        if not destination:
            return
        dest = Path(destination)
        try:
            if dest.resolve() == source.resolve():
                QMessageBox.critical(self, "Unsafe output", "The repaired copy must use a different filename.")
                return
        except OSError:
            pass

        self.repair_status.setText("REPAIR IN PROGRESS")
        self.repair_result.appendPlainText(f"Repairing: {source}")
        try:
            ok, message = repair_file(source, dest)
            if ok:
                digest = hash_file(dest)
                size = dest.stat().st_size
                self._last_repair_source = source
                self._last_repair_output = dest
                self.repair_status.setText("REPAIRED COPY CREATED")
                self.repair_result.appendPlainText(
                    f"OUTPUT: {dest}\nSIZE: {size:,} bytes\nSHA-256: {digest}\n"
                    f"ENGINE REPORT: {message}\n"
                    "Note: successful output creation does not guarantee every byte is valid."
                )
            else:
                self.repair_status.setText("REPAIR NOT POSSIBLE")
                self.repair_result.appendPlainText(f"REPAIR RESULT: {message}")
        except Exception as exc:
            self.repair_status.setText("REPAIR FAILED")
            self.repair_result.appendPlainText(f"Repair failed: {exc}")


def main():
    app = QApplication(sys.argv)
    app.setFont(QFont("Segoe UI", 10))
    window = RecoverKit()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
