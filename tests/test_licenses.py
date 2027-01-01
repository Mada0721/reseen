"""The licence of Reseen and those of its libraries travel with the application."""
import importlib.metadata as metadata
import json
import os
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class Licences(unittest.TestCase):
    def test_the_installer_carries_every_licence(self):
        package = json.loads((ROOT / "ui" / "package.json").read_text(encoding="utf-8"))
        carried = {item["from"] for item in package["build"]["extraResources"]}
        self.assertLessEqual({"../LICENSE", "../licenses", "../licenses/THIRD_PARTY_NOTICES.md", "../licenses/THIRD_PARTY_MODELS.md"}, carried)
        self.assertEqual(package["license"], "MIT")
        self.assertTrue((ROOT / "LICENSE").read_text(encoding="utf-8").startswith("MIT License"))

    def test_the_texts_match_the_libraries_in_use(self):
        text = (ROOT / "licenses" / "python-libraries.txt").read_text(encoding="utf-8")
        entries = dict(re.findall(r"^={78}\n(\S+) (\S+)\n={78}$", text, re.M))
        self.assertGreater(len(entries), 50)
        installed = {name: metadata.version(name) for name in entries if name != "Python"}
        self.assertEqual({name: version for name, version in entries.items() if name != "Python"}, installed)
        for name in ("onnxruntime", "tokenizers", "sqlcipher3", "cryptography", "fastapi"):
            self.assertIn(name, entries)

    @unittest.skipUnless(os.environ.get("RESEEN_DAEMON_EXE"), "packaged application only")
    def test_the_packaged_application_holds_them(self):
        resources = Path(os.environ["RESEEN_DAEMON_EXE"]).parent
        for name in ("LICENSE.txt", "THIRD_PARTY_NOTICES.md", "THIRD_PARTY_MODELS.md", "licenses/python-libraries.txt", "licenses/pypdfium2",
                     "tessdata/LICENSE", "../LICENSE.electron.txt", "../LICENSES.chromium.html"):
            self.assertTrue((resources / name).exists(), name)


if __name__ == "__main__":
    unittest.main()
