"""Isolate test data before importing the service."""
import os
import sys
import tempfile
from pathlib import Path

# Never reuse a data directory inherited from the shell. Once imported, config
# owns the temporary profile established by the first test module.

if "config" not in sys.modules:
    _folder = tempfile.TemporaryDirectory(dir=Path(__file__).parent, ignore_cleanup_errors=True)
    os.environ["RESEEN_DATA"] = _folder.name
