from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


def find_winfr() -> str | None:
    return shutil.which("winfr.exe") or shutil.which("winfr")


def build_command(source_drive: str, destination: Path, mode: str, patterns: list[str]) -> list[str]:
    exe = find_winfr()
    if not exe:
        raise FileNotFoundError("Windows File Recovery (winfr.exe) was not found. Install 'Windows File Recovery' from Microsoft Store.")
    source = source_drive.rstrip("\\/")
    destination_drive = destination.drive
    if not destination_drive:
        raise ValueError("Choose a destination folder on a mounted drive (for example, E:\\Recovered).")
    command = [exe, source, destination_drive, "/regular" if mode == "Regular" else "/extensive"]
    for pattern in patterns:
        command.extend(["/n", pattern])
    return command


def run_recovery(source_drive: str, destination: Path, mode: str, patterns: list[str]) -> subprocess.Popen:
    if len(source_drive) < 2 or source_drive[1] != ":":
        raise ValueError("Choose a valid drive such as C:")
    destination = destination.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    if destination.drive and destination.drive.casefold() == source_drive[:2].casefold():
        raise ValueError("Recovery destination must be on a different drive from the source.")
    command = build_command(source_drive, destination, mode, patterns)
    return subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
