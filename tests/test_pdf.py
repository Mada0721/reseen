"""PDF files of a chosen folder become searchable, with a reader whose licence allows any use."""
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "daemon"))
sys.path.insert(0, str(ROOT / "tests"))

from connectors.file_watcher import FileWatcherConnector, clean_pdf_text


def pdf(*pages):
    """A small real PDF: each page is a list of lines."""
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", None,
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    kids = []
    for lines in pages:
        shown = b" ".join(b"(" + line.encode("cp1252").replace(b"(", rb"\(").replace(b")", rb"\)") + b") Tj T*" for line in lines)
        stream = b"BT /F1 12 Tf 16 TL 60 780 Td " + shown + b" ET"
        objects.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        objects.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents %d 0 R "
                       b"/Resources << /Font << /F1 3 0 R >> >> >>" % len(objects))
        kids.append(b"%d 0 R" % len(objects))
    objects[1] = b"<< /Type /Pages /Count %d /Kids [%s] >>" % (len(kids), b" ".join(kids))
    out, places = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        places.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % place for place in places)
    return out + b"trailer << /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objects) + 1, start)


class PdfText(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=ROOT / "tests", prefix="tmp-pdf-")
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.reader = FileWatcherConnector([str(self.folder)])

    def read(self, data):
        path = self.folder / "file.pdf"
        path.write_bytes(data)
        return self.reader._extract(path)

    def test_every_page_and_accent_is_read(self):
        text = self.read(pdf(["Facture du menuisier", "Étagère en chêne : 420 €"], ["Second page"]))
        for words in ("Facture du menuisier", "Étagère en chêne : 420 €", "Second page"):
            self.assertIn(words, text)
        self.assertLess(text.index("menuisier"), text.index("Second page"))

    def test_a_word_cut_at_the_end_of_a_line_is_whole_again(self):
        text = self.read(pdf(["This is an extraordi-", "nary oak bookshelf"]))
        self.assertIn("extraordinary", text)
        self.assertNotRegex(text, r"[\x00-\x08]")

    def test_marks_around_digits_and_control_characters(self):
        self.assertEqual(clean_pdf_text("co\x02operate A\x0219 a\x07b\r\nc\td"), "cooperate A-19 ab\nc\td")

    def test_a_broken_file_gives_nothing_and_stays_free(self):
        for data in (b"", b"%PDF-1.4 broken", os.urandom(4000)):
            self.assertEqual(self.read(data), "")
        (self.folder / "file.pdf").unlink()   # Windows refuses while a file is still open

    def test_no_reader_with_a_restrictive_licence_is_required(self):
        for name in ("requirements.txt", "requirements.lock.txt"):
            self.assertNotIn("mupdf", (ROOT / "daemon" / name).read_text(encoding="utf-8").lower())


class PdfInTheRealService(unittest.TestCase):
    def test_a_pdf_of_a_chosen_folder_is_found_by_its_words(self):
        import smoke_runtime
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            port = free.getsockname()[1]
        before, smoke_runtime.BASE = smoke_runtime.BASE, f"http://127.0.0.1:{port}"
        self.addCleanup(setattr, smoke_runtime, "BASE", before)
        with tempfile.TemporaryDirectory(dir=ROOT / "tests", prefix="tmp-pdf-", ignore_cleanup_errors=True) as temp:
            data, papers = Path(temp) / "data", Path(temp) / "papers"
            data.mkdir(), papers.mkdir()
            (papers / "devis.pdf").write_bytes(pdf(["Quote from the carpenter for the living room", "Oak bookshelf, varnished, delivery included"]))
            (data / "config.json").write_text(json.dumps({
                "api_port": port, "capture_enabled": False, "event_capture_enabled": False, "clipboard_enabled": False,
                "connector_file_enabled": True, "connector_file_watch_dirs": [str(papers)]}), encoding="utf-8")
            token = secrets.token_urlsafe(48)
            program = os.environ.get("RESEEN_DAEMON_EXE")
            with (data / "log.txt").open("w", encoding="utf-8") as log:
                service = subprocess.Popen([program] if program else [sys.executable, str(ROOT / "daemon" / "main.py")], cwd=ROOT,
                                           env={**os.environ, "RESEEN_DATA": str(data), "HF_HUB_OFFLINE": "1", "RESEEN_LAUNCH": "stdin"},
                                           stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT,
                                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                try:
                    service.stdin.write(json.dumps({"key": token}).encode() + b"\n")
                    service.stdin.flush()
                    found, end = [], time.monotonic() + 90
                    while not found and time.monotonic() < end and service.poll() is None:
                        try:
                            status, answer = smoke_runtime.request("/api/search", token, "POST", {"query": "varnished bookshelf", "mode": "text", "limit": 5})
                            found = answer.get("results", []) if status == 200 else []
                        except (OSError, TimeoutError):
                            pass
                        time.sleep(0.5)
                    self.assertIn("devis.pdf", json.dumps(found), (data / "log.txt").read_text(encoding="utf-8", errors="replace")[-1500:])
                finally:
                    service.stdin.close()
                    service.wait(timeout=20)


if __name__ == "__main__":
    unittest.main()
