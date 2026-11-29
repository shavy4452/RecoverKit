# RecoverKit

**RecoverKit** is a local Windows desktop app for deleted-file recovery and file-integrity checks. It follows a conservative rule: recovered data must never be written to the source drive.

> Recovery is not guaranteed. Overwritten data, SSD TRIM, encryption, filesystem damage, or physical drive failure can make files unrecoverable. Stop using a drive containing deleted data. For a physically failing or irreplaceable disk, consider professional recovery.

## Current features

- PySide6 Windows desktop interface.
- Uses Microsoft's Windows File Recovery (winfr) for deleted-file recovery.
- Regular and Extensive recovery modes with filename filters.
- Integrity checks for common images, ZIP/Office Open XML archives, and basic PDF structure.
- Best-effort image re-encoding and readable-member ZIP/Office archive salvage to a separate output file.
- Local processing; no file uploads or telemetry.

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
pyinstaller --noconfirm --clean --onefile --windowed --name RecoverKit --collect-all PySide6 --collect-all PIL run_recoverkit.py
```

The standalone executable is written to dist\\RecoverKit.exe.

## Safe recovery workflow

1. Stop saving, downloading, installing, or copying files to the affected volume.
2. Select the affected source volume.
3. Choose a destination on a different physical drive.
4. Try Regular mode first for recently deleted files on a healthy NTFS volume; use Extensive when appropriate.
5. Review recovered files. A recovered filename does not guarantee the file contents are intact.

Do not run CHKDSK with /f or /r before attempting undelete recovery. Filesystem repairs can change metadata and reduce recovery chances.

## Repair limitations

RecoverKit is currently an MVP, not an advanced forensic reconstruction suite.

- Image repair re-decodes and re-encodes readable content; it cannot recreate missing pixels.
- ZIP/Office salvage copies readable archive members; missing or corrupt members cannot be reconstructed.
- PDF support is a basic structural check only; there is no PDF reconstruction engine.
- It does not currently repair video containers, databases, arbitrary binaries, or severely damaged Office/PDF files.
- Always preserve the original and repair a copy.

## Roadmap

- Rich scan-results browser and file previews.
- Recovery queue, progress tracking, and hash verification.
- Disk-image-based recovery workflow.
- Expanded format-specific repair modules and validation tests.
- Signed installer and release automation.

## License

MIT. See LICENSE.
