"""Gathers the licence texts of every Python library found in the packaged programs.

Run by build.bat once the programs are built. It fails when a library comes without a text,
because their authors ask for it to travel with the application.
"""
import importlib.metadata as metadata
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "licenses" / "python-libraries.txt"
PROGRAMS = ("reseen-daemon", "reseen-mcp", "reseen-cli")
TEXT = re.compile(r"licen[cs]e|copying|notice|authors", re.I)
APACHE = ROOT / "licenses" / "pypdfium2" / "LICENSES" / "Apache-2.0.txt"
RULE = "=" * 78


def packaged_modules() -> set:
    from PyInstaller.archive.readers import CArchiveReader
    found = set()
    for program in PROGRAMS:
        archive = CArchiveReader(str(ROOT / "dist" / f"{program}.exe"))
        found |= {name.split(".")[0] for name in archive.open_embedded_archive("PYZ.pyz").toc}
        found |= {re.split(r"[\\/.]", name)[0] for name in archive.toc}
    return found - {"", "__pycache__"}


def libraries(modules: set) -> list:
    found = {}
    for library in metadata.distributions():
        own = {file.parts[0].split(".")[0] for file in library.files or []
               if file.suffix in (".py", ".pyd") and not file.parts[0].endswith(".dist-info")}
        if own & modules:
            found[library.metadata["Name"]] = library
    return sorted(found.values(), key=lambda library: library.metadata["Name"].lower())


def texts(library) -> list:
    files = [file for file in library.files or [] if TEXT.search("/".join(file.parts[1:])) and file.suffix.lower() in ("", ".txt", ".md", ".rst", ".bsd", ".apache")]
    found = [Path(library.locate_file(file)).read_text(encoding="utf-8", errors="replace").strip() for file in files]
    stated = " ".join([library.metadata.get("License") or "", *(library.metadata.get_all("Classifier") or [])])
    if not found and "Apache" in stated:
        found = [APACHE.read_text(encoding="utf-8").strip()]
    return list(dict.fromkeys(text for text in found if text))


def main() -> int:
    parts, missing = [], []
    for library in libraries(packaged_modules()):
        name = f"{library.metadata['Name']} {library.version}"
        if library.metadata["Name"].lower() == "pypdfium2":
            parts.append(f"{RULE}\n{name}\n{RULE}\n\nSee the folder pypdfium2.")
        elif found := texts(library):
            parts.append(f"{RULE}\n{name}\n{RULE}\n\n" + "\n\n---\n\n".join(found))
        else:
            missing.append(name)
    python = Path(sys.base_prefix) / "LICENSE.txt"
    if python.is_file():
        parts.insert(0, f"{RULE}\nPython {sys.version.split()[0]}\n{RULE}\n\n" + python.read_text(encoding="utf-8", errors="replace").strip())
    else:
        missing.append("Python itself")
    if missing:
        print("No licence text for: " + ", ".join(missing), file=sys.stderr)
        return 1
    text = "\n\n".join(parts) + "\n"
    OUTPUT.write_text("\n".join(line.rstrip() for line in text.splitlines()) + "\n", encoding="utf-8", newline="\n")
    print(f"{len(parts)} licence entries, {OUTPUT.stat().st_size // 1024} KB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
