"""Create only synthetic sample files, then show a duplicate-content report."""

from pathlib import Path
import tempfile

from duplicate_file_check.cli import main

with tempfile.TemporaryDirectory(prefix="duplicate-file-demo-") as temporary:
    root = Path(temporary).resolve()
    (root / "notes.txt").write_bytes(b"keep a backup\n")
    (root / "notes-copy.txt").write_bytes(b"keep a backup\n")
    (root / "different.txt").write_bytes(b"unique text\n")
    code = main([str(root)])
    if code != 1:
        raise SystemExit(f"Expected duplicate exit 1, got {code}")
