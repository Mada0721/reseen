"""A memory made before the program took its name is found again, and a new one takes the new name."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import _isolated  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]


class FormerName(unittest.TestCase):
    def places(self, *existing, **more):
        with tempfile.TemporaryDirectory() as home:
            for name in existing:
                path = Path(home, name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch() if path.suffix == ".db" else path.mkdir(exist_ok=True)
            env = {key: value for key, value in os.environ.items() if key != "RESEEN_DATA"}
            said = subprocess.run([sys.executable, "-c", "import sys; sys.path[:0] = ['daemon']; import config; print(config.DB_PATH)"],
                                  cwd=ROOT, env={**env, "USERPROFILE": home, "HOME": home, **more}, capture_output=True, text=True, check=True)
            return Path(said.stdout.strip()).relative_to(Path(home)).as_posix()

    def test_each_memory_is_found_where_it_is(self):
        for existing, expected in (((), ".reseen/reseen.db"), ((".omnimind/omnimind.db",), ".omnimind/omnimind.db"),
                                   ((".omnimind/omnimind.db", ".reseen/reseen.db"), ".reseen/reseen.db")):
            with self.subTest(existing=existing):
                self.assertEqual(self.places(*existing), expected)


if __name__ == "__main__":
    unittest.main()
