from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal, QUrl
from PySide6.QtGui import QFont, QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QFileDialog, QFrame, QGridLayout,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow, QMessageBox,
    QPushButton, QPlainTextEdit, QProgressBar, QTabWidget, QVBoxLayout,
    QWidget, QSplitter, QSizePolicy, QTableWidget, QTableWidgetItem,
)

from .recovery import find_winfr, run_recovery
from .repair import inspect_file, repair_file
from .engine import carve, hash_file, find_live, SECTOR_SIZE
from .preview import MultiFormatPreview, file_category, format_bytes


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
                if not source_path.is_file():
                    raise RuntimeError(
                        "Raw sector mode accepts a disk-image file in this build. "
                        "Direct physical-volume scanning is not implemented."
                    )
                self.output.emit(f"Reading disk image: {source_path}")
                data = source_path.read_bytes()
                sectors = len(data) // SECTOR_SIZE
                self.output.emit(f"Loaded {len(data):,} bytes ({sectors:,} sectors).")
                live = find_live(data)
                if live:
                    self.output.emit("Recognized signatures: " + ", ".join(
                        f"{name}: {count}" for name, count in live.items()
                    ))
                candidates = carve(data)
                raw_tokens = [token.strip().lower() for token in " ".join(self.patterns).replace(",", " ").split()]
                if raw_tokens and not any(token in {"*", "*.*"} for token in raw_tokens):
                    wanted = {Path(token.replace("*", "").replace("?", "")).suffix.lower() for token in raw_tokens}
                    wanted.discard("")
                    if ".jpeg" in wanted:
                        wanted.add(".jpg")
                    if wanted.intersection({".docx", ".pptx", ".xlsx"}):
                        wanted.add(".zip")
                    candidates = [item for item in candidates if item["extension"].lower() in wanted]
                self.output.emit(f"Found {len(candidates):,} file candidates after applying the type filter.")
                total = max(len(candidates), 1)
                for idx, candidate in enumerate(candidates):
                    out_path = self.destination / f"recovered_{idx + 1:04d}{candidate['extension']}"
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
                self.finished_code.emit(process.wait())
        except Exception as exc:
            self.output.emit(f"ERROR: {exc}")
            self.finished_code.emit(1)


class RecoverKit(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("RecoverKit | Recovery & Repair Studio")
        self.resize(1460, 850)
        self.setMinimumSize(1100, 700)
        self.worker: RecoveryWorker | None = None
        self._applying_filter = False
        self._apply_theme()

        root = QWidget()
        root.setObjectName("appRoot")
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(24, 20, 24, 16)
        layout.setSpacing(14)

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
        hero_layout.setContentsMargins(20, 16, 20, 16)
        copy = QVBoxLayout()
        hero_title = QLabel("Recover with clarity.")
        hero_title.setObjectName("heroTitle")
        hero_desc = QLabel(
            "Scan locally, review recovered files before opening them, and inspect damaged files "
            "without changing the originals."
        )
        hero_desc.setObjectName("heroDesc")
        hero_desc.setWordWrap(True)
        copy.addWidget(hero_title)
        copy.addWidget(hero_desc)
        hero_layout.addLayout(copy, 1)
        self.engine_badge = QLabel(
            "WINDOWS FILE RECOVERY  " + ("AVAILABLE" if find_winfr() else "NOT INSTALLED")
        )
        self.engine_badge.setObjectName("engineBadge")
        hero_layout.addWidget(self.engine_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(hero)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.addTab(self.make_recovery_tab(), "  Recover files  ")
        self.tabs.addTab(self.make_repair_tab(), "  Repair & inspect  ")
        layout.addWidget(self.tabs, 1)

        footer = QLabel(
            "SAFETY NOTE  ·  Stop using a drive as soon as you notice data loss. "
            "Recover to a different physical drive. Previewing is read-only; file health "
            "indicators are not a guarantee that recovered data is complete."
        )
        footer.setObjectName("footer")
        footer.setWordWrap(True)
        layout.addWidget(footer)

    def _apply_theme(self):
        self.setStyleSheet("""
            QMainWindow { background: #0a1020; }
            QWidget {
                color: #e8edf8; font-family: 'Segoe UI'; font-size: 10pt;
            }
            QLabel { background: transparent; }
            QWidget#recoveryPage, QWidget#fieldGroup, QWidget#previewContainer { background: transparent; }
            QWidget#appRoot { background: #0a1020; }
            QScrollArea { border: 0; background: transparent; }
            QScrollArea > QWidget > QWidget { background: transparent; }
            QFrame#hero { background: #111d35; border: 1px solid #253b63; border-radius: 15px; }
            QFrame#panel { background: #101a2e; border: 1px solid #243653; border-radius: 13px; }
            QLabel#appTitle { color: #f4f7ff; font-size: 25pt; font-weight: 800; }
            QLabel#eyebrow { color: #7f9bc7; font-size: 8pt; font-weight: 700; }
            QLabel#heroTitle { color: #f5f8ff; font-size: 17pt; font-weight: 750; }
            QLabel#heroDesc { color: #9eafcc; font-size: 9.5pt; }
            QLabel#engineBadge {
                background: #1b2c49; color: #a9c7ff; border: 1px solid #34517d;
                border-radius: 8px; padding: 10px 13px; font-size: 8pt; font-weight: 800;
            }
            QLabel#statusText { color: #a9bad5; font-weight: 700; }
            QLabel#statusDot { color: #4ade80; font-size: 15pt; }
            QLabel#inlineStatus { color: #9db7df; font-size: 9pt; font-weight: 700; }
            QLabel#safetyHint { color: #91a7c7; font-size: 8.5pt; }
            QLabel#muted, QLabel#sectionDesc { color: #91a2c0; }
            QLabel#fieldLabel { color: #d3def0; font-size: 9pt; font-weight: 700; }
            QLabel#sectionTitle { color: #f1f5ff; font-size: 12pt; font-weight: 750; }
            QLabel#metricValue { color: #f5f8ff; font-size: 19pt; font-weight: 800; }
            QLabel#metricLabel { color: #8ea2c2; font-size: 8pt; font-weight: 700; }
            QLabel#footer { color: #788ba9; font-size: 8.5pt; padding: 2px 4px; }
            QLineEdit, QComboBox, QPlainTextEdit, QTableWidget {
                background: #0b1426; border: 1px solid #2b4063; border-radius: 8px;
                padding: 8px 10px; color: #edf3ff; selection-background-color: #326fe0;
                gridline-color: #253854;
            }
            QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus, QTableWidget:focus {
                border: 1px solid #5790ff;
            }
            QComboBox::drop-down { border: 0; width: 28px; }
            QComboBox QAbstractItemView {
                background: #13213a; color: #edf3ff; selection-background-color: #285db7;
            }
            QHeaderView::section {
                background: #14233b; color: #aebfda; border: 0;
                border-bottom: 1px solid #2b4063; padding: 8px; font-weight: 700;
            }
            QTableWidget::item { padding: 6px; border-bottom: 1px solid #1b2b43; }
            QPushButton {
                background: #326fe0; color: white; border: 0; border-radius: 8px;
                padding: 9px 15px; font-weight: 700; min-height: 20px;
            }
            QPushButton:hover { background: #4582f2; }
            QPushButton:pressed { background: #2459bc; }
            QPushButton:disabled { background: #25334c; color: #71819c; }
            QPushButton#secondary {
                background: #17243b; border: 1px solid #344b70; color: #c8d7f0;
            }
            QPushButton#secondary:hover { background: #213451; border-color: #5479b3; }
            QTabWidget { background: #0a1020; }
            QTabWidget::pane {
                background: #0a1020; border: 1px solid #243653;
                border-radius: 11px; top: -1px;
            }
            QTabBar { background: #0a1020; qproperty-drawBase: 0; }
            QTabBar::base { background: #0a1020; border: 0; }
            QTabBar::tab {
                background: #111d32; color: #8ea2c3; padding: 10px 22px;
                margin-right: 5px; border: 1px solid #243653;
                border-bottom: 0; border-top-left-radius: 8px;
                border-top-right-radius: 8px; font-weight: 700;
            }
            QTabBar::tab:selected { background: #1b2c49; color: #f1f6ff; }
            QTabBar::tab:hover:!selected { background: #172740; color: #dce8ff; }
            QSplitter { background: transparent; border: 0; }
            QSplitter::handle { background: #243653; border: 0; }
            QSplitter::handle:horizontal { width: 6px; margin: 2px 0; }
            QSplitter::handle:vertical { height: 6px; margin: 0 2px; }
            QSplitter::handle:hover { background: #3b75d6; }
            QTableWidget { alternate-background-color: #0f1b30; }
            QTableWidget::item:selected { background: #234b82; color: #ffffff; }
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
        box.setContentsMargins(16, 14, 16, 16)
        box.setSpacing(9)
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
        box.setContentsMargins(13, 10, 13, 10)
        value_label = QLabel(value)
        value_label.setObjectName("metricValue")
        label_widget = QLabel(label.upper())
        label_widget.setObjectName("metricLabel")
        box.addWidget(value_label)
        box.addWidget(label_widget)
        return card, value_label

    @staticmethod
    def field_label(text: str):
        label = QLabel(text)
        label.setObjectName("fieldLabel")
        return label

    @staticmethod
    def drives():
        import string
        return [f"{drive}:" for drive in string.ascii_uppercase if os.path.exists(f"{drive}:\\")]

    def make_recovery_tab(self):
        page = QWidget()
        page.setObjectName("recoveryPage")
        outer = QVBoxLayout(page)
        outer.setContentsMargins(12, 12, 12, 12)
        outer.setSpacing(10)

        metrics = QHBoxLayout()
        metrics.setSpacing(10)
        for title, value, attr in (
            ("Scan method", "Regular", "metric_mode"),
            ("Recovery engine", "WinFR", "metric_engine"),
            ("Source", "Not selected", "metric_drive"),
            ("Recovered", "0", "metric_results"),
        ):
            card, label = self.metric_card(title, value)
            card.setMaximumHeight(68)
            setattr(self, attr, label)
            metrics.addWidget(card, 1)
        outer.addLayout(metrics)

        setup_frame, setup_box = self.panel(
            "Recovery setup",
            "Select the source and output location, choose a scan method, then start the recovery."
        )
        setup_grid = QGridLayout()
        setup_grid.setContentsMargins(0, 2, 0, 0)
        setup_grid.setHorizontalSpacing(12)
        setup_grid.setVerticalSpacing(5)

        def field_group(caption: str, widget: QWidget) -> QWidget:
            group = QWidget()
            group.setObjectName("fieldGroup")
            group_layout = QVBoxLayout(group)
            group_layout.setContentsMargins(0, 0, 0, 0)
            group_layout.setSpacing(5)
            group_layout.addWidget(self.field_label(caption))
            group_layout.addWidget(widget)
            return group

        self.source = QComboBox()
        self.source.addItems(self.drives())
        self.source.currentTextChanged.connect(self._refresh_recovery_summary)
        setup_grid.addWidget(field_group("SOURCE DRIVE", self.source), 0, 0)

        self.dest = QLineEdit()
        self.dest.setPlaceholderText("Choose a folder on a separate physical drive")
        destination_widget = QWidget()
        destination_row = QHBoxLayout(destination_widget)
        destination_row.setContentsMargins(0, 0, 0, 0)
        destination_row.setSpacing(6)
        destination_row.addWidget(self.dest, 1)
        browse_dest = QPushButton("Browse")
        browse_dest.setObjectName("secondary")
        browse_dest.clicked.connect(self.browse_dest)
        destination_row.addWidget(browse_dest)
        setup_grid.addWidget(field_group("RECOVERY DESTINATION", destination_widget), 0, 1)

        self.mode = QComboBox()
        self.mode.addItems(["Regular", "Extensive", "Raw sector carve (disk image)"])
        self.mode.currentTextChanged.connect(self._refresh_recovery_summary)
        setup_grid.addWidget(field_group("SCAN METHOD", self.mode), 0, 2)

        self.filters = QLineEdit("*.docx *.pdf *.jpg *.png")
        self.filters.setPlaceholderText("Example: *.pdf *.jpg *.png")
        setup_grid.addWidget(field_group("FILE TYPE FILTERS", self.filters), 0, 3)

        actions_widget = QWidget()
        actions = QVBoxLayout(actions_widget)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(5)
        actions.addWidget(self.field_label("ACTIONS"))
        action_buttons = QHBoxLayout()
        action_buttons.setContentsMargins(0, 0, 0, 0)
        action_buttons.setSpacing(6)
        self.scan_btn = QPushButton("Start recovery")
        self.scan_btn.setMinimumWidth(138)
        self.scan_btn.clicked.connect(self.start_recovery)
        action_buttons.addWidget(self.scan_btn)
        self.refresh_drives_btn = QPushButton("Refresh")
        self.refresh_drives_btn.setObjectName("secondary")
        self.refresh_drives_btn.clicked.connect(self.refresh_drives)
        action_buttons.addWidget(self.refresh_drives_btn)
        actions.addLayout(action_buttons)
        setup_grid.addWidget(actions_widget, 0, 4)
        for column, stretch in enumerate((1, 2, 1, 2, 0)):
            setup_grid.setColumnStretch(column, stretch)
        setup_box.addLayout(setup_grid)

        info_row = QHBoxLayout()
        self.winfr_status = QLabel(
            "●  Windows File Recovery detected" if find_winfr()
            else "●  Windows File Recovery not found"
        )
        self.winfr_status.setObjectName("inlineStatus")
        info_row.addWidget(self.winfr_status)
        self.scan_detail = QLabel(
            "Regular: quicker scan for recently deleted files. Administrator permissions may be required."
        )
        self.scan_detail.setObjectName("muted")
        self.scan_detail.setWordWrap(True)
        info_row.addWidget(self.scan_detail, 1)
        self.destination_hint = QLabel(
            "Save to a separate physical device. Drive-letter checks cannot identify separate partitions on one disk."
        )
        self.destination_hint.setObjectName("safetyHint")
        self.destination_hint.setWordWrap(True)
        info_row.addWidget(self.destination_hint, 1)
        setup_box.addLayout(info_row)

        self.raw_note = QLabel(
            "RAW IMAGE MODE · Choose a disk image file (.img, .dd, .raw or .bin). "
            "Direct physical-drive raw carving is not implemented."
        )
        self.raw_note.setObjectName("safetyHint")
        self.raw_note.setWordWrap(True)
        self.raw_note.setVisible(False)
        setup_box.addWidget(self.raw_note)
        outer.addWidget(setup_frame)

        results_frame, results_box = self.panel(
            "Recovered files",
            "Select a result to inspect it. Double-click a row or use Open externally to launch its associated application."
        )
        filter_row = QHBoxLayout()
        self.result_search = QLineEdit()
        self.result_search.setPlaceholderText("Search by filename…")
        self.result_search.textChanged.connect(self.apply_result_filters)
        filter_row.addWidget(self.result_search, 1)

        self.result_type = QComboBox()
        self.result_type.addItems([
            "All files", "Images", "PDFs", "Videos", "Audio",
            "Office documents", "Archives", "Text", "Other"
        ])
        self.result_type.setMinimumWidth(150)
        self.result_type.currentTextChanged.connect(self.apply_result_filters)
        filter_row.addWidget(self.result_type)

        self.refresh_results_btn = QPushButton("Refresh list")
        self.refresh_results_btn.setObjectName("secondary")
        self.refresh_results_btn.clicked.connect(self.refresh_results)
        filter_row.addWidget(self.refresh_results_btn)

        self.open_folder_btn = QPushButton("Open folder")
        self.open_folder_btn.setObjectName("secondary")
        self.open_folder_btn.clicked.connect(self.open_destination)
        filter_row.addWidget(self.open_folder_btn)
        results_box.addLayout(filter_row)

        self.result_count = QLabel("Choose a destination and refresh to load recovered files.")
        self.result_count.setObjectName("muted")
        results_box.addWidget(self.result_count)

        result_splitter = QSplitter(Qt.Orientation.Horizontal)
        result_splitter.setObjectName("resultSplitter")
        result_splitter.setChildrenCollapsible(False)
        result_splitter.setHandleWidth(6)

        self.results_table = QTableWidget(0, 4)
        self.results_table.setObjectName("resultsTable")
        self.results_table.setHorizontalHeaderLabels(["File name", "Type", "Size", "Modified"])
        self.results_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.results_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.results_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.results_table.setAlternatingRowColors(True)
        self.results_table.setShowGrid(False)
        self.results_table.verticalHeader().setVisible(False)
        self.results_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.results_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.results_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.results_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.results_table.setMinimumWidth(390)
        self.results_table.setMinimumHeight(220)
        self.results_table.itemSelectionChanged.connect(self.preview_selected_result)
        self.results_table.cellDoubleClicked.connect(self.open_selected_external)
        result_splitter.addWidget(self.results_table)

        preview_container = QWidget()
        preview_container.setObjectName("previewContainer")
        preview_container.setMinimumWidth(440)
        preview_layout = QVBoxLayout(preview_container)
        preview_layout.setContentsMargins(4, 0, 0, 0)
        self.preview = MultiFormatPreview()
        preview_layout.addWidget(self.preview, 1)
        preview_actions = QHBoxLayout()
        self.open_file_btn = QPushButton("Open externally")
        self.open_file_btn.setObjectName("secondary")
        self.open_file_btn.clicked.connect(self.open_selected_external)
        preview_actions.addStretch()
        preview_actions.addWidget(self.open_file_btn)
        preview_layout.addLayout(preview_actions)
        result_splitter.addWidget(preview_container)
        result_splitter.setStretchFactor(0, 5)
        result_splitter.setStretchFactor(1, 6)
        result_splitter.setSizes([560, 680])
        results_box.addWidget(result_splitter, 1)
        results_frame.setMinimumHeight(285)
        outer.addWidget(results_frame, 1)

        activity_frame = QFrame()
        activity_frame.setObjectName("panel")
        activity_frame.setMaximumHeight(108)
        activity_box = QVBoxLayout(activity_frame)
        activity_box.setContentsMargins(14, 10, 14, 10)
        activity_box.setSpacing(6)

        activity_header = QHBoxLayout()
        activity_title = QLabel("Scan activity")
        activity_title.setObjectName("sectionTitle")
        activity_header.addWidget(activity_title)
        activity_header.addStretch()
        self.clear_log_btn = QPushButton("Clear")
        self.clear_log_btn.setObjectName("secondary")
        self.clear_log_btn.clicked.connect(self.log.clear if hasattr(self, "log") else lambda: None)
        activity_header.addWidget(self.clear_log_btn)
        activity_box.addLayout(activity_header)

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setValue(0)
        self.progress.setVisible(False)
        activity_box.addWidget(self.progress)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setPlaceholderText("Recovery activity will appear here.")
        self.log.setMaximumHeight(42)
        activity_box.addWidget(self.log)
        outer.addWidget(activity_frame)
        self._refresh_recovery_summary()
        return page

    def make_repair_tab(self):
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(14, 14, 14, 14)
        outer.setSpacing(12)

        summary = QFrame()
        summary.setObjectName("hero")
        summary_layout = QVBoxLayout(summary)
        summary_layout.setContentsMargins(18, 14, 18, 14)
        label = QLabel("Inspect first. Repair a copy.")
        label.setObjectName("heroTitle")
        desc = QLabel(
            "Check file structure, inspect metadata and preview common formats. Repair operations "
            "write to a separate output file and never overwrite the source."
        )
        desc.setObjectName("heroDesc")
        desc.setWordWrap(True)
        summary_layout.addWidget(label)
        summary_layout.addWidget(desc)
        outer.addWidget(summary)

        picker_frame, picker_box = self.panel(
            "Select a file",
            "Choose a recovered or damaged file. You can preview it here before deciding to repair."
        )
        row = QHBoxLayout()
        self.repair_path = QLineEdit()
        self.repair_path.setPlaceholderText("Choose a file to inspect, preview or repair…")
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
        self.repair_preview_btn = QPushButton("Preview file")
        self.repair_preview_btn.setObjectName("secondary")
        self.repair_preview_btn.clicked.connect(self.preview_repair_file)
        actions.addWidget(self.repair_preview_btn)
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
            "Reports include integrity findings, the output path and SHA-256 for a repaired copy."
        )
        self.repair_status = QLabel("WAITING FOR FILE")
        self.repair_status.setObjectName("engineBadge")
        result_box.addWidget(self.repair_status, 0, Qt.AlignmentFlag.AlignLeft)
        self.repair_result = QPlainTextEdit()
        self.repair_result.setReadOnly(True)
        self.repair_result.setPlaceholderText("Select a file and run an integrity check or repair.")
        self.repair_result.setMinimumHeight(230)
        result_box.addWidget(self.repair_result, 1)
        outer.addWidget(result_frame, 1)

        supported = QLabel(
            "PREVIEW SUPPORT · Images, PDF, common audio/video, text and code, DOCX, PPTX, XLSX, "
            "ZIP/TAR archives, metadata and hex. Codec availability varies by Windows installation."
        )
        supported.setObjectName("footer")
        supported.setWordWrap(True)
        outer.addWidget(supported)
        self.repair_path.textChanged.connect(self._update_file_facts)
        return page

    def _refresh_recovery_summary(self, *_):
        if not hasattr(self, "mode"):
            return
        mode = self.mode.currentText()
        source = self.source.currentText() if self.source.count() else "No drive"
        raw = mode.startswith("Raw")
        self.metric_mode.setText("Raw image" if raw else mode)
        self.metric_engine.setText("Built-in carver" if raw else "WinFR")
        self.metric_drive.setText("Disk image" if raw else source)
        self.raw_note.setVisible(raw)

        if raw:
            self.winfr_status.setText("●  Built-in signature carver · disk-image input")
            self.scan_detail.setText(
                "Scans a disk image for known file signatures. It does not currently read physical drives directly."
            )
            self.destination_hint.setText(
                "Write recovered files to a separate device with enough free space."
            )
            self.scan_btn.setText("Choose image & carve")
        else:
            self.winfr_status.setText(
                "●  Windows File Recovery detected" if find_winfr()
                else "●  Windows File Recovery not found"
            )
            self.scan_detail.setText(
                "Regular is quicker for recent deletions; Extensive performs a deeper scan. "
                "Administrator permissions may be required."
            )
            self.destination_hint.setText(
                "Use a separate physical device. The drive-letter check cannot detect separate partitions on one disk."
            )
            self.scan_btn.setText("Start recovery")

    def refresh_drives(self):
        current = self.source.currentText()
        self.source.clear()
        self.source.addItems(self.drives())
        index = self.source.findText(current)
        if index >= 0:
            self.source.setCurrentIndex(index)
        self.log.appendPlainText("Drive list refreshed.")

    def browse_dest(self):
        path = QFileDialog.getExistingDirectory(self, "Choose recovery destination")
        if path:
            self.dest.setText(path)
            self.refresh_results()

    def browse_repair(self):
        path, _ = QFileDialog.getOpenFileName(self, "Select file to inspect")
        if path:
            self.repair_path.setText(path)

    def start_recovery(self):
        mode = self.mode.currentText()
        raw = mode.startswith("Raw")
        source = self.source.currentText()
        if raw:
            source, _ = QFileDialog.getOpenFileName(
                self, "Select disk image", "",
                "Disk images (*.img *.dd *.raw *.bin);;All files (*)"
            )
            if not source:
                return

        destination_text = self.dest.text().strip()
        if not destination_text:
            QMessageBox.warning(self, "Destination required", "Choose a recovery destination folder.")
            return
        destination = Path(destination_text).expanduser().resolve()
        try:
            if not raw and not destination.drive:
                raise OSError("Choose an absolute recovery folder on a mounted drive, such as E:\\Recovered.")
            destination.mkdir(parents=True, exist_ok=True)
            if not destination.is_dir():
                raise OSError("The selected destination is not a folder.")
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
                    "Choose a destination on a different drive from the source."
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
            image_path = Path(source).resolve()
            output_path = destination.resolve()
            if image_path == output_path or image_path in output_path.parents:
                QMessageBox.critical(self, "Unsafe destination", "Choose a separate output folder.")
                return
            if image_path.drive and output_path.drive and image_path.drive.casefold() == output_path.drive.casefold():
                QMessageBox.critical(
                    self, "Unsafe destination",
                    "Choose an output folder on a different drive from the disk-image file."
                )
                return
            patterns = self.filters.text().split()
            selected_mode = "Raw sector carve"

        self.log.clear()
        self.progress.setVisible(True)
        self.progress.setRange(0, 100 if raw else 0)
        self.progress.setValue(0)
        self.scan_btn.setEnabled(False)
        self.refresh_drives_btn.setEnabled(False)
        self.status.setText("Carving image…" if raw else "Scanning…")
        self.status_dot.setStyleSheet("color:#fbbf24;")
        self.metric_results.setText("Scanning")
        self.log.appendPlainText(f"Source: {source}")
        self.log.appendPlainText(f"Destination: {destination}")
        self.log.appendPlainText(f"Method: {selected_mode}")
        self.log.appendPlainText("Scanning. Avoid writing to the source media.")

        self.worker = RecoveryWorker(
            source, destination, selected_mode, patterns,
            raw_volume=source if raw else None
        )
        self.worker.output.connect(self.log.appendPlainText)
        self.worker.finished_code.connect(self.recovery_done)
        self.worker.progress.connect(self.progress.setValue)
        self.worker.summary.connect(self._recovery_summary)
        self.worker.start()

    def _recovery_summary(self, saved: int, failed: int):
        self.metric_results.setText(str(saved))
        self.log.appendPlainText(f"Saved: {saved}  |  Failed: {failed}")

    def recovery_done(self, code: int):
        self.scan_btn.setEnabled(True)
        self.refresh_drives_btn.setEnabled(True)
        self.progress.setVisible(False)
        self.status.setText("Completed" if code == 0 else "Needs attention")
        self.status_dot.setStyleSheet("color:#4ade80;" if code == 0 else "color:#fbbf24;")
        self.log.appendPlainText(
            "\nProcess completed." if code == 0
            else f"\nProcess exited with code {code}. Review the engine output."
        )
        self.refresh_results()

    def refresh_results(self):
        destination_text = self.dest.text().strip()
        if not destination_text:
            return
        destination = Path(destination_text)
        if not destination.is_dir():
            self.result_count.setText("Destination folder does not exist yet")
            self.results_table.setRowCount(0)
            self.metric_results.setText("0")
            return
        try:
            files = []
            for candidate in destination.rglob("*"):
                try:
                    if candidate.is_file():
                        files.append(candidate)
                except OSError:
                    continue
        except OSError as exc:
            self.log.appendPlainText(f"Could not index output folder: {exc}")
            return

        def modified_time(candidate: Path) -> float:
            try:
                return candidate.stat().st_mtime
            except OSError:
                return 0.0

        self._all_result_paths = sorted(files, key=modified_time, reverse=True)
        self.apply_result_filters()
        self.log.appendPlainText(f"Indexed {len(self._all_result_paths):,} files in {destination}.")

    def apply_result_filters(self, *_):
        if not hasattr(self, "_all_result_paths"):
            self._all_result_paths = []
        query = self.result_search.text().casefold().strip()
        selected_type = self.result_type.currentText()
        category_map = {
            "Images": "Image", "PDFs": "PDF", "Videos": "Video", "Audio": "Audio",
            "Office documents": "Office", "Archives": "Archive", "Text": "Text", "Other": "Other",
        }
        wanted = category_map.get(selected_type)
        matches = [
            path for path in self._all_result_paths
            if query in path.name.casefold()
            and (wanted is None or file_category(path) == wanted)
        ]

        self.results_table.setSortingEnabled(False)
        self.results_table.setRowCount(0)
        for path in matches:
            try:
                stat = path.stat()
            except OSError:
                continue
            row = self.results_table.rowCount()
            self.results_table.insertRow(row)
            name_item = QTableWidgetItem(path.name)
            name_item.setData(Qt.ItemDataRole.UserRole, str(path))
            name_item.setToolTip(str(path))
            self.results_table.setItem(row, 0, name_item)
            self.results_table.setItem(row, 1, QTableWidgetItem(file_category(path)))
            size_item = QTableWidgetItem(format_bytes(stat.st_size))
            size_item.setData(Qt.ItemDataRole.UserRole, stat.st_size)
            self.results_table.setItem(row, 2, size_item)
            modified = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M")
            self.results_table.setItem(row, 3, QTableWidgetItem(modified))
        self.results_table.setSortingEnabled(True)
        if matches:
            self.result_count.setText(
                f"Showing {len(matches):,} of {len(self._all_result_paths):,} recovered files"
            )
        else:
            filter_name = "files" if selected_type == "All files" else selected_type.lower()
            self.result_count.setText(
                f"No {filter_name} match the current filters · "
                f"{len(self._all_result_paths):,} files in the destination"
            )
        self.metric_results.setText(str(len(self._all_result_paths)))
        if not matches:
            self.preview.clear_preview("No matching files")

    def preview_selected_result(self):
        row = self.results_table.currentRow()
        if row < 0:
            return
        item = self.results_table.item(row, 0)
        if item:
            path = item.data(Qt.ItemDataRole.UserRole)
            if path:
                self.preview.load_file(path)

    def selected_result_path(self) -> Path | None:
        row = self.results_table.currentRow()
        if row < 0:
            return None
        item = self.results_table.item(row, 0)
        value = item.data(Qt.ItemDataRole.UserRole) if item else None
        return Path(value) if value else None

    def open_selected_external(self, *_):
        path = self.selected_result_path()
        if path and path.is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve())))

    def open_destination(self):
        path = Path(self.dest.text().strip())
        if path.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve())))
        else:
            QMessageBox.warning(self, "Folder unavailable", "Choose an existing recovery destination.")

    def _update_file_facts(self, value: str):
        path = Path(value.strip()) if value.strip() else None
        if not path or not path.is_file():
            self.file_facts.setText("No valid file selected")
            return
        try:
            stat = path.stat()
            self.file_facts.setText(
                f"{path.name} · {format_bytes(stat.st_size)} · "
                f"{stat.st_size:,} bytes · {file_category(path)}"
            )
        except OSError as exc:
            self.file_facts.setText(f"Unable to read file details: {exc}")

    def preview_repair_file(self):
        path = Path(self.repair_path.text().strip())
        if not path.is_file():
            QMessageBox.warning(self, "Select a file", "Choose an existing file first.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(f"RecoverKit Preview · {path.name}")
        dialog.resize(1050, 760)
        layout = QVBoxLayout(dialog)
        viewer = MultiFormatPreview(dialog)
        viewer.load_file(path)
        layout.addWidget(viewer)
        close = QPushButton("Close")
        close.clicked.connect(dialog.accept)
        layout.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)
        dialog.exec()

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
                f"SIZE: {size:,} bytes ({format_bytes(size)})\n"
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
                self.repair_status.setText("REPAIRED COPY CREATED")
                self.repair_result.appendPlainText(
                    f"OUTPUT: {dest}\nSIZE: {size:,} bytes ({format_bytes(size)})\n"
                    f"SHA-256: {digest}\nENGINE REPORT: {message}\n"
                    "A created output file does not guarantee that all recovered content is valid."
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
