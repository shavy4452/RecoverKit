from __future__ import annotations

import hashlib
import mimetypes
import re
import tarfile
import zipfile
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree as ET

from PySide6.QtCore import Qt, QUrl, QThread, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QSlider,
    QStackedWidget, QTabWidget, QVBoxLayout, QWidget,
)

try:
    from PySide6.QtPdf import QPdfDocument, QPdfSearchModel
    from PySide6.QtPdfWidgets import QPdfView
    PDF_AVAILABLE = True
except ImportError:
    QPdfDocument = None
    QPdfSearchModel = None
    QPdfView = None
    PDF_AVAILABLE = False

try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
    from PySide6.QtMultimediaWidgets import QVideoWidget
    MEDIA_AVAILABLE = True
except ImportError:
    QAudioOutput = None
    QMediaPlayer = None
    QVideoWidget = None
    MEDIA_AVAILABLE = False

try:
    from PIL import Image
except ImportError:
    Image = None


TEXT_EXTENSIONS = {
    ".txt", ".log", ".md", ".csv", ".tsv", ".json", ".xml", ".html", ".htm",
    ".ini", ".cfg", ".yaml", ".yml", ".py", ".ps1", ".bat", ".cmd", ".sql",
    ".rtf", ".srt", ".vtt", ".java", ".js", ".ts", ".css", ".c", ".cpp", ".h",
}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff", ".webp", ".ico"}
VIDEO_EXTENSIONS = {".mp4", ".m4v", ".mov", ".mkv", ".avi", ".wmv", ".webm", ".mpg", ".mpeg", ".3gp"}
AUDIO_EXTENSIONS = {".mp3", ".wav", ".flac", ".aac", ".m4a", ".ogg", ".wma", ".opus"}
ARCHIVE_EXTENSIONS = {".zip", ".tar", ".tgz", ".gz", ".bz2", ".xz"}
DOCUMENT_EXTENSIONS = {".docx", ".pptx", ".xlsx"}


def file_category(path: str | Path) -> str:
    suffix = Path(path).suffix.lower()
    if suffix in IMAGE_EXTENSIONS:
        return "Image"
    if suffix == ".pdf":
        return "PDF"
    if suffix in VIDEO_EXTENSIONS:
        return "Video"
    if suffix in AUDIO_EXTENSIONS:
        return "Audio"
    if suffix in DOCUMENT_EXTENSIONS:
        return "Office"
    if suffix in ARCHIVE_EXTENSIONS:
        return "Archive"
    if suffix in TEXT_EXTENSIONS:
        return "Text"
    return "Other"


def format_bytes(value: int) -> str:
    amount = float(max(value, 0))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if amount < 1024 or unit == "TB":
            return f"{amount:,.1f} {unit}" if unit != "B" else f"{int(amount):,} B"
        amount /= 1024
    return f"{amount:,.1f} TB"


class HashWorker(QThread):
    completed = Signal(str, str, str)

    def __init__(self, path: Path, parent=None):
        super().__init__(parent)
        self.path = path

    def run(self):
        try:
            digest = hashlib.sha256()
            with self.path.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
            self.completed.emit(str(self.path), digest.hexdigest(), "")
        except Exception as exc:
            self.completed.emit(str(self.path), "", str(exc))


class MultiFormatPreview(QWidget):
    """Safe, local previewer for common recovered-file formats."""

    MAX_TEXT_BYTES = 2 * 1024 * 1024
    MAX_ARCHIVE_ENTRIES = 500

    def __init__(self, parent=None):
        super().__init__(parent)
        self.current_path: Path | None = None
        self._pdf_document = None
        self._pdf_search_model = None
        self._hash_workers = []
        self._player = None
        self._audio_output = None
        self._video_widget = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        header = QHBoxLayout()
        self.file_title = QLabel("Select a file to preview")
        self.file_title.setObjectName("sectionTitle")
        self.file_title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        header.addWidget(self.file_title, 1)
        self.file_status = QLabel("No file loaded")
        self.file_status.setObjectName("muted")
        header.addWidget(self.file_status)
        self.hash_button = QPushButton("Calculate SHA-256")
        self.hash_button.setObjectName("secondary")
        self.hash_button.setEnabled(False)
        self.hash_button.setVisible(False)
        self.hash_button.clicked.connect(self._calculate_hash_async)
        header.addWidget(self.hash_button)
        root.addLayout(header)

        self.tabs = QTabWidget()
        self.tabs.setObjectName("previewTabs")
        self.preview_stack = QStackedWidget()
        self.empty_page = QLabel(
            "Choose a recovered file to preview its contents.\n\n"
            "Images · PDF · Video · Audio · Text · Office · Archives"
        )
        self.empty_page.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_page.setObjectName("muted")
        self.preview_stack.addWidget(self.empty_page)

        self.image_page = QLabel("Image preview")
        self.image_page.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_page.setMinimumSize(280, 220)
        self.image_page.setScaledContents(False)
        self.preview_stack.addWidget(self.image_page)

        self.text_page = QPlainTextEdit()
        self.text_page.setReadOnly(True)
        self.preview_stack.addWidget(self.text_page)

        self.pdf_page = QWidget()
        pdf_layout = QVBoxLayout(self.pdf_page)
        pdf_layout.setContentsMargins(0, 0, 0, 0)
        pdf_toolbar = QHBoxLayout()
        self.pdf_fit = QPushButton("Fit width")
        self.pdf_fit.setObjectName("secondary")
        self.pdf_fit.clicked.connect(self._fit_pdf)
        pdf_toolbar.addWidget(self.pdf_fit)
        self.pdf_pages = QLabel("")
        self.pdf_pages.setObjectName("muted")
        pdf_toolbar.addWidget(self.pdf_pages)
        self.pdf_search = QLineEdit()
        self.pdf_search.setPlaceholderText("Find text in PDF…")
        self.pdf_search.setMaximumWidth(220)
        self.pdf_search.textChanged.connect(self._search_pdf)
        pdf_toolbar.addWidget(self.pdf_search)
        self.pdf_search_count = QLabel("")
        self.pdf_search_count.setObjectName("muted")
        pdf_toolbar.addWidget(self.pdf_search_count)
        pdf_toolbar.addStretch()
        pdf_layout.addLayout(pdf_toolbar)
        if PDF_AVAILABLE:
            self.pdf_view = QPdfView()
            self.pdf_view.setPageMode(QPdfView.PageMode.MultiPage)
            pdf_layout.addWidget(self.pdf_view, 1)
        else:
            self.pdf_view = None
            pdf_layout.addWidget(QLabel("PDF preview requires the PySide6 QtPdf module."))
        self.preview_stack.addWidget(self.pdf_page)

        self.media_page = QWidget()
        media_layout = QVBoxLayout(self.media_page)
        media_layout.setContentsMargins(0, 0, 0, 0)
        self.media_visual = QLabel("Media preview")
        self.media_visual.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.media_visual.setMinimumHeight(190)
        self.media_visual.setObjectName("muted")
        media_layout.addWidget(self.media_visual, 1)
        self.media_controls = QHBoxLayout()
        self.media_play = QPushButton("Play")
        self.media_play.clicked.connect(self._toggle_media)
        self.media_controls.addWidget(self.media_play)
        self.media_position = QLabel("00:00 / 00:00")
        self.media_position.setObjectName("muted")
        self.media_controls.addWidget(self.media_position)
        self.media_slider = QSlider(Qt.Orientation.Horizontal)
        self.media_slider.setRange(0, 0)
        self.media_slider.sliderMoved.connect(self._seek_media)
        self.media_controls.addWidget(self.media_slider, 1)
        media_layout.addLayout(self.media_controls)
        self.preview_stack.addWidget(self.media_page)

        self.tabs.addTab(self.preview_stack, "Preview")

        self.details_page = QPlainTextEdit()
        self.details_page.setReadOnly(True)
        self.tabs.addTab(self.details_page, "Details")

        self.hex_page = QPlainTextEdit()
        self.hex_page.setReadOnly(True)
        self.tabs.addTab(self.hex_page, "Hex")
        root.addWidget(self.tabs, 1)

    def load_file(self, file_path: str | Path):
        path = Path(file_path)
        if not path.is_file():
            self.clear_preview(f"File not found: {path}")
            return
        self.current_path = path
        self._stop_media()
        self.hash_button.setVisible(True)
        self.hash_button.setEnabled(not self._hash_workers)
        self.file_title.setText(path.name)
        self.file_status.setText(f"{file_category(path)} · {format_bytes(path.stat().st_size)}")
        self._load_metadata(path)
        self._load_hex(path)

        suffix = path.suffix.lower()
        try:
            if suffix in IMAGE_EXTENSIONS:
                self._load_image(path)
            elif suffix == ".pdf":
                self._load_pdf(path)
            elif suffix in VIDEO_EXTENSIONS or suffix in AUDIO_EXTENSIONS:
                self._load_media(path, suffix in VIDEO_EXTENSIONS)
            elif suffix in TEXT_EXTENSIONS:
                self._load_text(path)
            elif suffix in DOCUMENT_EXTENSIONS:
                self._load_office(path)
            elif suffix in ARCHIVE_EXTENSIONS:
                self._load_archive(path)
            else:
                self._show_text(
                    f"No dedicated renderer is available for {suffix or 'this file type'}.\n"
                    "The Details and Hex tabs remain available for inspection."
                )
        except Exception as exc:
            self._show_text(
                f"Preview could not be rendered.\n\n{type(exc).__name__}: {exc}\n\n"
                "The source file has not been modified. Try the Details or Hex tab."
            )

    def clear_preview(self, message: str = "Select a file to preview"):
        self._stop_media()
        self.current_path = None
        self.hash_button.setEnabled(False)
        self.hash_button.setVisible(False)
        self.file_title.setText(message)
        self.file_status.setText("No file loaded")
        self.preview_stack.setCurrentWidget(self.empty_page)
        self.details_page.clear()
        self.hex_page.clear()

    def _load_metadata(self, path: Path):
        stat = path.stat()
        mime, _ = mimetypes.guess_type(str(path))
        try:
            modified = datetime.fromtimestamp(stat.st_mtime).astimezone().isoformat(timespec="seconds")
        except (OSError, OverflowError, ValueError):
            modified = "Unavailable"
        self.details_page.setPlainText(
            f"Name: {path.name}\n"
            f"Extension: {path.suffix.lower() or '(none)'}\n"
            f"Category: {file_category(path)}\n"
            f"MIME type: {mime or 'Unknown'}\n"
            f"Size: {stat.st_size:,} bytes ({format_bytes(stat.st_size)})\n"
            f"Modified: {modified}\n"
            f"Location: {path}\n"
            f"Read-only preview: Yes\n"
            f"\nPreview status describes the ability to parse/display the file; it is not a "
            f"guarantee that the recovered file is complete or authentic."
        )

    def _load_hex(self, path: Path):
        with path.open("rb") as stream:
            data = stream.read(4096)
        lines = []
        for offset in range(0, len(data), 16):
            chunk = data[offset:offset + 16]
            hex_part = " ".join(f"{byte:02X}" for byte in chunk)
            ascii_part = "".join(chr(byte) if 32 <= byte < 127 else "." for byte in chunk)
            lines.append(f"{offset:08X}  {hex_part:<47}  {ascii_part}")
        if path.stat().st_size > len(data):
            lines.append(f"\nShowing first {len(data):,} bytes only.")
        self.hex_page.setPlainText("\n".join(lines))

    def _show_text(self, text: str):
        self.text_page.setPlainText(text)
        self.preview_stack.setCurrentWidget(self.text_page)

    def _load_image(self, path: Path):
        if Image is None:
            self._show_text("Image preview requires Pillow.")
            return
        with Image.open(path) as image:
            image.thumbnail((1100, 760))
            image = image.convert("RGBA")
            raw = image.tobytes("raw", "RGBA")
            from PySide6.QtGui import QImage
            qimage = QImage(raw, image.width, image.height, QImage.Format.Format_RGBA8888).copy()
            self.image_page.setPixmap(QPixmap.fromImage(qimage))
        self.preview_stack.setCurrentWidget(self.image_page)
        self.file_status.setText(f"Image · {image.width} × {image.height} · {format_bytes(path.stat().st_size)}")

    def _load_pdf(self, path: Path):
        if not PDF_AVAILABLE:
            self._show_text("PDF viewer unavailable. Install a PySide6 build with QtPdf / QtPdfWidgets.")
            return
        if self._pdf_document is not None:
            self._pdf_document.close()
        self._pdf_document = QPdfDocument(self)
        self._pdf_document.statusChanged.connect(self._update_pdf_status)
        self._pdf_document.load(str(path))
        self.pdf_view.setDocument(self._pdf_document)
        self._pdf_search_model = QPdfSearchModel(self)
        self._pdf_search_model.setDocument(self._pdf_document)
        self._pdf_search_model.countChanged.connect(self._update_pdf_search_count)
        self.pdf_view.setSearchModel(self._pdf_search_model)
        self.pdf_search.clear()
        self.pdf_search_count.clear()
        self.pdf_pages.setText("Loading PDF…")
        self._fit_pdf()
        self.preview_stack.setCurrentWidget(self.pdf_page)
        self.file_status.setText(f"PDF · {self._pdf_document.pageCount()} pages")

    def _fit_pdf(self):
        if self.pdf_view is not None:
            self.pdf_view.setZoomMode(QPdfView.ZoomMode.FitToWidth)

    def _search_pdf(self, query: str):
        if self._pdf_search_model is not None:
            self._pdf_search_model.setSearchString(query.strip())
            self._update_pdf_search_count()

    def _update_pdf_search_count(self, *_):
        if self._pdf_search_model is not None:
            count = self._pdf_search_model.count()
            self.pdf_search_count.setText(f"{count} match(es)")

    def _update_pdf_status(self, *_):
        if self._pdf_document is None:
            return
        status = self._pdf_document.status()
        if status == QPdfDocument.Status.Ready:
            self.pdf_pages.setText(f"{self._pdf_document.pageCount()} pages")
            self.file_status.setText(f"PDF · {self._pdf_document.pageCount()} pages")
        elif status == QPdfDocument.Status.Error:
            self.pdf_pages.setText("PDF could not be opened")
            self.file_status.setText("PDF preview error")

    def _load_media(self, path: Path, is_video: bool):
        if not MEDIA_AVAILABLE:
            self._show_text(
                "Media playback is unavailable because Qt Multimedia is not installed in this build."
            )
            return
        self._player = QMediaPlayer(self)
        self._audio_output = QAudioOutput(self)
        self._player.setAudioOutput(self._audio_output)
        self.media_visual.setText("Loading media…")
        if is_video:
            self._video_widget = QVideoWidget()
            self._video_widget.setMinimumHeight(260)
            self.media_visual.hide()
            self.media_page.layout().insertWidget(0, self._video_widget, 1)
            self._player.setVideoOutput(self._video_widget)
        else:
            self.media_visual.setText(f"Audio file\n{path.name}")
            self.media_visual.show()
        self._player.positionChanged.connect(self.media_slider.setValue)
        self._player.positionChanged.connect(self._update_media_position)
        self._player.durationChanged.connect(self._set_media_duration)
        self._player.playbackStateChanged.connect(self._media_state_changed)
        self._player.errorOccurred.connect(
            lambda _err, message: self.file_status.setText(f"Playback error: {message}")
        )
        self._player.setSource(QUrl.fromLocalFile(str(path.resolve())))
        self.preview_stack.setCurrentWidget(self.media_page)
        self.file_status.setText("Video preview" if is_video else "Audio preview")
        self.media_play.setText("Play")
        self.media_slider.setValue(0)

    def _toggle_media(self):
        if self._player is None:
            return
        if self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self._player.pause()
        else:
            self._player.play()

    def _media_state_changed(self, state):
        if QMediaPlayer and state == QMediaPlayer.PlaybackState.PlayingState:
            self.media_play.setText("Pause")
        else:
            self.media_play.setText("Play")

    def _set_media_duration(self, duration: int):
        self.media_slider.setRange(0, max(duration, 0))
        self._update_media_position(self._player.position() if self._player else 0)

    def _seek_media(self, position: int):
        if self._player is not None:
            self._player.setPosition(position)

    def _update_media_position(self, position: int):
        if self._player is not None:
            duration = self._player.duration()
            self.media_position.setText(
                f"{self._time_text(position)} / {self._time_text(duration)}"
            )

    @staticmethod
    def _time_text(milliseconds: int) -> str:
        seconds = max(milliseconds, 0) // 1000
        return f"{seconds // 60:02d}:{seconds % 60:02d}"

    def _stop_media(self):
        if self._player is not None:
            self._player.stop()
            self._player.setSource(QUrl())
            self._player.deleteLater()
            self._player = None
        self._audio_output = None
        if self._video_widget is not None:
            self.media_page.layout().removeWidget(self._video_widget)
            self._video_widget.deleteLater()
            self._video_widget = None
        self.media_visual.show()
        self.media_slider.setValue(0)
        self.media_position.setText("00:00 / 00:00")

    def _load_text(self, path: Path):
        size = path.stat().st_size
        with path.open("rb") as stream:
            raw = stream.read(self.MAX_TEXT_BYTES + 1)
        clipped = len(raw) > self.MAX_TEXT_BYTES
        decoded = raw[:self.MAX_TEXT_BYTES].decode("utf-8-sig", errors="replace")
        self._show_text(decoded + ("\n\n[Preview truncated at 2 MiB.]" if clipped else ""))

    def _load_office(self, path: Path):
        if path.suffix.lower() == ".xlsx":
            try:
                from openpyxl import load_workbook
                workbook = load_workbook(path, read_only=True, data_only=True)
                output = []
                for sheet in workbook.worksheets[:20]:
                    output.append(f"=== {sheet.title} ===")
                    for row_no, row in enumerate(sheet.iter_rows(values_only=True), 1):
                        output.append("\t".join("" if value is None else str(value) for value in row))
                        if row_no >= 200:
                            output.append("[Sheet preview limited to 200 rows.]")
                            break
                workbook.close()
                self._show_text("\n".join(output)[:self.MAX_TEXT_BYTES])
                return
            except ImportError:
                self._show_text("Spreadsheet preview requires openpyxl. The workbook remains unchanged.")
                return
        xml_target = "word/document.xml" if path.suffix.lower() == ".docx" else None
        try:
            with zipfile.ZipFile(path) as archive:
                if xml_target:
                    xml = archive.read(xml_target)
                    root = ET.fromstring(xml)
                    paragraphs = []
                    for paragraph in root.iter():
                        if paragraph.tag.endswith("}p"):
                            text = "".join(
                                node.text or "" for node in paragraph.iter()
                                if node.tag.endswith("}t")
                            )
                            if text:
                                paragraphs.append(text)
                    self._show_text("\n".join(paragraphs)[:self.MAX_TEXT_BYTES])
                    return
                slides = sorted(
                    (name for name in archive.namelist()
                     if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)),
                    key=lambda name: int(re.search(r"slide(\d+)", name).group(1))
                )
                output = []
                for slide_name in slides[:100]:
                    root = ET.fromstring(archive.read(slide_name))
                    parts = [
                        node.text or "" for node in root.iter()
                        if node.tag.endswith("}t") and node.text
                    ]
                    output.append(f"--- {Path(slide_name).stem} ---")
                    output.extend(parts)
                self._show_text("\n".join(output)[:self.MAX_TEXT_BYTES] or "No readable slide text found.")
        except (zipfile.BadZipFile, KeyError, ET.ParseError) as exc:
            self._show_text(f"Office document could not be parsed: {exc}")

    def _load_archive(self, path: Path):
        entries = []
        if zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as archive:
                for info in archive.infolist()[:self.MAX_ARCHIVE_ENTRIES]:
                    if info.is_dir():
                        continue
                    entries.append(f"{format_bytes(info.file_size):>12}  {info.filename}")
                total = len(archive.infolist())
        else:
            try:
                with tarfile.open(path, "r:*") as archive:
                    members = archive.getmembers()
                    for member in members[:self.MAX_ARCHIVE_ENTRIES]:
                        if member.isfile():
                            entries.append(f"{format_bytes(member.size):>12}  {member.name}")
                    total = len(members)
            except (tarfile.TarError, OSError) as exc:
                self._show_text(f"Archive could not be listed: {exc}")
                return
        suffix_note = f"\n\nShowing up to {self.MAX_ARCHIVE_ENTRIES} entries; archive total: {total}."
        self._show_text("\n".join(entries) + suffix_note if entries else "No files found in archive.")

    def _calculate_hash_async(self):
        if self.current_path is None or not self.current_path.is_file():
            return
        if self._hash_workers:
            return
        self.hash_button.setEnabled(False)
        self.hash_button.setText("Hashing…")
        worker = HashWorker(self.current_path, self)
        self._hash_workers.append(worker)
        worker.completed.connect(self._hash_completed)
        worker.finished.connect(lambda worker=worker: self._hash_finished(worker))
        worker.start()

    def _hash_completed(self, path_text: str, digest: str, error: str):
        if self.current_path is not None and str(self.current_path) == path_text:
            if error:
                self.file_status.setText(f"Hash failed: {error}")
            else:
                self.details_page.appendPlainText(f"\nSHA-256: {digest}")
                self.file_status.setText("SHA-256 calculated")
    def _hash_finished(self, worker):
        if worker in self._hash_workers:
            self._hash_workers.remove(worker)
        self.hash_button.setEnabled(self.current_path is not None)
        self.hash_button.setText("Calculate SHA-256")

    def calculate_sha256(self) -> str:
        if self.current_path is None:
            return ""
        digest = hashlib.sha256()
        with self.current_path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        return digest.hexdigest()
