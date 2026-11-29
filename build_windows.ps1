$ErrorActionPreference = 'Stop'
py -3 -m venv .venv
& .\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e . pyinstaller
pyinstaller --noconfirm --clean --windowed --name RecoverKit --collect-all PySide6 --collect-all PIL run_recoverkit.py
Write-Host "Build complete: dist\RecoverKit\RecoverKit.exe"
