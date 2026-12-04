"""Build the self-contained bridge XPI from an explicit two-file allowlist."""
import hashlib
from pathlib import Path
import zipfile

folder = Path(__file__).resolve().parent
target = folder / "literature-notes-bridge-1.0.0.xpi"
with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
    for name in ("manifest.json", "bootstrap.js"):
        archive.write(folder / name, name)
digest = hashlib.sha256(target.read_bytes()).hexdigest()
(folder / "SHA256SUMS.txt").write_text(digest + "  " + target.name + "\n", encoding="utf-8")
print(target)
