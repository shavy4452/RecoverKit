from pathlib import Path
import zipfile

from recoverkit.repair import inspect_file, repair_file


def test_zip_integrity_and_salvage(tmp_path: Path):
    source = tmp_path / "sample.zip"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("hello.txt", "RecoverKit")
    ok, message = inspect_file(source)
    assert ok, message
    destination = tmp_path / "sample_repaired.zip"
    ok, message = repair_file(source, destination)
    assert ok, message
    with zipfile.ZipFile(destination) as archive:
        assert archive.read("hello.txt") == b"RecoverKit"
