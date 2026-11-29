from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QApplication, QComboBox, QFileDialog, QFrame, QGridLayout,
    QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox, QPushButton, QPlainTextEdit,
    QProgressBar, QTabWidget, QVBoxLayout, QWidget, QCheckBox)

from .recovery import find_winfr, run_recovery
from .repair import inspect_file, repair_file


class RecoveryWorker(QThread):
    output = Signal(str)
    finished_code = Signal(int)
    def __init__(self, source: str, destination: Path, mode: str, patterns: list[str]):
        super().__init__(); self.args = (source, destination, mode, patterns)
    def run(self):
        try:
            process = run_recovery(*self.args)
            if process.stdout:
                for line in process.stdout:
                    self.output.emit(line.rstrip())
            self.finished_code.emit(process.wait())
        except Exception as exc:
            self.output.emit(str(exc)); self.finished_code.emit(1)


class RecoverKit(QMainWindow):
    def __init__(self):
        super().__init__(); self.setWindowTitle("RecoverKit · Windows Recovery Studio"); self.resize(1000, 720)
        self.setMinimumSize(820, 600); self.worker = None
        self.setStyleSheet("""
            QMainWindow, QWidget { background:#0b1020; color:#e7ecf7; font-family:'Segoe UI'; font-size:10pt; }
            QFrame#panel { background:#131b2e; border:1px solid #26334e; border-radius:12px; }
            QLabel#muted { color:#98a7c4; } QLabel#heading { font-size:20pt; font-weight:700; }
            QLineEdit, QComboBox, QPlainTextEdit { background:#0e1628; border:1px solid #34415d; border-radius:7px; padding:9px; color:#f4f7ff; }
            QPushButton { background:#2563eb; color:white; border:0; border-radius:7px; padding:10px 15px; font-weight:600; }
            QPushButton:hover { background:#3978f6; } QPushButton:disabled { background:#34415d; color:#98a7c4; }
            QPushButton#secondary { background:#202c43; border:1px solid #3a4b69; }
            QTabWidget::pane { border:1px solid #26334e; border-radius:10px; top:-1px; }
            QTabBar::tab { background:#111a2d; color:#9eacc7; padding:12px 18px; margin-right:4px; border-top-left-radius:7px; border-top-right-radius:7px; }
            QTabBar::tab:selected { background:#1d2a44; color:white; }
            QProgressBar { background:#0e1628; border:1px solid #34415d; border-radius:5px; height:10px; text-align:center; }
            QProgressBar::chunk { background:#3b82f6; border-radius:5px; }
        """)
        root = QWidget(); self.setCentralWidget(root); layout = QVBoxLayout(root); layout.setContentsMargins(26,22,26,20); layout.setSpacing(16)
        top = QHBoxLayout(); brand = QVBoxLayout(); title = QLabel("RecoverKit"); title.setObjectName("heading"); subtitle = QLabel("LOCAL FILE RECOVERY & INTEGRITY TOOLS"); subtitle.setObjectName("muted"); brand.addWidget(title); brand.addWidget(subtitle); top.addLayout(brand); top.addStretch()
        self.status = QLabel("●  Ready"); self.status.setStyleSheet("color:#67e8a5;font-weight:600"); top.addWidget(self.status); layout.addLayout(top)
        self.tabs = QTabWidget(); layout.addWidget(self.tabs)
        self.tabs.addTab(self.make_recovery_tab(), "Recover deleted files")
        self.tabs.addTab(self.make_repair_tab(), "Check & repair files")
        footer = QLabel("Safety first: stop using the affected drive. Recover to another physical drive. RecoverKit never writes recovered data to the source."); footer.setObjectName("muted"); footer.setWordWrap(True); layout.addWidget(footer)

    def panel(self, title: str, desc: str):
        frame = QFrame(); frame.setObjectName("panel"); box = QVBoxLayout(frame); box.setContentsMargins(18,16,18,18); box.setSpacing(10)
        h=QLabel(title); h.setStyleSheet("font-size:13pt;font-weight:700"); d=QLabel(desc); d.setObjectName("muted"); d.setWordWrap(True); box.addWidget(h); box.addWidget(d); return frame, box

    def make_recovery_tab(self):
        page=QWidget(); outer=QVBoxLayout(page); outer.setContentsMargins(14,16,14,14); outer.setSpacing(14)
        frame, box=self.panel("Deleted file recovery", "Run Microsoft's Windows File Recovery engine locally. It may require administrator permission and cannot guarantee recovery.")
        grid=QGridLayout(); grid.setHorizontalSpacing(12); grid.setVerticalSpacing(10)
        grid.addWidget(QLabel("Source drive"),0,0); self.source=QComboBox(); self.source.addItems(self.drives()); grid.addWidget(self.source,0,1)
        grid.addWidget(QLabel("Recovery destination"),1,0); self.dest=QLineEdit(); self.dest.setPlaceholderText("Choose a folder on another physical drive (winfr writes to its Recovery folder)"); grid.addWidget(self.dest,1,1)
        browse=QPushButton("Browse…"); browse.setObjectName("secondary"); browse.clicked.connect(self.browse_dest); grid.addWidget(browse,1,2)
        grid.addWidget(QLabel("Scan mode"),2,0); self.mode=QComboBox(); self.mode.addItems(["Regular","Extensive"]); grid.addWidget(self.mode,2,1)
        grid.addWidget(QLabel("File filters"),3,0); self.filters=QLineEdit("*.docx *.pdf *.jpg *.png"); self.filters.setPlaceholderText(r"e.g. *.pdf or *\project\*.docx"); grid.addWidget(self.filters,3,1,1,2)
        box.addLayout(grid)
        hint=QLabel("Regular: recently deleted files on healthy NTFS volumes. Extensive: deeper scan for other file systems or when Regular fails. Use one filter per entry separated by spaces."); hint.setObjectName("muted"); hint.setWordWrap(True); box.addWidget(hint)
        row=QHBoxLayout(); self.scan_btn=QPushButton("Start recovery scan"); self.scan_btn.clicked.connect(self.start_recovery); row.addWidget(self.scan_btn); self.check_engine=QLabel("Windows File Recovery: " + ("Detected" if find_winfr() else "Not installed")); self.check_engine.setObjectName("muted"); row.addWidget(self.check_engine); row.addStretch(); box.addLayout(row)
        outer.addWidget(frame)
        logframe, logbox=self.panel("Activity log", "Live output from the recovery engine")
        self.log=QPlainTextEdit(); self.log.setReadOnly(True); self.log.setPlaceholderText("Recovery output will appear here…"); logbox.addWidget(self.log); outer.addWidget(logframe,1)
        return page

    def make_repair_tab(self):
        page=QWidget(); outer=QVBoxLayout(page); outer.setContentsMargins(14,16,14,14); outer.setSpacing(14)
        frame, box=self.panel("File integrity & salvage", "Check supported formats and attempt a best-effort repair into a separate output file. The original is never modified.")
        row=QHBoxLayout(); self.repair_path=QLineEdit(); self.repair_path.setPlaceholderText("Select a damaged image, ZIP, Office document, or PDF"); row.addWidget(self.repair_path,1); b=QPushButton("Browse…"); b.setObjectName("secondary"); b.clicked.connect(self.browse_repair); row.addWidget(b); box.addLayout(row)
        actions=QHBoxLayout(); check=QPushButton("Check integrity"); check.clicked.connect(self.check_file); repair=QPushButton("Attempt repair"); repair.clicked.connect(self.repair_selected); actions.addWidget(check); actions.addWidget(repair); actions.addStretch(); box.addLayout(actions)
        self.repair_result=QPlainTextEdit(); self.repair_result.setReadOnly(True); self.repair_result.setPlaceholderText("Integrity and repair results will appear here…"); box.addWidget(self.repair_result)
        outer.addWidget(frame,1)
        note=QLabel("Supported checks: common images, ZIP/Office Open XML archives, and basic PDF header/EOF checks. Repair: image re-encoding and salvage of readable ZIP members. PDF repair and arbitrary binary reconstruction are not supported."); note.setObjectName("muted"); note.setWordWrap(True); outer.addWidget(note)
        return page

    @staticmethod
    def drives():
        import string
        return [f"{d}:" for d in string.ascii_uppercase if os.path.exists(f"{d}:\\")]

    def browse_dest(self):
        path=QFileDialog.getExistingDirectory(self,"Choose recovery destination")
        if path: self.dest.setText(path)
    def browse_repair(self):
        path,_=QFileDialog.getOpenFileName(self,"Select file to inspect")
        if path: self.repair_path.setText(path)
    def start_recovery(self):
        source=self.source.currentText(); dest=Path(self.dest.text().strip())
        if not dest:
            QMessageBox.warning(self,"Destination required","Choose a recovery folder on a different drive."); return
        if dest.drive.casefold()==source.casefold():
            QMessageBox.critical(self,"Unsafe destination","The destination must be on a different drive from the source."); return
        patterns=self.filters.text().split()
        if not patterns: patterns=["*.*"]
        self.log.clear(); self.log.appendPlainText("Starting Windows File Recovery…\nDo not use the source drive during recovery.")
        self.scan_btn.setEnabled(False); self.status.setText("●  Scanning…"); self.status.setStyleSheet("color:#fbbf24;font-weight:600")
        self.worker=RecoveryWorker(source,dest,self.mode.currentText(),patterns); self.worker.output.connect(self.log.appendPlainText); self.worker.finished_code.connect(self.recovery_done); self.worker.start()
    def recovery_done(self, code):
        self.scan_btn.setEnabled(True); self.status.setText("●  Finished" if code==0 else "●  Needs attention"); self.status.setStyleSheet("color:#67e8a5;font-weight:600" if code==0 else "color:#fbbf24;font-weight:600"); self.log.appendPlainText(f"\nRecovery process exited with code {code}.")
    def check_file(self):
        path=Path(self.repair_path.text().strip())
        if not path.is_file(): QMessageBox.warning(self,"Select a file","Choose an existing file first."); return
        ok,msg=inspect_file(path); self.repair_result.appendPlainText(f"{path.name}\n{'PASS' if ok else 'CHECK FAILED / UNSUPPORTED'}: {msg}\n")
    def repair_selected(self):
        source=Path(self.repair_path.text().strip())
        if not source.is_file(): QMessageBox.warning(self,"Select a file","Choose an existing file first."); return
        destination,_=QFileDialog.getSaveFileName(self,"Save repaired copy",str(source.with_name(source.stem+"_repaired"+source.suffix)))
        if not destination: return
        dest=Path(destination)
        if dest.resolve()==source.resolve(): QMessageBox.critical(self,"Unsafe output","Choose a different output filename."); return
        ok,msg=repair_file(source,dest)
        self.repair_result.appendPlainText(f"{source.name} → {dest}\n{'SUCCESS' if ok else 'NOT REPAIRED'}: {msg}\n")


def main():
    app=QApplication(sys.argv); app.setFont(QFont("Segoe UI",10)); window=RecoverKit(); window.show(); sys.exit(app.exec())

if __name__ == "__main__": main()
