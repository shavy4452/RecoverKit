# RecoverKit

**RecoverKit v2** is an advanced Windows desktop tool for deleted-file recovery, raw sector carving, filesystem forensics, and multi-format file damage repair. It follows a conservative rule: recovered data must never be written to the source drive.

> Recovery is not guaranteed. Overwritten data, SSD TRIM, encryption, filesystem damage, or physical drive failure can make files unrecoverable. Stop using a drive containing deleted data. For a physically failing or irreplaceable disk, consider professional recovery.

## New in v2

- **Raw sector carving**: Scans raw disk sectors for file signatures (PNG, JPEG, GIF, BMP, TIFF, WEBP, ZIP/Office, PDF, MP4, WAV, OLE2, MP3, TrueType, HTML) and recovers files without filesystem metadata.
- **NTFS MFT parsing**: Scans the Master File Table for deleted file records, recovering filenames, sizes, and attributes.
- **FAT boot sector parsing**: Reads FAT12/16/32 boot sectors for partition layout analysis.
- **File signature database**: 20+ file format signatures for carving and identification.
- **Advanced file repair module**: Format-aware repair for JPEG (EOI reconstruction, re-encode), PNG (chunk repair, CRC fix, IEND append), BMP header normalization, GIF truncation fix, TIFF re-encode, WEBP re-encode, PDF header/EOF normalization and stream trimming, ZIP/Office member salvage with CRC repair, OLE2 text fragment salvage, MP4 atom reordering and ftyp reconstruction, RIFF/WAV header fix.
- **Hash verification**: SHA-256 and MD5 hash computation for recovered files.
- **Sector map analysis**: Detect live vs empty sectors on a volume.
- **Enhanced integrity checks**: Detailed format inspection with dimensions, member counts, object/stream counts, and structural warnings.
- **Recovered-file browser** with live search, file-category filters, sortable results, refresh, and open-folder actions.
- **Multi-format preview** for images, PDF, common video/audio formats, text/code, DOCX, PPTX, XLSX, and ZIP/TAR archive listings.
- **File inspection views** with metadata, size, timestamps, MIME guess, and a 4 KiB hex view for unsupported or damaged formats.
- **Preview-first workflow**: select a recovered result to inspect it before opening it externally; the repair tab also offers a standalone preview window.
- **Local processing**; no file uploads or telemetry.

## Download the standalone Windows app

Every push to main triggers a GitHub Actions Windows build and test run.

1. Open the repository's Actions tab.
2. Select the latest successful Build RecoverKit for Windows run.
3. Under Artifacts, download RecoverKit-Windows-x64.
4. Extract the ZIP and run RecoverKit.exe.

Pushing a version tag such as v0.1.1 also creates a GitHub Release with the standalone EXE attached.

**Note:** Windows File Recovery is a separate Microsoft component and must be installed from the Microsoft Store. Packaging RecoverKit as one EXE does not bundle Microsoft's recovery engine.

## Run from source

Requires Python 3.10+ and Windows File Recovery.

```powershell
py -3 -m venv .venv
.\\.venv\\Scripts\\Activate.ps1
python -m pip install --upgrade pip
pip install -e .
python run_recoverkit.py
```

## Build locally

```powershell
pip install pyinstaller
pyinstaller --noconfirm --clean --onefile --windowed --name RecoverKit --collect-all PySide6 --collect-all PIL --collect-all openpyxl --hidden-import PySide6.QtPdf --hidden-import PySide6.QtPdfWidgets --hidden-import PySide6.QtMultimedia --hidden-import PySide6.QtMultimediaWidgets run_recoverkit.py
```

The standalone executable is written to dist\\RecoverKit.exe.

## Safe recovery workflow

1. Stop saving, downloading, installing, or copying files to the affected volume.
2. Select the affected source volume.
3. Choose a destination on a different physical drive.
4. For winfr modes: try Regular first for recently deleted files on healthy NTFS; use Extensive for deeper scans.
5. For raw sector carving, select "Raw sector carve" and choose a disk image (.img, .dd, .raw or .bin). The GUI does not currently open physical drives directly in this mode.
6. Use the Recovered files browser to search/filter results and preview them before opening them externally. A recovered filename or successful preview does not guarantee complete file integrity.

## Raw sector carving

Raw sector carving bypasses the filesystem and scans for file signatures directly in the data. This is useful when:
- The filesystem metadata is destroyed or corrupted
- You're working with a disk image or forensic image
- winfr is not available or cannot access the volume
- You need to recover files from unallocated space

**Current GUI scope:** raw carving reads disk-image files only; direct physical-drive raw access is not implemented. Store the image on a separate device and scan the image rather than the original media.

## NTFS MFT recovery

The tool can parse NTFS Master File Table entries to find deleted files. Deleted files are identified by the in-use flag being cleared. Recover filenames, sizes, and attributes from MFT records.

## Advanced repair capabilities

### JPEG repair
- Re-encodes readable pixels via Pillow when possible
- Reconstructs missing EOI (End of Image) marker if scan data is present
- Drops truncated trailing garbage and re-saves
- Preserves APP segments (EXIF, thumbnails) where possible

### PNG repair
- Re-encodes readable pixels via Pillow
- Reconstructs missing IEND chunk
- Truncates at last valid chunk boundary before garbage
- Recalculates CRCs for damaged chunks that can be read
- Handles duplicate IHDR chunks

### BMP repair
- Verifies header size fields match
- Re-encodes readable pixels via Pillow
- Normalizes file size and data offset header fields

### GIF repair
- Ensures GIF87a/GIF89a header is intact
- Truncates after last logical block terminator (0x3B)
- Re-encodes via Pillow if possible

### TIFF/WEBP repair
- Detects endianness from header
- Re-encodes via Pillow

### PDF repair
- Ensures %PDF-header and %%EOF marker exist
- Removes truncated stream content
- Appends %%EOF as best-effort when missing
- Trims trailing garbage (0xFF/0x00)
- Does NOT reconstruct missing objects or streams

### ZIP/Office archive repair
- Salvages readable members (copy data, fix CRC if possible)
- Reconstructs missing central directory entries for readable members
- Attempts to recover truncated member data
- Preserves file names where available
- Uses standard zipfile for intact archives; manual parsing for damaged ones

### OLE2 (legacy Office) repair
- Recovers readable stream segments via binary search for UTF-16 text patterns
- Salvages text fragments to a plain output file
- Limited by OLE2 specification complexity

### MP4/QuickTime repair
- Checks ftyp, moov, mdat structure
- Truncates after last complete atom
- Relocates moov before mdat for better streaming
- Reconstructs minimal ftyp if missing

### RIFF (WAV/AVI) repair
- Validates RIFF header and file size field
- Fixes truncated size field
- Re-saves WAV with corrected header via Python wave module

### Generic image repair
- Falls back to Pillow re-encode for any supported image format
- Preserves pixels where readable

## Multi-format preview

The recovery results browser previews common formats locally:

- Images: PNG, JPEG, BMP, GIF, TIFF, WEBP and ICO.
- PDF: embedded Qt PDF viewer with multi-page scrolling and fit-to-width.
- Video/audio: Qt Multimedia playback for common containers and codecs supported by the installed Qt/Windows media backend.
- Text/code: TXT, CSV/TSV, JSON, XML, HTML-as-text, Markdown, logs and common source/config files (preview capped at 2 MiB).
- Office Open XML: DOCX and PPTX text extraction, plus XLSX sheet previews (limited rows per sheet).
- Archives: ZIP/TAR-family entry listings; archive contents are not extracted during preview.
- Other/binary formats: metadata and a first-4-KiB hexadecimal view.

Preview support is best-effort. Video codec availability varies by Windows installation and some corrupted files will not render. Previewing never modifies the source. HTML is displayed as text rather than executed. Archive browsing lists entries without extracting them.

## Hash verification

All recovered and repaired files can be verified with SHA-256 hashes. Hashes are displayed in the activity log after each operation.

## File signature database

RecoverKit recognizes 20+ file formats by signature for carving and identification: PNG, JPEG, GIF87a/GIF89a, BMP, TIFF (LE/BE), WEBP, ZIP/Office, OLE2, PDF, MP4, MP3 (ID3/sync), RIFF/WAV/AVI, TrueType font, HTML.

## Limitations

- Recovery is not guaranteed. Overwritten data, SSD TRIM, encryption, filesystem damage, or physical drive failure can make files unrecoverable.
- Raw sector carving in the current GUI is limited to disk-image files; direct physical-drive access is not implemented.
- PDF repair does not reconstruct missing objects or streams.
- OLE2 repair salvages text fragments only; full document reconstruction is not possible.
- Video repair is limited to MP4 atom reordering and ftyp reconstruction; content repair is not possible.
- Always preserve the original and repair a copy.
- Image repair re-encodes readable pixels; missing/corrupted pixel data cannot be reconstructed.

## License

MIT. See LICENSE.

## Credits

Built on Microsoft Windows File Recovery (winfr) for deleted-file recovery, and Pillow for image processing. Raw sector carving, MFT parsing, FAT parsing, and file repair are implemented natively in Python.
