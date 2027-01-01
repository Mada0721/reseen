"""Package only runtime extension files and checksum the Windows release locally."""
import hashlib
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
EXT = ROOT / "browser-extension"
OUT = ROOT / "ui" / "dist"
FILES = (
    "background.js", "capture-policy.js", "content.js", "extract.js",
    "glimpses.js", "i18n.js", "icon16.png", "icon48.png", "icon128.png",
    "manifest.json", "popup.html", "popup.js", "regions.js",
)


def main():
    desktop = json.loads((ROOT / "ui" / "package.json").read_text(encoding="utf-8"))
    manifest = json.loads((EXT / "manifest.json").read_text(encoding="utf-8"))
    installer = OUT / f"Reseen-Setup-{desktop['version']}.exe"
    if not installer.is_file():
        raise SystemExit("Run build.bat first")
    archive = OUT / f"Reseen-extension-{manifest['version']}.zip"
    with ZipFile(archive, "w") as bundle:
        for name in (*FILES, "LICENSE"):
            path = (ROOT if name == "LICENSE" else EXT) / name
            bundle.writestr(ZipInfo(name), path.read_bytes(), compress_type=ZIP_DEFLATED)
    with ZipFile(archive) as check:
        if check.testzip() or set(check.namelist()) != {*FILES, "LICENSE"}:
            raise RuntimeError("Archive verification failed")
    lines = []
    for path in (installer, archive):
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        lines.append(f"{digest}  {path.name}\n")
    (OUT / "SHA256SUMS.txt").write_bytes("".join(lines).encode("utf-8"))
    print("".join(lines), end="")


if __name__ == "__main__":
    main()
