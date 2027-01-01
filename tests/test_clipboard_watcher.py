"""The clipboard is read only while the person allows it."""
import _isolated  # noqa: F401
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "daemon"))
import clipboard_watcher  # noqa: E402


class Clipboard(unittest.TestCase):
    def setUp(self):
        self.content, self.changes, self.reads, self.kept, self.allowed = "copied before", 1, 0, [], False
        self.watcher = clipboard_watcher.ClipboardWatcher(self.kept.append, wanted=lambda: self.allowed)
        self.watcher._seen, self.watcher._on = None, False
        for name, value in (("_changes", lambda: self.changes),
                            ("pyperclip", mock.Mock(paste=self.paste))):
            patch = mock.patch.object(clipboard_watcher, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def paste(self):
        self.reads += 1
        return self.content

    def copy(self, text):
        self.content, self.changes = text, self.changes + 1

    def test_nothing_is_read_while_it_is_off(self):
        for text in ("one text", "another text"):
            self.copy(text)
            self.watcher._look()
        self.assertEqual((self.reads, self.kept), (0, []))

    def test_only_what_is_copied_after_the_permission_is_kept(self):
        self.allowed = True
        self.watcher._look()
        self.watcher._look()
        self.assertEqual((self.reads, self.kept), (0, []))
        self.copy("copied after")
        self.watcher._look()
        self.assertEqual(self.kept, ["copied after"])
        self.allowed = False
        self.copy("copied during a pause")
        self.watcher._look()
        self.allowed = True
        self.watcher._look()
        self.assertEqual((self.reads, self.kept), (1, ["copied after"]))

    def test_an_unchanged_clipboard_is_not_opened_again(self):
        self.allowed = True
        self.watcher._look()
        self.copy("a sentence")
        for _ in range(5):
            self.watcher._look()
        self.assertEqual(self.reads, 1)


if __name__ == "__main__":
    unittest.main()
