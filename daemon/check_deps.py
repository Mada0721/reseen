"""
Reseen — Dependency Checker
Run with: python daemon/check_deps.py
"""
import sys, importlib, subprocess, os
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

OK    = "[OK]  "
WARN  = "[WARN]"
ERR   = "[ERR] "
SEP   = "-" * 44

def check(label, module, pip_name=None, extra=None):
    try:
        importlib.import_module(module)
        print(f"{OK} {label}")
        if extra:
            extra()
    except ImportError:
        install = pip_name or module
        print(f"{ERR} {label}  →  pip install {install}")

def check_ocr():
    try:
        from ocr import pytesseract, windows_ocr, TESSERACT_READY
    except Exception as e:
        print(f"{ERR} OCR could not load: {e}")
        return
    windows = windows_ocr.available()
    if windows:
        print(f"{OK} Windows OCR  ({windows_ocr.language})")
    elif TESSERACT_READY:
        print(f"{WARN} Windows OCR unavailable, using Tesseract")
    else:
        print(f"{ERR} No OCR engine: screenshots will have no text")
        print(f"       Add a language with OCR support in Windows Settings > Time & language")
    if not TESSERACT_READY:
        print(f"[--]   Tesseract not installed (optional fallback)")
        if not windows:
            print(f"       or install https://github.com/UB-Mannheim/tesseract/wiki")
        return
    try:
        ver = pytesseract.get_tesseract_version()
        print(f"{OK} Tesseract fallback  ({ver})")
        data = Path(os.environ.get("TESSDATA_PREFIX", ""))
        if not all((data / f"{lang}.traineddata").is_file() for lang in ("eng", "fra")):
            print(f"{WARN} Bundled English/French OCR data missing")
    except Exception as e:
        print(f"{WARN} Tesseract found but not working: {e}")

def check_port():
    import socket
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 47891))
        s.close()
        print(f"{OK} Port 47891 (free)")
    except OSError:
        print(f"{WARN} Port 47891 already in use (daemon may already be running)")

def check_data_dir():
    from config import DATA_DIR as d
    d.mkdir(exist_ok=True)
    print(f"{OK} Data dir: {d}")
    log = d / "daemon.log"
    if log.exists():
        size = log.stat().st_size
        print(f"{OK} Log file: {log}  ({size} bytes)")
    else:
        print(f"{WARN} No log yet (daemon hasn't run)")

print(SEP)
print("Python", sys.version.split()[0], "on", sys.platform)
print(SEP)

print("\n-- Core packages --")
check("Pillow (image)",            "PIL",              "Pillow")
check("fastapi",                   "fastapi")
check("uvicorn",                   "uvicorn")
check("pydantic",                  "pydantic")
check("pywin32 (win32gui)",        "win32gui",         "pywin32")
check("psutil",                    "psutil")
check("pyperclip (clipboard)",     "pyperclip")
check("onnxruntime (search)",      "onnxruntime")
check("tokenizers",                "tokenizers")
check("numpy",                     "numpy")
check("schedule",                  "schedule")

print("\n-- Optional packages --")
check("pytesseract (OCR fallback)", "pytesseract")
check("pypdfium2 (PDF)",           "pypdfium2")
check("python-docx (Word)",        "docx",             "python-docx")
check("openpyxl (Excel)",          "openpyxl")
check("watchdog (file watcher)",   "watchdog")

print("\n-- OCR --")
check_ocr()

print("\n-- System --")
check_port()
check_data_dir()

print()
print(SEP)
print("If you see [ERR] lines: run install.bat to fix them.")
print(SEP)
