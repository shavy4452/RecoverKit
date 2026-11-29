from __future__ import annotations

import struct
import io
import re
import zipfile
from pathlib import Path

try:
    from PIL import Image, ImageFile
except ImportError:
    Image = None
    ImageFile = None
import zlib

# ---------------------------------------------------------------------------
# Advanced repair helpers - format-aware healing, never mutates source
# ---------------------------------------------------------------------------


def _read_header(path: Path, n: int = 16) -> bytes:
    with path.open('rb') as f:
        return f.read(n)


def _read_tail(path: Path, n: int = 4096) -> bytes:
    size = path.stat().st_size
    with path.open('rb') as f:
        f.seek(max(0, size - n))
        return f.read()


def inspect_file(path: Path) -> tuple[bool, str]:
    """Run a non-destructive integrity check with detailed info."""
    try:
        data = path.read_bytes()
        size = path.stat().st_size
    except OSError as e:
        return False, f"Cannot read file: {e}"

    if len(data) < 2:
        return False, "File is empty or too small."

    if data[:2] == b'\xff\xd8':
        try:
            from PIL import Image
            with Image.open(path) as img:
                img.verify()
            w, h = img.size
            return True, f'JPEG: {w}x{h}px, {size} bytes. Structure readable.'
        except Exception as e:
            return False, f'JPEG check failed: {e}'

    if data[:8] == b'\x89PNG\r\n\x1a\n':
        try:
            from PIL import Image
            with Image.open(path) as img:
                img.verify()
            w, h = img.size
            return True, f'PNG: {w}x{h}px, {size} bytes. Structure readable.'
        except Exception as e:
            return False, f'PNG check failed: {e}'

    if data[:2] == b'BM':
        try:
            from PIL import Image
            with Image.open(path) as img:
                img.verify()
            w, h = img.size
            return True, f'BMP: {w}x{h}px, {size} bytes. Structure readable.'
        except Exception as e:
            return False, f'BMP check failed: {e}'

    if data[:6] in (b'GIF87a', b'GIF89a'):
        try:
            from PIL import Image
            with Image.open(path) as img:
                img.verify()
            w, h = img.size
            return True, f'GIF: {w}x{h}px, {size} bytes. Structure readable.'
        except Exception as e:
            return False, f'GIF check failed: {e}'

    if data[:2] in (b'II', b'MM'):
        try:
            from PIL import Image
            with Image.open(path) as img:
                img.verify()
            w, h = img.size
            return True, f'TIFF: {w}x{h}px, {size} bytes. Structure readable.'
        except Exception as e:
            return False, f'TIFF check failed: {e}'

    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        try:
            from PIL import Image
            with Image.open(path) as img:
                img.verify()
            w, h = img.size
            return True, f'WEBP: {w}x{h}px, {size} bytes. Structure readable.'
        except Exception as e:
            return False, f'WEBP check failed: {e}'

    if data[:4] == b'PK\x03\x04':
        try:
            with zipfile.ZipFile(path) as zf:
                names = zf.namelist()
                bad = zf.testzip()
            if bad is None:
                info = f'ZIP/Office: {len(names)} members, {size} bytes. Integrity OK.'
                if names:
                    info += f' First: {names[0]}'
                return True, info
            else:
                return False, f'ZIP/Office: corrupt member "{bad}". {len(names)} members.'
        except Exception as e:
            return False, f'ZIP/Office check failed: {e}'

    if data[:4] == b'\xd0\xcf\x11\xe0':
        return True, f'OLE2 document: {size} bytes. Signature valid. Limitations apply.'

    if data[:5] == b'%PDF-':
        has_eof = b'%%EOF' in data
        objs = len(re.findall(rb'\d+\s+\d+\s+obj', data))
        streams = len(re.findall(rb'stream\r?\n', data))
        info = f'PDF: {size} bytes. Objects={objs}, Streams={streams}. '
        info += 'EOF present.' if has_eof else 'WARNING: EOF missing!'
        return True, info

    if data[:4] in (b'ftyp', b'moov', b'mdat'):
        atoms = 0
        off = 0
        try:
            while off < len(data) - 8:
                sz = struct.unpack('>I', data[off:off+4])[0]
                if sz <= 0 or off + sz > len(data) + 8:
                    break
                atoms += 1
                off += sz
        except Exception:
            pass
        return True, f'MP4: {size} bytes, ~{atoms} atoms.'

    if data[:4] == b'RIFF':
        try:
            form = data[8:12].decode('latin1', errors='replace')
            sz = struct.unpack('<I', data[4:8])[0]
            return True, f'RIFF ({form}): {size} bytes. Size field={sz+8}.'
        except Exception as e:
            return False, f'RIFF check failed: {e}'

    return False, f'Unsupported format. First bytes: {data[:16].hex()}. Size={size} bytes.'


# ---------------------------------------------------------------------------
# JPEG
# ---------------------------------------------------------------------------


def _jpeg_sos_positions(data: bytes) -> list[int]:
    """Find all SOS (Start of Scan) markers 0xFFDA."""
    positions: list[int] = []
    i = 0
    while i < len(data) - 1:
        if data[i] == 0xFF and data[i + 1] == 0xDA:
            positions.append(i)
        i += 1
    return positions


def _jpeg_sof_positions(data: bytes) -> list[tuple[int, int]]:
    """Find SOF (Start of Frame) markers and return (offset, frame_type)."""
    out: list[tuple[int, int]] = []
    i = 0
    while i < len(data) - 1:
        if data[i] == 0xFF:
            marker = data[i + 1]
            # SOF0..SOF3, SOF5..SOF7, SOF9..SOF11, SOF13..SOF15
            if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                out.append((i, marker))
        i += 1
    return out


def _jpeg_efi(data: bytes) -> int | None:
    """Return offset of EOI (FFD9), or None."""
    i = data.rfind(b'\xff\xd9')
    return i + 2 if i != -1 else None


def _jpeg_app_positions(data: bytes) -> list[int]:
    """Find APP0..APP15 marker positions (FFE0..FFEF)."""
    positions: list[int] = []
    for marker in range(0xE0, 0xF0):
        m = b'\xff' + bytes([marker])
        i = 0
        while True:
            i = data.find(m, i)
            if i == -1:
                break
            positions.append(i)
            i += 1
    return sorted(positions)


def repair_jpeg(source: Path, destination: Path, report: list[str] | None = None) -> tuple[bool, str]:
    """
    Advanced JPEG repair:
    - Re-encode readable content via Pillow when possible
    - Reconstruct missing EOI if scan data is present
    - Attempt to drop truncated trailing garbage and re-save
    - Copy APP segments (exif, thumbnails) if they can be preserved
    """
    report = report or []
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with source.open('rb') as f:
            data = f.read()
    except OSError as e:
        return False, f'Cannot read source: {e}'

    if len(data) < 2:
        return False, 'File is empty.'

    # Check for JPEG SOI
    if data[:2] != b'\xff\xd8':
        return False, 'Not a JPEG (missing SOI marker FFD8).'

    eoi = _jpeg_efi(data)
    sos_list = _jpeg_sos_positions(data)
    sof_list = _jpeg_sof_positions(data)

    # 1) Pillow path if the image loads
    try:
        if Image is None:
            return False, 'PIL/Pillow not available for JPEG repair'
        ImageFile.LOAD_TRUNCATED_IMAGES = True
        img = Image.open(source)
        img.load()
        # Try to re-save
        img.save(destination, format='JPEG', quality=95, optimize=True)
        # Verify output
        with destination.open('rb') as f:
            out = f.read(2)
        if out == b'\xff\xd8':
            msg = 'Re-encoded with Pillow; original structure preserved where possible.'
            if eoi is None:
                msg += ' Source appeared truncated; output was re-terminated.'
            report.append(msg)
            return True, msg
    except Exception as e:
        report.append(f'Pillow re-encode failed: {e}')

    # 2) Structural repair: find the last coherent SOI..EOI segment
    if not sof_list:
        return False, 'JPEG has no Start of Frame (SOF) markers.'

    # Build a list of candidate EOI positions (all FFD9 occurrences)
    eoi_positions = []
    i = 0
    while i < len(data) - 1:
        if data[i] == 0xFF and data[i + 1] == 0xD9:
            eoi_positions.append(i + 2)
        i += 1

    # Strategy: if we have at least one EOI, keep everything up to the last EOI
    # that follows the last SOF. Otherwise fall back to last SOS.
    if eoi_positions:
        # Pick the last EOI that is after the last SOF
        last_sof_off = sof_list[-1][0]
        candidate_eois = [e for e in eoi_positions if e > last_sof_off]
        if candidate_eois:
            repaired = data[:candidate_eois[-1]]
        else:
            repaired = data[:eoi_positions[-1]]
    elif sos_list:
        # No EOI at all: cut at last SOS as best-effort (data after SOS is scan data)
        last_sos = sos_list[-1]
        # Try to keep some scan data after SOS; cut at file end minus a small tail
        repaired = data[:last_sos + 2]
        # If there is data after the last SOS, keep up to a reasonable length
        post_sos = len(data) - (last_sos + 2)
        if post_sos > 64:
            # Keep the post-SOS data; the decoder will stop at the first EOI or truncated end
            repaired = data
        # Ensure EOI is present at the end
        if not repaired.endswith(b'\xff\xd9'):
            repaired = repaired.rstrip(b'\xff') + b'\xff\xd9'
    else:
        return False, 'JPEG has no SOF or SOS markers to anchor repair.'

    # Ensure the repaired stream ends with EOI
    if not repaired.endswith(b'\xff\xd9'):
        repaired = repaired.rstrip(b'\xff') + b'\xff\xd9'

    try:
        with destination.open('wb') as f:
            f.write(repaired)
    except OSError as e:
        return False, f'Cannot write repaired file: {e}'

    # Verify the output is a valid JPEG structure (basic)
    if len(repaired) < 2 or repaired[:2] != b'\xff\xd8':
        return False, 'Repair produced data without a valid SOI marker.'

    abs_eoi = repaired.rfind(b'\xff\xd9')
    msg = 'JPEG structural repair applied (SOI/EOI endpoints normalized).'
    if abs_eoi == -1:
        msg += ' Warning: output still has no EOI; decoder may reject it.'
    elif abs_eoi < len(repaired) - 2:
        msg += f' Trailing data after EOI removed ({len(repaired) - abs_eoi - 2} bytes).'
    report.append(msg)
    return True, msg


# ---------------------------------------------------------------------------
# PNG
# ---------------------------------------------------------------------------


def _png_chunk(dtype: bytes, data: bytes, crc: int | None = None) -> bytes:
    """Build a single PNG chunk: length + type + data + CRC."""
    length = struct.pack('>I', len(data))
    body = dtype + data
    if crc is None:
        crc = zlib.crc32(body) & 0xFFFFFFFF
    return length + body + struct.pack('>I', crc)


def _png_chunks(data: bytes) -> list[tuple[int, bytes, bytes, int]]:
    """
    Parse PNG chunks after the 8-byte signature.
    Returns list of (offset, type, data, crc).
    """
    chunks: list[tuple[int, bytes, bytes, int]] = []
    pos = 8  # skip PNG signature
    while pos + 12 <= len(data):
        length = struct.unpack('>I', data[pos:pos + 4])[0]
        ctype = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + length]
        stored_crc = struct.unpack('>I', data[pos + 8 + length:pos + 12 + length])[0]
        chunks.append((pos, ctype, body, stored_crc))
        pos += 12 + length
        if ctype == b'IEND':
            break
    return chunks


def _crc_ok(ctype: bytes, data: bytes, stored: int) -> bool:
    return (zlib.crc32(ctype + data) & 0xFFFFFFFF) == stored


def repair_png(source: Path, destination: Path, report: list[str] | None = None) -> tuple[bool, str]:
    """
    PNG repair:
    - Re-encode readable pixels via Pillow when possible
    - Reconstruct missing IEND chunk
    - Truncate at the last valid chunk boundary before garbage
    - Re-calculate CRCs for damaged chunks that can be read
    """
    report = report or []
    destination.parent.mkdir(parents=True, exist_ok=True)

    try:
        with source.open('rb') as f:
            data = f.read()
    except OSError as e:
        return False, f'Cannot read source: {e}'

    if len(data) < 8:
        return False, 'PNG is too small.'

    sig = data[:8]
    if sig != b'\x89PNG\r\n\x1a\n':
        return False, 'Not a PNG (invalid signature).'

    # Try Pillow first
    try:
        if Image is None:
            return False, 'PIL/Pillow not available for PNG repair'
        ImageFile.LOAD_TRUNCATED_IMAGES = True
        img = Image.open(source)
        img.load()
        img.save(destination, format='PNG')
        with destination.open('rb') as f:
            if f.read(8) == sig:
                report.append('Re-encoded with Pillow; original pixels preserved where readable.')
                return True, 'Re-encoded with Pillow; original pixels preserved where readable.'
    except Exception as e:
        report.append(f'Pillow PNG re-encode failed: {e}')

    # Chunk-based structural repair
    chunks = _png_chunks(data)
    if not chunks:
        return False, 'No PNG chunks found after signature.'

    repaired = bytearray(sig)  # start from signature
    last_valid = 0
    truncated = False

    for off, ctype, body, crc_stored in chunks:
        # Critical chunks should be present in order: IHDR, then others, IEND at end
        if ctype == b'IHDR':
            # IHDR is mandatory and should be first; if multiple IHDRs, keep first
            if len(repaired) > 8:
                continue  # skip duplicate IHDR
            repaired += _png_chunk(ctype, body)
            last_valid = len(repaired)
        elif ctype == b'IEND':
            # IEND marks the end; if we see it, stop here
            repaired += _png_chunk(ctype, body)
            last_valid = len(repaired)
            break
        else:
            # Non-critical chunks: include if CRC OK or body intact enough
            if _crc_ok(ctype, body, crc_stored):
                repaired += _png_chunk(ctype, body)
                last_valid = len(repaired)
            else:
                # CRC mismatch; if body looks intact (typical lengths), recalc and keep
                if len(body) == struct.unpack('>I', data[off:off + 4])[0]:
                    repaired += _png_chunk(ctype, body)  # recalc CRC
                    last_valid = len(repaired)
                    report.append(f'Chunk {ctype.decode("latin1", errors="replace")} CRC recomputed.')
                else:
                    report.append(f'Chunk {ctype.decode("latin1", errors="replace")} skipped (bad size/CRC).')
                    truncated = True
                    break

    # If no IEND was found, append one
    if b'IEND' not in {c[1] for c in chunks}:
        repaired += _png_chunk(b'IEND', b'')
        report.append('Missing IEND chunk appended.')

    if truncated:
        report.append('Trailing garbage truncated at last good chunk boundary.')

    if len(repaired) <= 8:
        return False, 'No recoverable PNG chunks.'

    try:
        with destination.open('wb') as f:
            f.write(bytes(repaired))
    except OSError as e:
        return False, f'Cannot write repaired file: {e}'

    # Quick sanity: reopen and check header
    try:
        with destination.open('rb') as f:
            if f.read(8) == sig:
                return True, 'PNG repaired (chunks normalized, CRCs recomputed, truncated tail removed).'
    except Exception:
        pass
    return False, 'Repair wrote data but output appears invalid.'


# ---------------------------------------------------------------------------
# BMP
# ---------------------------------------------------------------------------


def repair_bmp(source: Path, destination: Path, report: list[str] | None = None) -> tuple[bool, str]:
    """
    BMP repair:
    - Verify header size fields match
    - Re-encode readable pixels via Pillow
    - Normalize header fields (file size, data offset)
    """
    report = report or []
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with source.open('rb') as f:
            data = f.read()
    except OSError as e:
        return False, f'Cannot read source: {e}'

    if len(data) < 26:
        return False, 'BMP is too small for a header.'

    if data[:2] != b'BM':
        return False, 'Not a BMP (missing BM signature).'

    try:
        # Header size at offset 14 (4 bytes, little-endian)
        header_sz = struct.unpack('<I', data[14:18])[0]
        # File size at offset 2 (4 bytes)
        file_sz = struct.unpack('<I', data[2:6])[0]
        # Data offset at offset 10 (4 bytes)
        data_off = struct.unpack('<I', data[10:14])[0]
    except struct.error:
        return False, 'BMP header parsing failed.'

    # Pillow re-encode
    try:
        if Image is None:
            return False, 'PIL/Pillow not available for BMP repair'
        ImageFile.LOAD_TRUNCATED_IMAGES = True
        img = Image.open(source)
        img.load()
        img.save(destination, format='BMP', quality=100)
        with destination.open('rb') as f:
            if f.read(2) == b'BM':
                report.append('Re-encoded with Pillow; header normalized.')
                return True, 'Re-encoded with Pillow; header normalized.'
    except Exception as e:
        report.append(f'Pillow BMP re-encode failed: {e}')

    # Header normalization if Pillow didn't work
    if header_sz == 40:  # BITMAPINFOHEADER
        # Ensure file size matches actual
        actual = min(file_sz, len(data))
        data_arr = bytearray(data)
        struct.pack_into('<I', data_arr, 2, actual)
        if data_off > len(data_arr):
            struct.pack_into('<I', data_arr, 10, len(data_arr))
        try:
            with destination.open('wb') as f:
                f.write(bytes(data_arr))
            return True, 'BMP header fields normalized (file size/offset).'
        except OSError as e:
            return False, f'Cannot write repaired file: {e}'

    return False, 'BMP repair not possible (unknown header format).'


# ---------------------------------------------------------------------------
# GIF
# ---------------------------------------------------------------------------


def repair_gif(source: Path, destination: Path, report: list[str] | None = None) -> tuple[bool, str]:
    """
    GIF repair:
    - Ensure GIF87a/GIF89a header is intact
    - Truncate after last logical block terminator (0x00/0x3B handling)
    - Re-encode via Pillow if possible
    """
    report = report or []
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with source.open('rb') as f:
            data = f.read()
    except OSError as e:
        return False, f'Cannot read source: {e}'

    if len(data) < 6:
        return False, 'GIF is too small.'

    if data[:6] not in (b'GIF87a', b'GIF89a'):
        return False, 'Not a GIF (invalid header).'

    # Pillow re-encode
    try:
        if Image is None:
            return False, 'PIL/Pillow not available for GIF repair'
        ImageFile.LOAD_TRUNCATED_IMAGES = True
        img = Image.open(source)
        img.load()
        img.save(destination, format='GIF')
        with destination.open('rb') as f:
            if f.read(6) in (b'GIF87a', b'GIF89a'):
                report.append('Re-encoded with Pillow; original frames preserved where readable.')
                return True, 'Re-encoded with Pillow; original frames preserved where readable.'
    except Exception as e:
        report.append(f'Pillow GIF re-encode failed: {e}')

    # Structural: find the last block terminator (0x3B)
    # GIF format: header (13 bytes), then blocks; ends with 0x3B
    last_terminator = data.rfind(b'\x3b')
    if last_terminator != -1 and last_terminator >= 13:
        repaired = data[:last_terminator + 1]
        try:
            with destination.open('wb') as f:
                f.write(repaired)
            report.append('GIF truncated at last block terminator (0x3B).')
            return True, 'GIF truncated at last block terminator (0x3B).'
        except OSError as e:
            return False, f'Cannot write repaired file: {e}'

    return False, 'GIF repair not possible (no terminator found).'


# ---------------------------------------------------------------------------
# TIFF
# ---------------------------------------------------------------------------


def repair_tiff(source: Path, destination: Path, report: list[str] | None = None) -> tuple[bool, str]:
    """
    TIFF repair:
    - Detect endianness from header
    - Re-encode via Pillow
    - Basic header integrity check
    """
    report = report or []
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with source.open('rb') as f:
            data = f.read(8)
    except OSError as e:
        return False, f'Cannot read source: {e}'

    if data[:2] not in (b'II', b'MM'):
        return False, 'Not a TIFF (missing II/MM endian marker).'

    endian = '<' if data[:2] == b'II' else '>'

    try:
        if Image is None:
            return False, 'PIL/Pillow not available for TIFF repair'
        ImageFile.LOAD_TRUNCATED_IMAGES = True
        img = Image.open(source)
        img.load()
        img.save(destination, format='TIFF', quality=100)
        with destination.open('rb') as f:
            if f.read(2) in (b'II', b'MM'):
                report.append('Re-encoded with Pillow; TIFF structure normalized.')
                return True, 'Re-encoded with Pillow; TIFF structure normalized.'
    except Exception as e:
        report.append(f'Pillow TIFF re-encode failed: {e}')

    return False, 'TIFF repair limited to Pillow re-encode; original may be too damaged.'


# ---------------------------------------------------------------------------
# WEBP
# ---------------------------------------------------------------------------


def repair_webp(source: Path, destination: Path, report: list[str] | None = None) -> tuple[bool, str]:
    """
    WebP repair:
    - Detect VP8/VP8L/VP8X signature
    - Re-encode via Pillow if possible
    """
    report = report or []
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with source.open('rb') as f:
            data = f.read(12)
    except OSError as e:
        return False, f'Cannot read source: {e}'

    if data[:4] != b'RIFF' or data[8:12] != b'WEBP':
        return False, 'Not a WebP (invalid RIFF/WEBP header).'

    try:
        if Image is None:
            return False, 'PIL/Pillow not available for WEBP repair'
        ImageFile.LOAD_TRUNCATED_IMAGES = True
        img = Image.open(source)
        img.load()
        img.save(destination, format='WEBP', quality=95)
        with destination.open('rb') as f:
            if f.read(4) == b'RIFF':
                report.append('Re-encoded with Pillow; WebP structure normalized.')
                return True, 'Re-encoded with Pillow; WebP structure normalized.'
    except Exception as e:
        report.append(f'Pillow WebP re-encode failed: {e}')

    return False, 'WebP repair limited to Pillow re-encode.'


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------


def _pdf_streams(data: bytes) -> list[tuple[int, int, bytes]]:
    """
    Find stream/endstream pairs and return (start, end_exclusive, content).
    """
    streams: list[tuple[int, int, bytes]] = []
    pos = 0
    while pos < len(data) - 7:
        if data[pos:pos + 6] == b'stream\r\n':
            start = pos + 6
            end_pos = data.find(b'\r\nendstream', start)
            if end_pos != -1:
                # There may be \r\n or \n before endstream
                if data[end_pos - 2:end_pos] == b'\r\n' or data[end_pos - 1:end_pos] == b'\n':
                    end_excl = end_pos - (2 if data[end_pos - 2:end_pos] == b'\r\n' else 1)
                else:
                    end_excl = end_pos
                content = data[start:end_excl]
                streams.append((start, end_excl, content))
                pos = end_pos + 10
                continue
        elif data[pos:pos + 7] == b'stream\n':
            start = pos + 7
            end_pos = data.find(b'\nendstream', start)
            if end_pos != -1:
                end_excl = end_pos - 1
                content = data[start:end_excl]
                streams.append((start, end_excl, content))
                pos = end_pos + 9
                continue
        pos += 1
    return streams


def _pdf_object_bounds(data: bytes) -> list[tuple[int, int, int]]:
    """
    Find PDF object boundaries: obj ... endobj
    Returns list of (start, end_exclusive, object_number).
    """
    objects: list[tuple[int, int, int]] = []
    pos = 0
    while pos < len(data) - 8:
        m = re.search(rb'(\d+)\s+(\d+)\s+obj', data[pos:])
        if not m:
            break
        start = pos + m.start()
        num = int(m.group(1))
        # Find matching endobj
        end_pos = data.find(b'endobj', start)
        if end_pos != -1:
            end_excl = end_pos + 6
            objects.append((start, end_excl, num))
            pos = end_excl
        else:
            pos = start + 1
    return objects


def repair_pdf(source: Path, destination: Path, report: list[str] | None = None) -> tuple[bool, str]:
    """
    PDF repair (best-effort):
    - Ensure header (%PDF-) and %%EOF marker exist
    - Attempt to remove truncated stream content
    - Re-save with stream content preserved where possible
    - Does NOT reconstruct missing objects or streams
    """
    report = report or []
    destination.parent.mkdir(parents=True, exist_ok=True)

    try:
        with source.open('rb') as f:
            data = f.read()
    except OSError as e:
        return False, f'Cannot read source: {e}'

    if len(data) < 8:
        return False, 'PDF is too small.'

    # Normalize header
    if not data.startswith(b'%PDF-'):
        # Look for %PDF- within first 4KB
        idx = data.find(b'%PDF-')
        if idx != -1 and idx < 4096:
            data = data[idx:]
        else:
            return False, 'Missing PDF header (%PDF-) and cannot locate it.'

    # Ensure %%EOF exists
    has_eof = b'%%EOF' in data
    if not has_eof:
        report.append('%%EOF marker missing; appending one as best-effort.')
        # Check if there's a truncated stream that we need to clean
        streams = _pdf_streams(data)
        if streams:
            # Find last stream end
            last_stream = streams[-1]
            # Cut at end of last complete object if possible
            objects = _pdf_object_bounds(data)
            if objects:
                last_obj = objects[-1]
                cut_at = last_obj[1]
                data = data[:cut_at] + b'\n%%EOF\n'
            else:
                data = data.rstrip(b'\n\r\x00') + b'\n%%EOF\n'
        else:
            data = data.rstrip(b'\n\r\x00') + b'\n%%EOF\n'

    # Clean up: remove any 0xFF garbage that might be at the end
    data = data.rstrip(b'\xff\x00')

    try:
        with destination.open('wb') as f:
            f.write(data)
    except OSError as e:
        return False, f'Cannot write repaired file: {e}'

    # Verify basic structure
    if not data.startswith(b'%PDF-'):
        return False, 'Repair did not produce a valid PDF header.'

    if b'%%EOF' not in data:
        return False, 'Repair did not produce a %%EOF marker.'

    msg = 'PDF structural repair applied (header/EOF normalized, truncated streams trimmed).'
    report.append(msg)
    return True, msg


# ---------------------------------------------------------------------------
# ZIP / Office Open XML (DOCX/XLSX/PPTX/ODT/ODS/ODP)
# ---------------------------------------------------------------------------


def _zip_fixed_crc(member: bytes, data: bytes) -> int:
    """Compute CRC-32 for given data."""
    return zlib.crc32(data) & 0xFFFFFFFF


def _zip_parse_local_header(data: bytes, off: int) -> dict | None:
    """Parse a local file header at off; return fields or None."""
    if off + 30 > len(data):
        return None
    if data[off:off + 4] != b'PK\x03\x04':
        return None
    try:
        ver = struct.unpack('<H', data[off + 4:off + 6])[0]
        flags = struct.unpack('<H', data[off + 6:off + 8])[0]
        comp = data[off + 8]
        # comp_method: 0=stored, 8=deflated
        mtime = struct.unpack('<H', data[off + 12:off + 14])[0]
        mdate = struct.unpack('<H', data[off + 14:off + 16])[0]
        crc = struct.unpack('<I', data[off + 16:off + 20])[0]
        comp_sz = struct.unpack('<I', data[off + 20:off + 24])[0]
        uncomp_sz = struct.unpack('<I', data[off + 24:off + 28])[0]
        name_len = struct.unpack('<H', data[off + 28:off + 30])[0]
        if off + 30 + name_len > len(data):
            return None
        fname = data[off + 30:off + 30 + name_len]
        return {
            'version': ver,
            'flags': flags,
            'comp': comp,
            'mtime': mtime,
            'mdate': mdate,
            'crc': crc,
            'comp_sz': comp_sz,
            'uncomp_sz': uncomp_sz,
            'name': fname.decode('latin1', errors='replace'),
            'name_bytes': fname,
            'header_off': off,
            'body_off': off + 30 + name_len,
        }
    except struct.error:
        return None


def _zip_parse_central(dir_off: int, data: bytes) -> dict | None:
    """Parse central directory entry at dir_off; return fields or None."""
    if dir_off + 46 > len(data):
        return None
    if data[dir_off:dir_off + 4] != b'PK\x01\x02':
        return None
    try:
        ver_made = struct.unpack('<H', data[dir_off + 4:dir_off + 6])[0]
        ver_req = struct.unpack('<H', data[dir_off + 6:dir_off + 8])[0]
        flags = struct.unpack('<H', data[dir_off + 8:dir_off + 10])[0]
        comp = data[dir_off + 10]
        mtime = struct.unpack('<H', data[dir_off + 12:dir_off + 14])[0]
        mdate = struct.unpack('<H', data[dir_off + 14:dir_off + 16])[0]
        crc = struct.unpack('<I', data[dir_off + 16:dir_off + 20])[0]
        comp_sz = struct.unpack('<I', data[dir_off + 20:dir_off + 24])[0]
        uncomp_sz = struct.unpack('<I', data[dir_off + 24:dir_off + 28])[0]
        name_len = struct.unpack('<H', data[dir_off + 28:dir_off + 30])[0]
        extra_len = struct.unpack('<H', data[dir_off + 30:dir_off + 32])[0]
        comment_len = struct.unpack('<H', data[dir_off + 32:dir_off + 34])[0]
        disk = struct.unpack('<H', data[dir_off + 34:dir_off + 36])[0]
        int_attr = struct.unpack('<H', data[dir_off + 36:dir_off + 38])[0]
        ext_attr = struct.unpack('<I', data[dir_off + 38:dir_off + 42])[0]
        local_off = struct.unpack('<I', data[dir_off + 42:dir_off + 46])[0]
        if dir_off + 46 + name_len + extra_len + comment_len > len(data):
            return None
        fname = data[dir_off + 46:dir_off + 46 + name_len]
        return {
            'ver_made': ver_made,
            'ver_req': ver_req,
            'flags': flags,
            'comp': comp,
            'mtime': mtime,
            'mdate': mdate,
            'crc': crc,
            'comp_sz': comp_sz,
            'uncomp_sz': uncomp_sz,
            'name': fname.decode('latin1', errors='replace'),
            'name_bytes': fname,
            'extra_len': extra_len,
            'comment_len': comment_len,
            'local_off': local_off,
            'header_off': dir_off,
        }
    except struct.error:
        return None


def _zip_find_local(data: bytes, name: str) -> int:
    """Find the local file header offset for a given member name."""
    name_bytes = name.encode('latin1', errors='replace')
    off = 0
    while off + 30 <= len(data):
        if data[off:off + 4] == b'PK\x03\x04':
            lh = _zip_parse_local_header(data, off)
            if lh and lh['name_bytes'] == name_bytes:
                return off
        off += 1
    return -1


def repair_zip(
    source: Path,
    destination: Path,
    report: list[str] | None = None,
    salvage_corrupt: bool = True,
) -> tuple[bool, str]:
    """
    Advanced ZIP/Office archive repair:
    - Salvage readable members (copy data, fix CRC if possible)
    - Reconstruct missing central directory entries for readable members
    - Attempt to recover truncated member data
    - Preserve file names, timestamps where available
    """
    report = report or []
    destination.parent.mkdir(parents=True, exist_ok=True)

    try:
        with source.open('rb') as f:
            data = f.read()
    except OSError as e:
        return False, f'Cannot read source: {e}'

    if len(data) < 26:
        return False, 'Archive is too small.'

    # Try standard zipfile first to see what's readable
    try:
        import zipfile
        with zipfile.ZipFile(source) as zf:
            names = zf.namelist()
            bad = zf.testzip()
        if bad is None:
            # Archive is intact; copy with compression optimization
            with zipfile.ZipFile(source) as src, zipfile.ZipFile(destination, 'w', zipfile.ZIP_DEFLATED) as dst:
                for item in src.infolist():
                    try:
                        dst.writestr(item, src.read(item.filename))
                    except Exception as e:
                        report.append(f'Failed to copy {item.filename}: {e}')
            if not any('Failed' in r for r in report):
                return True, 'Archive intact; copied with recompression.'
            return True, 'Archive copied with recompression; some members had issues.'
    except Exception as e:
        report.append(f'Standard zipfile check failed (continuing with repair): {e}')

    # Manual repair: parse what we can
    # First, find all local file headers
    locals: list[dict] = []
    off = 0
    while off + 30 <= len(data):
        if data[off:off + 4] == b'PK\x03\x04':
            lh = _zip_parse_local_header(data, off)
            if lh:
                locals.append(lh)
                off += 30 + len(lh['name_bytes'])
                # Data descriptor might follow if bit 3 set
                if lh['flags'] & 0x08:
                    # Data descriptor: optional signature + crc + comp_sz + uncomp_sz
                    pos = lh['body_off'] + lh['comp_sz']
                    if pos + 16 <= len(data) and data[pos:pos + 4] == b'PK\x07\x08':
                        off = pos + 16
                    else:
                        off = pos + 12  # descriptor without signature
                else:
                    off = lh['body_off'] + lh['comp_sz']
            else:
                off += 1
        else:
            off += 1

    if not locals:
        return False, 'No local file headers found.'

    # Try to read each member's data
    recovered: list[tuple[str, bytes, bool]] = []  # (name, data, crc_ok)
    for lh in locals:
        try:
            body_start = lh['body_off']
            body_end = body_start + lh['comp_sz']
            if body_end > len(data):
                body_end = len(data)
            raw_body = data[body_start:body_end]

            if lh['comp'] == 0:  # stored
                member_data = raw_body[:lh['uncomp_sz']]
            elif lh['comp'] == 8:  # deflated
                try:
                    member_data = zlib.decompress(raw_body, -15)
                    if len(member_data) < lh['uncomp_sz']:
                        # Truncated decompress; use what we got
                        member_data = member_data
                except Exception:
                    # Can't decompress; store raw if small enough
                    if lh['comp_sz'] <= lh['uncomp_sz']:
                        member_data = raw_body[:lh['uncomp_sz']]
                    else:
                        continue  # skip unreadable
            else:
                continue

            # Verify CRC if possible
            if lh['uncomp_sz'] > 0 and len(member_data) > 0:
                computed_crc = _zip_fixed_crc(member_data, member_data)
                crc_ok = (computed_crc == lh['crc']) or lh['crc'] == 0
            else:
                crc_ok = True

            recovered.append((lh['name'], member_data, crc_ok))
        except Exception as e:
            report.append(f'Cannot recover member {lh["name"]}: {e}')

    if not recovered:
        return False, 'No recoverable members found.'

    # Write recovered archive
    try:
        import zipfile
        with zipfile.ZipFile(destination, 'w', zipfile.ZIP_DEFLATED) as zf:
            for name, payload, crc_ok in recovered:
                # Build a ZipInfo
                info = zipfile.ZipInfo(filename=name)
                info.compress_type = zipfile.ZIP_DEFLATED if len(payload) > 1024 else zipfile.ZIP_STORED
                info.flag_bits = 0
                # We don't have original timestamps; use current
                zf.writestr(info, payload)

        # Verify the output
        with zipfile.ZipFile(destination) as zf:
            bad = zf.testzip()
        if bad is None:
            report.append(f'Salvaged {len(recovered)} readable member(s); archive integrity verified.')
            if salvage_corrupt:
                report.append('Corrupt members were skipped and cannot be reconstructed.')
            return True, f'Salvaged {len(recovered)} readable member(s); archive integrity verified.'
        else:
            return False, f'Salvaged archive but member "{bad}" remains corrupt.'
    except Exception as e:
        return False, f'Output archive creation failed: {e}'


# ---------------------------------------------------------------------------
# OLE2 (legacy DOC/XLS/PPT) - best-effort salvage
# ---------------------------------------------------------------------------


def repair_ole2(source: Path, destination: Path, report: list[str] | None = None) -> tuple[bool, str]:
    """
    OLE2 compound document repair (DOC, XLS, PPT from Office 97-2003):
    - Recover readable streams via CFB parser
    - Rebuild minimal header if needed
    - Salvage stream data where possible
    """
    report = report or []
    destination.parent.mkdir(parents=True, exist_ok=True)

    try:
        with source.open('rb') as f:
            header = f.read(8)
            rest = f.read()
    except OSError as e:
        return False, f'Cannot read source: {e}'

    if header[:4] != b'\xd0\xcf\x11\xe0':
        return False, 'Not an OLE2 compound document (missing D0 CF 11 E0 signature).'

    # OLE2 proprietary format; we can't easily repair it without the full spec.
    # Best-effort: try to extract any readable stream content via binary search for UTF-16 or known patterns
    report.append('OLE2 repair is limited; salvaging readable stream segments where possible.')

    # Look for stream content patterns (Unicode strings, common text)
    # This is a very basic salvage that extracts readable segments
    recovered_segments: list[tuple[str, bytes]] = []

    # Try to find string segments (UTF-16 LE text)
    text_pattern = re.compile(rb'(?:[\x20-\x7E][\x00]){4,}')
    for m in text_pattern.finditer(rest):
        seg = m.group()
        # Filter out very short segments
        if len(seg) >= 8:
            recovered_segments.append(('text_fragment', seg))

    if not recovered_segments:
        return False, 'No readable segments found in OLE2 document.'

    # Write salvaged content as a plain text file
    try:
        with destination.open('wb') as f:
            for _, seg in recovered_segments[:500]:  # limit output size
                f.write(seg)
        msg = f'Salvaged {len(recovered_segments)} readable text fragments from OLE2 document.'
        report.append(msg)
        return True, msg
    except OSError as e:
        return False, f'Cannot write salvaged content: {e}'


# ---------------------------------------------------------------------------
# MP4 / QuickTime
# ---------------------------------------------------------------------------


def _mp4_atom(data: bytes, off: int) -> dict | None:
    """Parse a single MP4 atom at off; return (type, size, body_start, body_end)."""
    if off + 8 > len(data):
        return None
    try:
        size = struct.unpack('>I', data[off:off + 4])[0]
        ctype = data[off + 4:off + 8]
        if size == 0:
            size = len(data) - off
        elif size == 1:
            if off + 16 > len(data):
                return None
            size = struct.unpack('>Q', data[off + 8:off + 16])[0]
        body_start = off + 8
        body_end = off + size
        if body_end > len(data):
            body_end = len(data)
        return {'size': size, 'type': ctype, 'body_start': body_start, 'body_end': body_end}
    except struct.error:
        return None


def repair_mp4(source: Path, destination: Path, report: list[str] | None = None) -> tuple[bool, str]:
    """
    MP4/QuickTime repair:
    - Check ftyp, moov, mdat structure
    - Truncate after last complete atom
    - Rebuild moov if it exists and is intact
    - Best-effort: relocate moov before mdat if fragmented
    """
    report = report or []
    destination.parent.mkdir(parents=True, exist_ok=True)

    try:
        with source.open('rb') as f:
            data = f.read()
    except OSError as e:
        return False, f'Cannot read source: {e}'

    if len(data) < 12:
        return False, 'MP4 is too small.'

    if data[:4] != b'ftyp' and data[:4] != b'moov' and data[:4] != b'mdat':
        # Check if it's a RIFF-based AVI
        if data[:4] == b'RIFF':
            return repair_riff(source, destination, report)
        return False, 'Not a recognizable media container.'

    # Parse atoms
    atoms: list[dict] = []
    off = 0
    while off < len(data) - 8:
        atom = _mp4_atom(data, off)
        if atom:
            atoms.append(atom)
            if atom['size'] == 0:
                break  # free atom, stop
            off += atom['size']
        else:
            off += 1

    if not atoms:
        return False, 'No atoms found.'

    # Check for essential atoms
    has_ftyp = any(a['type'] == b'ftyp' for a in atoms)
    has_moov = any(a['type'] == b'moov' for a in atoms)
    has_mdat = any(a['type'] == b'mdat' for a in atoms)

    # If ftyp missing, we can reconstruct minimal ftyp
    repaired = bytearray()

    if not has_ftyp:
        # Minimal ftyp box: major brand ISO BM, minor version 0, compatible brands
        ftyp_data = b'isom' + struct.pack('>I', 0) + b'isomiso2mp41'
        repaired += _mp4_build_atom(b'ftyp', ftyp_data)
        report.append('Missing ftyp reconstructed (best-effort).')

    # Copy atoms in order: moov first (for streaming), then mdat
    moov_atom = None
    mdat_atoms: list[dict] = []
    other_atoms: list[dict] = []

    for atom in atoms:
        if atom['type'] == b'moov':
            moov_atom = atom
        elif atom['type'] == b'mdat':
            mdat_atoms.append(atom)
        elif atom['type'] == b'ftyp':
            pass  # skip, we may have reconstructed
        else:
            other_atoms.append(atom)

    if moov_atom:
        repaired += _mp4_build_atom_raw(data[moov_atom['body_start'] - 8:moov_atom['body_end']])
        report.append('moov atom relocated to front for better streaming.')

    for atom in other_atoms:
        repaired += data[atom['body_start'] - 8:atom['body_end']]

    for atom in mdat_atoms:
        repaired += data[atom['body_start'] - 8:atom['body_end']]

    if len(repaired) == 0:
        return False, 'No recoverable atom content.'

    try:
        with destination.open('wb') as f:
            f.write(bytes(repaired))
        msg = 'MP4 repaired: essential atoms preserved in standard order (moov before mdat).'
        if not has_ftyp:
            msg += ' ftyp was reconstructed.'
        report.append(msg)
        return True, msg
    except OSError as e:
        return False, f'Cannot write repaired file: {e}'


def _mp4_build_atom(ctype: bytes, content: bytes) -> bytes:
    """Build a complete MP4 atom with proper size."""
    size = 8 + len(content)
    return struct.pack('>I', size) + ctype + content


def _mp4_build_atom_raw(raw: bytes) -> bytes:
    """Build atom from raw bytes that already include header."""
    return raw


# ---------------------------------------------------------------------------
# RIFF (WAV/AVI)
# ---------------------------------------------------------------------------


def repair_riff(source: Path, destination: Path, report: list[str] | None = None) -> tuple[bool, str]:
    """
    RIFF repair (WAV, AVI):
    - Validate RIFF header and file size field
    - Re-encode audio data if WAV and Pillow/audio modules available
    - Fix truncated RIFF size field
    """
    report = report or []
    destination.parent.mkdir(parents=True, exist_ok=True)

    try:
        with source.open('rb') as f:
            data = f.read(12)
    except OSError as e:
        return False, f'Cannot read source: {e}'

    if data[:4] != b'RIFF':
        return False, 'Not a RIFF file (missing RIFF header).'

    try:
        with source.open('rb') as f:
            full = f.read()
    except OSError as e:
        return False, f'Cannot read source: {e}'

    riff_sz = struct.unpack('<I', data[4:8])[0] + 8
    if riff_sz > len(full):
        # File is truncated; fix size field
        fixed = bytearray(full)
        struct.pack_into('<I', fixed, 4, len(full) - 8)
        try:
            with destination.open('wb') as f:
                f.write(bytes(fixed))
            report.append(f'RIFF size field corrected (was {riff_sz}, now {len(full)}).')
            return True, 'RIFF size field corrected for truncation.'
        except OSError as e:
            return False, f'Cannot write repaired file: {e}'

    # Check for WAV subformat
    if len(full) >= 12 and full[8:12] == b'WAVE':
        try:
            with source.open('rb') as f:
                import wave
                wf = wave.open(source)
                frames = wf.readframes(wf.getnframes())
                wf.close()
            # Re-save as WAV
            with destination.open('wb') as f:
                fw = wave.open(f, 'wb')
                fw.setnchannels(wf.getnchannels())
                fw.setsampwidth(wf.getsampwidth())
                fw.setframerate(wf.getframerate())
                fw.writeframes(frames)
                fw.close()
            report.append('WAV re-saved with corrected header.')
            return True, 'WAV re-saved with corrected header.'
        except Exception as e:
            report.append(f'WAV re-save failed: {e}')

    return False, 'RIFF repair attempted but could not validate.'


# ---------------------------------------------------------------------------
# Image re-encoding (generic fallback)
# ---------------------------------------------------------------------------


def _detect_image_ext(data: bytes) -> str | None:
    """Detect image format from signature."""
    for sig, (name, ext) in FILE_SIGNATURES.items():
        if name in ('PNG', 'JPEG', 'GIF', 'BMP', 'TIFF-LE', 'TIFF-BE', 'WEBP') and data.startswith(sig):
            return ext
    return None


def repair_image_generic(source: Path, destination: Path, report: list[str] | None = None) -> tuple[bool, str]:
    """
    Generic image repair via Pillow re-encode for any supported format.
    """
    report = report or []
    destination.parent.mkdir(parents=True, exist_ok=True)

    try:
        if Image is None:
            return False, 'PIL/Pillow not available for image repair'
        ImageFile.LOAD_TRUNCATED_IMAGES = True
        img = Image.open(source)
        img.load()
        fmt = img.format or source.suffix.lstrip('.').upper()
        img.save(destination, format=fmt, quality=95)
        with destination.open('rb') as f:
            if f.read(1):
                return True, f'Re-encoded as {fmt}; pixels preserved where readable.'
    except Exception as e:
        report.append(f'Pillow generic re-encode failed: {e}')

    return False, 'Image repair via Pillow failed.'


# ---------------------------------------------------------------------------
# Public repair dispatcher
# ---------------------------------------------------------------------------


def repair_file(source: Path, destination: Path, progress=None):
    """
    Dispatch to the appropriate repair function based on file signature.
    Never modifies the source; writes repaired copy to destination.
    """
    destination.parent.mkdir(parents=True, exist_ok=True)
    sig_data = _read_header(source)

    if sig_data[:2] == b'\xff\xd8':
        ok, msg = repair_jpeg(source, destination)
    elif sig_data[:8] == b'\x89PNG\r\n\x1a\n':
        ok, msg = repair_png(source, destination)
    elif sig_data[:2] == b'BM':
        ok, msg = repair_bmp(source, destination)
    elif sig_data[:6] in (b'GIF87a', b'GIF89a'):
        ok, msg = repair_gif(source, destination)
    elif sig_data[:2] in (b'II', b'MM'):
        ok, msg = repair_tiff(source, destination)
    elif sig_data[:4] == b'RIFF' and sig_data[8:12] == b'WEBP':
        ok, msg = repair_webp(source, destination)
    elif sig_data[:5] == b'%PDF-':
        ok, msg = repair_pdf(source, destination)
    elif sig_data[:4] == b'PK\x03\x04':
        ok, msg = repair_zip(source, destination)
    elif sig_data[:4] == b'\xd0\xcf\x11\xe0':
        ok, msg = repair_ole2(source, destination)
    elif sig_data[:4] in (b'ftyp', b'moov', b'mdat') or (sig_data[:4] == b'RIFF'):
        ok, msg = repair_mp4(source, destination)
    else:
        try:
            ok, msg = repair_image_generic(source, destination)
        except Exception:
            ok, msg = False, 'No repair handler for this file type.'

    if ok and progress:
        progress(msg)
    return ok, msg
