"""PyInstaller hook: some Python builds keep certificate files next to ssl.py and cannot connect without them."""
import ssl
from pathlib import Path

datas = [(str(path), ".") for path in Path(ssl.__file__).parent.glob("*.pem")]
