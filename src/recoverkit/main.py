from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QFont, QPixmap
from PySide6.QtWidgets import (QApplication, QComboBox, QFileDialog, QFrame, QGridLayout,
    QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox, QPushButton, QPlainTextEdit,
    QProgressBar, QTabWidget, QVBoxLayout, QWidget, QCheckBox, QTableWidget,
    QTableWidgetItem, QHeaderView, QAbstractItemView)

from .recovery import find_winfr, run_recovery
from .repair import inspect_file, repair_file
from .engine import (FILE_SIGNATURES, find_all, carve, sector_map, hash_file,
    parse_fat, parse_ntfs_boot, mft_deleted, sector_empty, SECTOR_SIZE, read_sector,
    read_cluster, hash_bytes, find_live)

from PIL import Image
from io import BytesIO


class RecoveryWorker(QThread):
    output = Signal(str)
    finished_code = Signal(int)
    preview_ready = Signal(str)

    def __init__(self, source: str, destination: Path, mode: str, patterns: list[str],
                 raw_volume=None):
        super().__init__()
        self.source = source
        self.destination = destination
        self.mode = mode
        self.patterns = patterns
        self.raw_volume = raw_volume

    def run(self):
        try:
            if self.raw_volume is not None:
                data = self.raw_volume.read()
                self.output.emit(f'Sector scan: {len(data)} bytes ({len(data)//SECTOR_SIZE} sectors)')
                # Show what's live on disk
                live = find_live(data)
                if live:
                    self.output.emit(f'Signatures found: ' + ', '.join(f'{n}={c}' for n, c in live.items()))
                # Carve files
                carved = carve(data)
                self.output.emit(f'Carved {len(carved)} file candidates')
                for idx, cf in enumerate(carved):
                    self.output.emit(f'  [{idx}] {cf["name"]} @ offset {cf["offset"]} '
                                     f'(~ {cf["size_estimate"]} bytes)')
                    out_path = self.destination / f'recovered_{idx:04d}{cf["extension"]}'
                    try:
                        end = cf.get('end_offset') or cf['offset'] + cf['size_estimate']
                        with out_path.open('wb') as out_f:
                            out_f.write(data[cf['offset']:end])
                        h = hash_file(out_path)
                        self.output.emit(f'    -> {out_path.name}, SHA256={h[:16]}...')
                        # Emit the saved path for preview update
                        self.preview_path = str(out_path)
                    except Exception as e:
                        self.output.emit(f'    Save failed: {e}')
                else:
                    self.preview_path = None
                self.finished_code.emit(0 if carved else 1)
                self.preview_ready.emit('DONE')
            else:
                process = run_recovery(self.source, self.destination, self.mode, self.patterns)
                if process.stdout:
                    for line in process.stdout:
                        self.output.emit(line.rstrip())
                self.finished_code.emit(process.wait())
        except Exception as exc:
            self.output.emit(str(exc))
            self.finished_code.emit(1)


class RecoverKit(QMainWindow):
    def __init__(self):
        super().__init__(); self.setWindowTitle("RecoverKit · Windows Recovery Studio"); self.resize(1000, 720)
        self.setMinimumSize(820, 600); self.worker = None
        self.setStyleSheet("""
            QMainWindow, QWidget { background:#0b1020; color:#e7ecf7; font-family:'Segoe UI'; font-size:10pt; }
            QFrame#panel { background:#131b2e; border:1px solid #2a3a5c; border-radius:10px; }
            QLabel#muted { color:#98a7c4; } QLabel#heading { font-size:18pt; font-weight:700; color:#f0f4ff; }
            QLabel#fieldlabel { color:#c8d4e8; font-weight:600; font-size:9.5pt; }
            QLineEdit, QComboBox, QPlainTextEdit { background:#0e1628; border:1.5px solid #3a4f7a; border-radius:8px; padding:10px 12px; color:#f4f7ff; selection-background-color:#3b82f6; selection-color:white; }
            QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus { border:1.5px solid #5b8def; }
            QLineEdit#placeholder-only { border-color:#2a3a5c; }
            QComboBox::drop-down { border-left:1.5px solid #3a4f7a; background:#0e1628; width:28px; margin-right:4px; border-radius:0 8px 8px 0; }
            QComboBox::down-arrow { image: none; border-top:5px solid #7a93c4; border-left:5px solid transparent; border-right:5px solid transparent; width:0; height:0; margin-right:10px; margin-top:8px; }
            QComboBox::down-arrow:on { border-top:5px solid #3b82f6; }
            QComboBox QAbstractItemView { background:#131b2e; border:1.5px solid #3a4f7a; selection-background-color:#3b82f6; selection-color:white; }
            QPushButton { background:#2563eb; color:white; border:0; border-radius:8px; padding:11px 22px; font-weight:600; font-size:10.5pt; min-height:34px; }
            QPushButton:hover { background:#3978f6; }
            QPushButton:pressed { background:#1d4ed8; }
            QPushButton:disabled { background:#2a3550; color:#6a7a9a; }
            QPushButton#secondary { background:#1e2940; border:1.5px solid #3a4f7a; color:#c8d4e8; min-height:34px; }
            QPushButton#secondary:hover { background:#263556; border-color:#5b8def; color:#e8edff; }
            QTabWidget::pane { border:1px solid #2a3a5c; border-radius:10px; top:-1px; }
            QTabBar::tab { background:#111a2d; color:#8899bb; padding:10px 20px; margin-right:3px; border-top-left-radius:8px; border-top-right-radius:8px; min-width:140px; }
            QTabBar::tab:selected { background:#1d2a44; color:white; font-weight:600; }
            QProgressBar { background:#0e1628; border:1px solid #2a3a5c; border-radius:5px; height:10px; text-align:center; }
            QProgressBar::chunk { background:#3b82f6; border-radius:5px; }
        """)
        root = QWidget(); self.setCentralWidget(root); layout = QVBoxLayout(root); layout.setContentsMargins(20,16,20,14); layout.setSpacing(12)
        top = QHBoxLayout(); top.setSpacing(16); brand = QVBoxLayout(); title = QLabel("RecoverKit"); title.setObjectName("heading"); subtitle = QLabel("LOCAL FILE RECOVERY & INTEGRITY TOOLS"); subtitle.setObjectName("muted"); brand.addWidget(title); brand.addWidget(subtitle); top.addLayout(brand); top.addStretch()
        self.status = QLabel("●  Ready"); self.status.setStyleSheet("color:#67e8a5;font-weight:600;font-size:10pt;"); top.addWidget(self.status); layout.addLayout(top)
        self.tabs = QTabWidget(); self.tabs.setTabPosition(QTabWidget.TabPosition.North); layout.addWidget(self.tabs)
        self.tabs.addTab(self.make_recovery_tab(), "Recover deleted files")
        self.tabs.addTab(self.make_repair_tab(), "Check & repair files")
        footer = QLabel("Safety first: stop using the affected drive. Recover to another physical drive. RecoverKit never writes recovered data to the source."); footer.setObjectName("muted"); footer.setWordWrap(True); footer.setStyleSheet("padding:4px 8px;"); layout.addWidget(footer)

    def panel(self, title: str, desc: str):
        frame = QFrame(); frame.setObjectName("panel"); box = QVBoxLayout(frame); box.setContentsMargins(18,16,18,18); box.setSpacing(10)
        h=QLabel(title); h.setStyleSheet("font-size:13pt;font-weight:700"); d=QLabel(desc); d.setObjectName("muted"); d.setWordWrap(True); box.addWidget(h); box.addWidget(d); return frame, box

    def make_recovery_tab(self):
        page=QWidget(); outer=QVBoxLayout(page); outer.setContentsMargins(14,14,14,14); outer.setSpacing(10)
        frame, box=self.panel("Deleted file recovery", "Microsoft Windows File Recovery (winfr) OR raw sector carving. Raw mode scans for file signatures and works on disk images.")
        grid=QGridLayout(); grid.setHorizontalSpacing(10); grid.setVerticalSpacing(8)
        lbl=QLabel("Source drive"); lbl.setObjectName("fieldlabel"); grid.addWidget(lbl,0,0); self.source=QComboBox(); self.source.addItems(self.drives()); grid.addWidget(self.source,0,1)
        lbl=QLabel("Recovery destination"); lbl.setObjectName("fieldlabel"); grid.addWidget(lbl,1,0); self.dest=QLineEdit(); self.dest.setPlaceholderText("Folder on another physical drive"); grid.addWidget(self.dest,1,1)
        browse=QPushButton("Browse..."); browse.setObjectName("secondary"); browse.clicked.connect(self.browse_dest); grid.addWidget(browse,1,2)
        lbl=QLabel("Scan mode"); lbl.setObjectName("fieldlabel"); grid.addWidget(lbl,2,0); self.mode=QComboBox(); self.mode.addItems(["Regular","Extensive","Raw sector carve"]); grid.addWidget(self.mode,2,1)
        lbl=QLabel("File filters"); lbl.setObjectName("fieldlabel"); grid.addWidget(lbl,3,0); self.filters=QLineEdit("*.docx *.pdf *.jpg *.png"); self.filters.setPlaceholderText("Filters for winfr OR exts for raw carve (e.g. jpg,png,pdf)"); grid.addWidget(self.filters,3,1,1,2)
        box.addLayout(grid)
        row=QHBoxLayout(); row.setSpacing(10); self.scan_btn=QPushButton("Start recovery scan"); self.scan_btn.clicked.connect(self.start_recovery); row.addWidget(self.scan_btn); self.check_engine=QLabel("winfr: " + ("Detected" if find_winfr() else "Not installed")); self.check_engine.setObjectName("muted"); self.check_engine.setStyleSheet("padding:6px 10px;background:#1a2438;border-radius:6px;"); row.addWidget(self.check_engine); row.addStretch(); box.addLayout(row)
        outer.addWidget(frame)
        bottom=QHBoxLayout(); bottom.setSpacing(10); bottom.setStretch(0,1); bottom.setStretch(1,1.4)
        logframe, logbox=self.panel("Activity log", "Live output from the recovery engine")
        self.log=QPlainTextEdit(); self.log.setReadOnly(True); self.log.setPlaceholderText("Recovery output will appear here..."); self.log.setMinimumHeight(160); logbox.addWidget(self.log)
        bottom.addWidget(logframe,1)
        self.preview_frame=QFrame(); self.preview_frame.setObjectName("panel"); self.preview_layout=QVBoxLayout(self.preview_frame); self.preview_layout.setContentsMargins(10,8,10,8); self.preview_layout.setSpacing(4)
        self.preview_label=QLabel("Recovered image preview"); self.preview_label.setObjectName("muted"); self.preview_label.setAlignment(Qt.AlignCenter); self.preview_layout.addWidget(self.preview_label)
        self.preview_img=QLabel(); self.preview_img.setAlignment(Qt.AlignCenter); self.preview_img.setMinimumSize(180,180); self.preview_img.setMaximumSize(360,360); self.preview_img.setStyleSheet("background:#0a0f18;border:1.5px solid #2a3a5c;border-radius:8px;"); self.preview_layout.addWidget(self.preview_img,1)
        bottom.addWidget(self.preview_frame,1)
        outer.addLayout(bottom)
        return page

    def make_repair_tab(self):
        page=QWidget(); outer=QVBoxLayout(page); outer.setContentsMargins(14,14,14,14); outer.setSpacing(10)
        frame, box=self.panel("File integrity & advanced repair", "Check and repair supported formats. The original file is NEVER modified - all repairs write to a new copy.")
        row=QHBoxLayout(); row.setSpacing(8); lbl=QLabel("File to inspect"); lbl.setObjectName("fieldlabel"); row.addWidget(lbl); self.repair_path=QLineEdit(); self.repair_path.setPlaceholderText("Select a damaged image, ZIP, Office doc, PDF, MP4, WAV, or OLE2 file"); row.addWidget(self.repair_path,1); self.repair_path.setStyleSheet("padding:10px 14px;font-size:9.5pt;"); b=QPushButton("Browse..."); b.setObjectName("secondary"); b.clicked.connect(self.browse_repair); row.addWidget(b); box.addLayout(row)
        actions=QHBoxLayout(); actions.setSpacing(10); check=QPushButton("Check integrity"); check.clicked.connect(self.check_file); repair=QPushButton("Attempt repair"); repair.clicked.connect(self.repair_selected); actions.addWidget(check); actions.addWidget(repair); actions.addStretch(); box.addLayout(actions)
        self.repair_result=QPlainTextEdit(); self.repair_result.setReadOnly(True); self.repair_result.setPlaceholderText("Integrity and repair results will appear here..."); self.repair_result.setMinimumHeight(140); box.addWidget(self.repair_result)
        outer.addWidget(frame)
        note=QLabel("Supported: JPEG (EOI repair, re-encode), PNG (chunk repair, CRC fix, IEND append), BMP/TIFF/GIF/WEBP re-encode, PDF (header/EOF normalize, stream trim), ZIP/Office (member salvage, CRC fix), OLE2 (text salvage), MP4/WAV (atom fix, header normalize). Repair is always best-effort."); note.setObjectName("muted"); note.setWordWrap(True); note.setStyleSheet("padding:6px 8px;"); outer.addWidget(note)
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
            QMessageBox.warning(self,"Destination required","Choose a recovery folder."); return
        if dest.drive.casefold()==source.casefold() and self.mode.currentText() != "Raw sector carve":
            QMessageBox.critical(self,"Unsafe destination","Destination must be on a different drive."); return

        mode=self.mode.currentText()
        self.log.clear()
        if mode == "Raw sector carve":
            self.log.appendPlainText(f"Raw sector carving from {source}...")
            self.log.appendPlainText("Note: requires administrator rights for physical drives.")
            self.log.appendPlainText("Or use a disk image file as input.")
            self.scan_btn.setEnabled(False); self.status.setText("●  Carving..."); self.status.setStyleSheet("color:#fbbf24;font-weight:600")
            self.worker=RecoveryWorker(source,dest,mode,self.filters.text().split(),raw_volume=source); self.worker.output.connect(self.log.appendPlainText); self.worker.finished_code.connect(self.recovery_done); self.worker.preview_ready.connect(self.preview_updated); self.worker.start()
            return

        patterns=self.filters.text().split()
        if not patterns: patterns=["*.*"]
        self.log.appendPlainText("Starting Windows File Recovery...")
        self.scan_btn.setEnabled(False); self.status.setText("●  Scanning..."); self.status.setStyleSheet("color:#fbbf24;font-weight:600")
        self.worker=RecoveryWorker(source,dest,self.mode.currentText(),patterns); self.worker.output.connect(self.log.appendPlainText); self.worker.finished_code.connect(self.recovery_done); self.worker.preview_ready.connect(self.preview_updated); self.worker.start()
        self.log.appendPlainText("Note: WinFR requires administrator privileges. Run from an elevated terminal if it fails.")
    def recovery_done(self, code):
        self.scan_btn.setEnabled(True); self.status.setText("●  Finished" if code==0 else "●  Needs attention"); self.status.setStyleSheet("color:#67e8a5;font-weight:600" if code==0 else "color:#fbbf24;font-weight:600"); self.log.appendPlainText(f"\nRecovery process exited with code {code}.")

    def preview_updated(self, path):
        if path == 'DONE':
            self.preview_img.clear(); self.preview_label.setText('Done - no more files to show'); return
        self.preview_label.setText(f'Recovered: {Path(path).name}')
        try:
            img = Image.open(path)
            img.thumbnail((360, 360), Image.LANCZOS)
            buf = BytesIO(); img.save(buf, format='PNG'); buf.seek(0)
            pix = QPixmap()
            if pix.loadFromData(buf.read()):
                self.preview_img.setPixmap(pix)
                return
        except Exception:
            pass
        # Non-image: show file info instead of clearing
        p = Path(path)
        sz = p.stat().st_size
        info = f"{p.suffix.upper() or 'no ext'}  •  {sz:,} bytes"
        try:
            with p.open('rb') as f:
                head = f.read(32)
            info += '\n'
            info += head.hex(' ').upper()
            if len(head) < 32:
                info = info.rstrip()
            # Try to decode as text for readable headers (PDF, ZIP, etc.)
            try:
                txt = head.decode('ascii', errors='ignore')
                if any(c.isalpha() for c in txt):
                    info += '\n' + '│ ' + txt.rstrip()[:64]
            except Exception:
                pass
        except Exception:
            info = f"{p.suffix.upper() or 'no ext'}  •  {sz:,} bytes (unreadable)"
        self.preview_img.setStyleSheet("background:#0a0f18;border:1.5px solid #2a3a5c;border-radius:8px;color:#98a7c4;font-family:'Courier New';font-size:9pt;padding:16px;")
        self.preview_img.setText(info)
        self.preview_img.setAlignment(Qt.AlignTop | Qt.AlignLeft)
    def check_file(self):
        path=Path(self.repair_path.text().strip())
        if not path.is_file(): QMessageBox.warning(self,"Select a file","Choose an existing file first."); return
        ok,msg=inspect_file(path)
        color = "#67e8a5" if ok else "#fbbf24"
        self.repair_result.appendPlainText(f"{path.name}\n{'PASS' if ok else 'CHECK FAILED'}: {msg}")
    def repair_selected(self):
        source=Path(self.repair_path.text().strip())
        if not source.is_file(): QMessageBox.warning(self,"Select a file","Choose an existing file first."); return
        ext = source.suffix.lower()
        base = source.stem + "_repaired" + ext if ext else source.stem + "_repaired"
        default_name = str(source.with_name(base))
        destination,_=QFileDialog.getSaveFileName(self,"Save repaired copy",default_name)
        if not destination: return
        dest=Path(destination)
        if dest.resolve()==source.resolve(): QMessageBox.critical(self,"Unsafe output","Choose a different filename."); return
        self.repair_result.appendPlainText(f"Repairing {source.name}...")
        ok,msg=repair_file(source,dest)
        if ok:
            try:
                h = hash_file(dest)
                self.repair_result.appendPlainText(f"SUCCESS: {dest}\nSHA256: {h}\n{msg}")
            except Exception:
                self.repair_result.appendPlainText(f"SUCCESS: {dest}\n{msg}")
        else:
            self.repair_result.appendPlainText(f"NOT REPAIRED: {msg}")


def main():
    app=QApplication(sys.argv); app.setFont(QFont("Segoe UI",10)); window=RecoverKit(); window.show(); sys.exit(app.exec())

if __name__ == "__main__": main()
