import os
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from recoverkit.preview import MultiFormatPreview, file_category, format_bytes


@pytest.mark.parametrize(
    ("filename", "expected"),
    [
        ("photo.jpg", "Image"),
        ("scan.pdf", "PDF"),
        ("clip.mp4", "Video"),
        ("recording.wav", "Audio"),
        ("report.docx", "Office"),
        ("slides.pptx", "Office"),
        ("budget.xlsx", "Office"),
        ("backup.zip", "Archive"),
        ("notes.txt", "Text"),
        ("data.csv", "Text"),
        ("unknown.bin", "Other"),
    ],
)
def test_file_category(filename: str, expected: str):
    assert file_category(Path(filename)) == expected


@pytest.mark.parametrize(
    ("size", "expected"),
    [
        (0, "0 B"),
        (512, "512 B"),
        (1024, "1.0 KB"),
        (1024 * 1024, "1.0 MB"),
    ],
)
def test_format_bytes(size: int, expected: str):
    assert format_bytes(size) == expected


def test_preview_widget_initializes():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    widget = MultiFormatPreview()
    assert widget.tabs.count() == 3
    widget.close()
    app.processEvents()
