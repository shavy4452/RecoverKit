from __future__ import annotations

import struct
import hashlib
from pathlib import Path
from typing import BinaryIO

SECTOR_SIZE = 512
CLUSTER_SIZE_DEFAULT = 4096

FILE_SIGNATURES: dict[bytes, tuple[str, str]] = {
    b'\x89PNG\r\n\x1a\n': ('PNG', '.png'),
    b'\xff\xd8\xff': ('JPEG', '.jpg'),
    b'GIF87a': ('GIF', '.gif'),
    b'GIF89a': ('GIF', '.gif'),
    b'BM': ('BMP', '.bmp'),
    b'II*\x00': ('TIFF-LE', '.tiff'),
    b'MM\x00*': ('TIFF-BE', '.tiff'),
    b'WEBP': ('WEBP', '.webp'),
    b'PK\x03\x04': ('ZIP/Office', '.zip'),
    b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1': ('OLE2', '.doc'),
    b'%PDF-': ('PDF', '.pdf'),
    b'\x00\x00\x00\x1cftyp': ('MP4', '.mp4'),
    b'ID3': ('MP3-ID3', '.mp3'),
    b'\xff\xfb': ('MP3-sync', '.mp3'),
    b'\xff\xf3': ('MP3-sync', '.mp3'),
    b'RIFF': ('RIFF', '.wav'),
    b'\x00\x01\x00\x00': ('TrueType', '.ttf'),
    b'<!DOCTYPE': ('HTML', '.html'),
    b'<html': ('HTML', '.html'),
}


def read_sector(handle: BinaryIO, idx: int, size: int = SECTOR_SIZE) -> bytes:
    handle.seek(idx * size)
    return handle.read(size)


def read_cluster(handle: BinaryIO, idx: int, size: int = CLUSTER_SIZE_DEFAULT) -> bytes:
    handle.seek(idx * size)
    return handle.read(size)


def find_all(data: bytes, sigs: dict[bytes, tuple[str, str]] | None = None) -> list[tuple[int, str, str]]:
    if sigs is None:
        sigs = FILE_SIGNATURES
    out: list[tuple[int, str, str]] = []
    seen: set[tuple[int, str]] = set()
    for sig, (name, ext) in sorted(sigs.items(), key=lambda x: len(x[0]), reverse=True):
        o = 0
        while True:
            o = data.find(sig, o)
            if o == -1:
                break
            k = (o, name)
            if k not in seen:
                seen.add(k)
                out.append((o, name, ext))
            o += 1
    out.sort(key=lambda x: x[0])
    return out


def find_live(data: bytes) -> dict[str, int]:
    """Count occurrences of each file signature in data."""
    counts: dict[str, int] = {}
    for sig, (name, _) in FILE_SIGNATURES.items():
        n = 0
        p = 0
        while True:
            p = data.find(sig, p)
            if p == -1:
                break
            n += 1
            p += 1
        if n:
            counts[name] = n
    return counts


def hash_bytes(data: bytes, algo: str = 'sha256') -> str:
    return hashlib.new(algo, data).hexdigest()


def hash_file(path: Path, algo: str = 'sha256', chunk: int = 65536) -> str:
    h = hashlib.new(algo)
    with path.open('rb') as f:
        while c := f.read(chunk):
            h.update(c)
    return h.hexdigest()


def sector_empty(data: bytes, thresh: float = 0.95) -> bool:
    if not data:
        return True
    empty = sum(1 for b in data if b in (0x00, 0xFF))
    return (empty / len(data)) > thresh


def sector_map(handle: BinaryIO, total: int, size: int = SECTOR_SIZE) -> list[tuple[int, bool]]:
    return [(i, not sector_empty(read_sector(handle, i, size))) for i in range(total)]


def _file_end(data: bytes, start: int, sig: bytes = '') -> int | None:
    'Format-aware end: PNG IEND, JPEG EOI, GIF 0x3B, BMP/RIFF size, ZIP EOCD, PDF EOF, MP4 atoms.'
    end = len(data)
    is_png = data[max(0, start - 8):start] == b'\x89PNG\r\n\x1a\n'
    is_jpeg = data[max(0, start - 3):start] == b'\xff\xd8\xff'
    is_gif = data[max(0, start - 6):start].startswith(b'GIF8')
    is_bmp = data[max(0, start - 2):start] == b'BM'
    is_riff = data[max(0, start - 4):start] == b'RIFF'
    is_mp4 = data[max(0, start - 8):start] == b'\x00\x00\x00\x1cftyp'
    if sig and sig == b'\x89PNG\r\n\x1a\n': is_png = True
    if sig and sig == b'\xff\xd8\xff': is_jpeg = True
    if sig and sig == b'BM': is_bmp = True
    if sig and sig == b'RIFF': is_riff = True
    # PNG IEND
    if is_png:
        i = data.find(b'IEND\xae\x42\x60\x82', start)
        if i != -1:
            return i + 12
    # JPEG EOI
    elif is_jpeg:
        i = data.find(b'\xff\xd9', start)
        if i != -1:
            return i + 2
    # GIF trailer
    elif is_gif:
        i = data.find(b'\x3b', start)
        if i != -1:
            return i + 1
    # BMP size
    elif is_bmp:
        try:
            fsz = struct.unpack('<I', data[start:start + 4])[0]
            if fsz > 12 and start + fsz <= len(data):
                return start + fsz
        except struct.error:
            pass
    # RIFF size
    elif is_riff:
        try:
            fsz = struct.unpack('<I', data[start:start + 4])[0]
            if fsz > 4 and start + 4 + fsz <= len(data):
                return start + 4 + fsz
        except struct.error:
            pass
    # ZIP EOCD
    eocd = data.rfind(b'PK\x05\x06', start)
    if eocd != -1 and eocd + 22 <= len(data):
        cl = struct.unpack('<H', data[eocd + 20:eocd + 22])[0]
        t = eocd + 22 + cl
        if t <= len(data) and t < end:
            end = t
    # PDF %%EOF
    eof = data.find(b'%%EOF', start)
    if eof != -1 and eof + 5 <= len(data) and eof + 5 < end:
        end = eof + 5
    # MP4 atoms
    if is_mp4:
        p = start
        while p + 8 <= len(data):
            try:
                sz = struct.unpack('>I', data[p:p + 4])[0]
                if sz == 0:
                    break
                if sz == 1 and p + 16 <= len(data):
                    sz = struct.unpack('>Q', data[p + 8:p + 16])[0]
                p += sz
                if p >= len(data):
                    break
            except struct.error:
                break
        if p < end:
            end = p
    return end if end < len(data) else None


def _sig_or_gap(data: bytes, start: int, sigs: dict[bytes, tuple[str, str]] | None = None, gap: int = 4096) -> int:
    if sigs is None:
        sigs = FILE_SIGNATURES
    earliest = len(data)
    for sig in sigs:
        p = data.find(sig, start)
        if p != -1 and p < earliest:
            earliest = p
    i = start
    while i < len(data) and i < start + gap * 4:
        e = min(i + SECTOR_SIZE, len(data))
        if sector_empty(data[i:e]):
            j = e
            while j < len(data) and j < i + gap * 4 and sector_empty(data[j:min(j + SECTOR_SIZE, len(data))]):
                j += SECTOR_SIZE
            if j - i >= gap:
                return i
        i += SECTOR_SIZE
    return min(earliest, len(data))


def carve(data: bytes, sigs: dict[bytes, tuple[str, str]] | None = None, min_sz: int = 1024, gap: int = 4096) -> list[dict]:
    if sigs is None:
        sigs = FILE_SIGNATURES
    parts: list[dict] = []
    seen: set[tuple[int, str]] = set()
    # Sort by signature length descending so longer/specific sigs win
    for sig, (name, ext) in sorted(sigs.items(), key=lambda x: (len(x[0]), x[0]), reverse=True):
        o = 0
        while True:
            o = data.find(sig, o)
            if o == -1:
                break
            k = (o, name)
            if k in seen:
                o += 1
                continue
            seen.add(k)
            e = _file_end(data, o + len(sig), sig)
            if e is None:
                e = _sig_or_gap(data, o + len(sig), sigs, gap)
            sz = (e or len(data)) - o
            if sz >= min_sz:
                parts.append({'offset': o, 'signature_offset': o, 'name': name, 'extension': ext,
                              'size_estimate': sz, 'end_offset': e, 'signature': sig})
            o += 1
    parts.sort(key=lambda x: x['offset'])
    # Remove nested/overlapping detections - keep the one with highest priority sig
    final: list[dict] = []
    for p in parts:
        p_end = p.get('end_offset') or p['offset'] + p['size_estimate']
        # Check if this is nested inside another detection
        nested = False
        for c in final:
            c_end = c.get('end_offset') or c['offset'] + c['size_estimate']
            if c['offset'] <= p['offset'] and p['offset'] < c_end:
                # p is nested in c - keep the one with longer signature (more specific)
                if len(p['signature']) <= len(c['signature']):
                    nested = True
                    break
                else:
                    # Replace c with p (more specific)
                    final.remove(c)
        if not nested:
            final.append(p)
    return final


def parse_fat(data: bytes) -> dict | None:
    'Parse FAT boot sector -> bytes_per_sector, sectors_per_cluster, fats, sectors_per_fat, fat_type, offsets.'
    if len(data) < 512 or data[0x510:0x512] != b'\x55\xaa':
        return None
    try:
        bps = struct.unpack('<H', data[0x0B:0x0D])[0]
        spc = data[0x0D]
        res = struct.unpack('<H', data[0x0E:0x10])[0]
        fats = data[0x10]
        sbf = struct.unpack('<I', data[0x16:0x1A])[0]
        root = struct.unpack('<H', data[0x11:0x13])[0]
        tss = struct.unpack('<H', data[0x13:0x15])[0]
        ts = struct.unpack('<I', data[0x20:0x24])[0] if data[0x15] == 0 else tss
        ftype = 'FAT12' if sbf < 0xFF0 else ('FAT16' if sbf < 0xFFFFFF0 else 'FAT32')
        return {'bytes_per_sector': bps, 'sectors_per_cluster': spc, 'reserved_sectors': res,
                'number_of_fats': fats, 'sectors_per_fat': sbf, 'root_entries': root,
                'total_sectors': ts, 'fat_type': ftype, 'fat_offset': res * bps,
                'fat_size': sbf * bps, 'root_dir_offset': (res + fats * sbf) * bps,
                'root_dir_size': ((root * 32) // bps) * bps,
                'data_offset': (res + fats * sbf + (root * 32) // bps) * bps}
    except (struct.error, IndexError):
        return None


def parse_ntfs_boot(data: bytes) -> dict | None:
    'Parse NTFS boot sector -> cluster_size, mft_offset_bytes, volume_size_bytes, bytes_per_sector.'
    if len(data) < 512 or data[3:11] != b'NTFS\x00\x00\x00':
        return None
    try:
        bps = struct.unpack('<H', data[11:13])[0]
        spc = data[13]
        res = struct.unpack('<H', data[14:16])[0]
        ts = struct.unpack('<Q', data[40:48])[0]
        mft_cl = struct.unpack('<Q', data[48:56])[0]
        mft_off = mft_cl * bps * spc
        mirr_cl = struct.unpack('<Q', data[56:64])[0]
        smft = data[64] or 1024
        sper = data[65] or 4096
        return {'bytes_per_sector': bps, 'sectors_per_cluster': spc, 'cluster_size': bps * spc,
                'reserved_sectors': res, 'total_sectors': ts, 'volume_size_bytes': ts * bps,
                'mft_offset_bytes': mft_off, 'mft_mirror_offset_bytes': mirr_cl * bps * spc,
                'size_per_mft_record': smft, 'size_per_attr_record': sper, 'boot_sector_offset': 0}
    except (struct.error, IndexError):
        return None


def mft_entry(data: bytes, off: int) -> dict | None:
    'Parse one NTFS MFT FILE record at off -> in_use, deleted, filename, size, sequence, lsn, attributes.'
    if off + 1024 > len(data):
        return None
    e = data[off:off + 1024]
    if len(e) < 48 or e[0:4] != b'FILE':
        return None
    try:
        flags = e[0x12]
        seq = struct.unpack('<H', e[0x3E:0x40])[0]
        lsn = struct.unpack('<Q', e[0x40:0x48])[0]
        in_use = bool(flags & 0x01)
        ac = struct.unpack('<H', e[0x16:0x18])[0] or struct.unpack('<H', e[0x1C:0x1E])[0]
        fa = struct.unpack('<H', e[0x14:0x16])[0] or struct.unpack('<H', e[0x1A:0x1C])[0]
        attrs: list[dict] = []
        p = fa
        while p < 1024 - 8 and p + 8 <= len(e):
            at = struct.unpack('<I', e[p:p + 4])[0]
            al = struct.unpack('<I', e[p + 4:p + 8])[0]
            nl = e[p + 8]
            noff = struct.unpack('<H', e[p + 10:p + 12])[0]
            if al == 0 or p + al > 1024:
                break
            co = p + 16 + nl * 2
            if at == 0x10:
                created = struct.unpack('<q', e[co:co + 8])[0]
                modified = struct.unpack('<q', e[co + 8:co + 16])[0]
                attrs.append({'type': 'STANDARD_INFO', 'created': created, 'modified': modified})
            elif at == 0x30:
                nlen = struct.unpack('<H', e[co + 0x38:co + 0x3A])[0]
                plsn = struct.unpack('<q', e[co:co + 8])[0]
                nb = e[co + 0x40:co + 0x40 + nlen * 2]
                try:
                    name = nb.decode('utf-16-le', errors='replace')
                except Exception:
                    name = '?'
                attrs.append({'type': 'FILE_NAME', 'name': name, 'parent_lsn': plsn})
            elif at == 0x80:
                nr = bool(e[co - 1] & 0x80)
                if not nr:
                    cl = struct.unpack('<H', e[co + 4:co + 6])[0]
                    if cl:
                        content = e[co + 8:co + 8 + cl]
                        attrs.append({'type': 'DATA', 'resident': True, 'size': cl, 'content': content})
                else:
                    rl = e[co + 12:]
                    r = 0
                    runs: list[tuple[int, int]] = []
                    while r < len(rl):
                        hd = rl[r]
                        if hd == 0:
                            break
                        lb = (hd & 0x0F) + 1
                        ob = ((hd >> 4) & 0x0F) + 1
                        r += 1
                        if r + lb + ob > len(rl):
                            break
                        rlen = int.from_bytes(rl[r:r + lb], 'little')
                        r += lb
                        rlcn = int.from_bytes(rl[r:r + ob], 'little', signed=True)
                        r += ob
                        runs.append((rlen, rlcn))
                    attrs.append({'type': 'DATA', 'resident': False, 'runs': runs})
            elif at in (0x90, 0x91, 0xA0, 0xB0, 0x100, 0x101, 0x102, 0x103, 0x104, 0x105):
                attrs.append({'type': f'ATTR_{at:02X}'})
            p += al
            if al % 8:
                p += 8 - (al % 8)
        name = None
        size = 0
        for a in attrs:
            if a.get('type') == 'FILE_NAME' and name is None:
                name = a.get('name')
            if a.get('type') == 'DATA' and 'size' in a:
                size = a['size']
            elif a.get('type') == 'DATA' and 'runs' in a:
                size = sum(r[0] for r in a['runs'])
        return {'in_use': in_use, 'deleted': not in_use, 'filename': name, 'size': size,
                'sequence': seq, 'lsn': lsn, 'attributes': attrs}
    except (struct.error, IndexError, Exception):
        return None


def mft_deleted(data: bytes) -> list[dict]:
    'Scan data for deleted MFT FILE records.'
    out: list[dict] = []
    off = 0
    while off + 1024 <= len(data):
        if data[off:off + 4] == b'FILE':
            rec = mft_entry(data, off)
            if rec and rec['deleted']:
                out.append(rec)
        off += 1
    return out
