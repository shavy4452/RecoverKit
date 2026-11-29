from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Callable


def inspect_file(path: Path) -> tuple[bool, str]:
    """Run a non-destructive integrity check for supported formats."""
    suffix = path.suffix.lower()
    try:
        if suffix in {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".tif", ".tiff", ".webp"}:
            from PIL import Image
            with Image.open(path) as image:
                image.verify()
            return True, "Image structure is readable."
        if suffix in {".zip", ".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp"}:
            with zipfile.ZipFile(path) as archive:
                bad = archive.testzip()
            return (bad is None, "Archive integrity check passed." if bad is None else f"Corrupt archive member: {bad}")
        if suffix == ".pdf":
            with path.open("rb") as stream:
                header = stream.read(8)
                stream.seek(max(0, path.stat().st_size - 2048))
                tail = stream.read()
            if not header.startswith(b"%PDF-"):
                return False, "Missing PDF header."
            if b"%%EOF" not in tail:
                return False, "PDF header found, but EOF marker is missing; structure may be truncated."
            return True, "Basic PDF header/EOF check passed (not a full PDF validation)."
        return False, "No safe built-in checker for this file type."
    except Exception as exc:
        return False, f"Integrity check failed: {exc}"


def repair_file(source: Path, destination: Path, progress: Callable[[str], None] | None = None) -> tuple[bool, str]:
    """Attempt format-aware salvage into a new file; never edits the source."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    suffix = source.suffix.lower()
    try:
        if suffix in {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".tif", ".tiff", ".webp"}:
            from PIL import Image, ImageFile
            ImageFile.LOAD_TRUNCATED_IMAGES = True
            with Image.open(source) as image:
                image.load()
                image.save(destination, format=image.format or suffix.lstrip("."))
            return True, "Image was decoded and re-encoded. Review the output; missing pixels cannot be reconstructed."
        if suffix in {".zip", ".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp"}:
            with zipfile.ZipFile(source) as src, zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as dst:
                for item in src.infolist():
                    try:
                        data = src.read(item.filename)
                        dst.writestr(item, data)
                    except Exception as exc:
                        if progress:
                            progress(f"Skipped unreadable archive member: {item.filename} ({exc})")
            with zipfile.ZipFile(destination) as check:
                bad = check.testzip()
            if bad:
                return False, f"A readable copy was created, but it still has a corrupt member: {bad}"
            return True, "Readable archive members were copied into a new archive. Missing/corrupt members cannot be recreated."
        return False, "No safe automatic repair method is available for this file type."
    except Exception as exc:
        try:
            if destination.exists():
                destination.unlink()
        except OSError:
            pass
        return False, f"Repair attempt failed: {exc}"
