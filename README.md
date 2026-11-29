# RecoverKit

**RecoverKit** is a local Windows desktop front end for deleted-file recovery and safe file-integrity checks. It is designed around a conservative rule: **never write recovered data back to the source drive**.

> Recovery is not guaranteed. Deleted data may be permanently lost if it has been overwritten, TRIMmed, encrypted, or damaged. If the drive is physically failing or contains irreplaceable data, stop using it and consider a professional recovery service.

## Features

- Windows desktop UI built with PySide6.
- Drives are enumerated locally; choose a source volume and a separate destination folder.
- Launches Microsoft's **Windows File Recovery** (`winfr`) with Regular or Extensive mode and filename/type filters.
- Streams recovery output into the app.
- Non-destructive integrity checks for common image files, ZIP/Office Open XML archives, and basic PDF structure.
- Best-effort image re-encoding and ZIP/Office archive salvage to a new output file. Original files are not modified.

## Recovery engine

RecoverKit does not implement its own NTFS/FAT/exFAT raw-disk recovery engine. It invokes Microsoft's Windows File Recovery utility. Install **Windows File Recovery** from the Microsoft Store before using the recovery tab. `winfr.exe` must be available on PATH (or discoverable by Windows).

The Windows File Recovery command syntax and supported modes are controlled by Microsoft and can change. Run RecoverKit on a supported Windows version, and approve elevation if Windows requests it.

## Run from source

1. Install Python 3.10 or newer on Windows.
2. Install Windows File Recovery from Microsoft Store.
3. Open PowerShell in this repository.

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e .
recoverkit
```

## Build a standalone EXE

```powershell
.\.venv\Scripts\Activate.ps1
pip install pyinstaller
pyinstaller --noconfirm --clean --windowed --name RecoverKit --collect-all PySide6 --collect-all PIL src\recoverkit\main.py
```

The executable will be in `dist\RecoverKit\` (one-folder build). Windows File Recovery remains a separate Microsoft installation.

## Safety workflow

1. Stop saving, downloading, installing, or copying files to the affected volume immediately.
2. If possible, disconnect the affected drive until ready to recover.
3. Connect a different physical drive with enough free space.
4. Select the affected source volume and the separate destination volume in RecoverKit.
5. Start with Regular mode for recently deleted files on a healthy NTFS volume. Try Extensive mode if appropriate.
6. Review recovered output; file names do not guarantee file contents are intact.

**Important:** Do not run CHKDSK with `/f` or `/r` on a volume you are trying to undelete before recovery. Filesystem repairs can alter metadata and reduce recovery chances. For a physically failing drive, image it first using appropriate forensic tooling rather than repeatedly scanning it.

## Repair limitations

- Image repair decodes and re-encodes what remains readable. It cannot reconstruct missing pixels.
- ZIP/Office salvage copies readable members into a new archive. It cannot recreate missing/corrupt members, and a repaired container may still not open in the target application.
- PDF checking is intentionally basic; there is no PDF reconstruction engine here.
- Unknown file types are not modified automatically.
- Always keep the original and work on copies.

## Security & privacy

All file selection, checks, and recovery orchestration happen locally. RecoverKit does not upload files or telemetry. It does not contain a cloud account or analytics SDK.

## Current scope / roadmap

This is an MVP. Planned improvements include a proper scan-results browser, recovery queue, hash verification, disk-image workflow, signed installer, and expanded format-specific diagnostics.

## License

MIT. See [LICENSE](LICENSE).
