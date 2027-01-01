"""
Reseen — OCR Engine
Text and word positions from native Windows OCR, with Tesseract as optional fallback.
"""
import re
import os
import sys
import shutil
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, List, Tuple
from PIL import Image, ImageEnhance, ImageFilter, ImageOps

from windows_ocr import Word, WindowsOCRError, make_word, windows_ocr

try:
    import pytesseract
    TESSERACT_AVAILABLE = True
except ImportError:
    TESSERACT_AVAILABLE = False

log = logging.getLogger("reseen.ocr")

TESSERACT_TIMEOUT = 60


def configure_tesseract():
    """Use the shipped language data and locate Windows' OCR executable."""
    if not TESSERACT_AVAILABLE:
        return False
    executable = (os.environ.get("RESEEN_TESSERACT") or shutil.which("tesseract")
                  or str(Path(os.environ.get("ProgramFiles", "C:/Program Files")) /
                         "Tesseract-OCR" / "tesseract.exe"))
    if not Path(executable).is_file():
        return False
    pytesseract.pytesseract.tesseract_cmd = executable
    roots = ([Path(sys.executable).parent / "tessdata"] if getattr(sys, "frozen", False)
             else [Path(__file__).resolve().parents[1] / "ui" / "assets" / "tessdata"])
    for root in roots:
        if all((root / f"{lang}.traineddata").is_file() for lang in ("eng", "fra")):
            os.environ["TESSDATA_PREFIX"] = str(root)
            break
    return True


TESSERACT_READY = configure_tesseract()


@dataclass(frozen=True)
class OCRResult:
    """Everything one recognition produced.

    text:   cleaned text, one line per text line (noise lines may be dropped).
    words:  every recognized word, uncleaned, positioned in the input image.
    engine: "windows" or "tesseract"; None when no engine could read the image.
            Empty text with an engine set is a valid result (blank image). With
            engine None the content is unknown, so privacy code must not treat
            the image as free of secrets.
    """
    text: str = ""
    words: List[Word] = field(default_factory=list)
    engine: Optional[str] = None


class OCREngine:
    """Windows OCR first, Tesseract when it is unavailable, fails or times out.

    RESEEN_OCR=windows|tesseract forces one engine without fallback; auto is
    the default. Safe to call from several threads.
    """

    def __init__(self, mode: Optional[str] = None):
        mode = (mode or os.environ.get("RESEEN_OCR") or "auto").strip().lower()
        if mode not in ("auto", "windows", "tesseract"):
            log.warning("Unknown RESEEN_OCR=%s, using auto", mode)
            mode = "auto"
        self.mode = mode
        self._windows_failing = False

    @property
    def active_engine(self) -> Optional[str]:
        """Engine the next call will try first: "windows", "tesseract" or None."""
        if self.mode != "tesseract" and windows_ocr.available():
            return "windows"
        if self.mode != "windows" and TESSERACT_READY:
            return "tesseract"
        return None

    def can_read(self) -> bool:
        """False while this computer has no text reader at all. Quick: never waits for a reading."""
        if self.mode != "windows" and TESSERACT_READY:
            return True
        return self.mode != "tesseract" and (not windows_ocr.missing or windows_ocr.available())

    def extract(self, img: Image.Image) -> OCRResult:
        """Recognize the image once and return its text, words and engine.

        Never raises on OCR failure: check `result.engine is None`. Word boxes
        use the coordinates of `img` as passed in, whatever scaling happens
        internally: pass the full-size capture and use the boxes as they are.

        Known Windows OCR limits for code that looks for secrets: a line holding
        a run of ones such as "1111 1111" can be missed entirely (the usual
        4111 1111 1111 1111 test card is), and a space may be inserted inside a
        long key ("sk-proj -Ab3"), splitting it into several words.
        """
        if self.mode != "tesseract":
            try:
                text, words = windows_ocr.recognize(img)
                self._windows_failing = False
                return OCRResult(self.clean_text(text), words, "windows")
            except WindowsOCRError as exc:
                if not self._windows_failing:  # once per outage, not per capture
                    log.warning("%s", exc)
                self._windows_failing = True
        if self.mode != "windows" and TESSERACT_READY:
            try:
                text, words = self._recognize_tesseract(img)
                return OCRResult(self.clean_text(text), words, "tesseract")
            except Exception as exc:
                log.warning("Tesseract OCR failed: %s", exc)
        return OCRResult()

    def extract_words(self, img: Image.Image) -> List[Word]:
        """Words with boxes in `img` coordinates, in reading order.

        [] means either no text or no working engine; use extract() when the
        difference matters or when the text is needed too.
        """
        return self.extract(img).words

    def extract_text(self, img: Image.Image) -> str:
        """Extract text from image. Returns cleaned text."""
        return self.extract(img).text

    def _is_dark_mode(self, img: Image.Image) -> bool:
        """Return True if the image has a dark background (median brightness < 100)."""
        histogram = img.convert('L').histogram()
        return sum(histogram[:100]) * 2 > sum(histogram)

    def preprocess(self, img: Image.Image) -> Image.Image:
        """Enhance a screen capture for Tesseract. Windows OCR reads the raw image."""
        if img.mode != 'RGB':
            img = img.convert('RGB')

        # Scale to 1920px wide — larger captures take too long, and below that Tesseract accuracy drops sharply below ~150 DPI.
        # Screen text at 1x scaling on a 1920-wide image is ~96 DPI; 2x scaling gives ~192 DPI.
        if img.width != 1920:
            scale = 1920 / img.width
            img = img.resize(
                (1920, int(img.height * scale)),
                Image.LANCZOS
            )

        # Dark mode detection: invert colors so text becomes dark on light background,
        # which is what Tesseract expects for best accuracy.
        dark_mode = self._is_dark_mode(img)
        if dark_mode:
            img = ImageOps.invert(img)

        # Contrast enhancement: use stronger factor for dark-mode images because
        # inversion can leave residual low contrast gradients.
        contrast_factor = 2.0 if dark_mode else 1.5
        img = ImageEnhance.Contrast(img).enhance(contrast_factor)

        # Unsharp mask sharpens text edges without introducing noise rings
        img = img.filter(ImageFilter.UnsharpMask(radius=1, percent=140, threshold=3))

        return img

    def _recognize_tesseract(self, img: Image.Image) -> Tuple[str, List[Word]]:
        processed = self.preprocess(img)
        # PSM 3: full page auto layout analysis. Handles screen captures with
        # complex multi-column or mixed layouts (sidebars, toolbars, code + terminals).
        data = pytesseract.image_to_data(
            processed, config="--psm 3 --oem 3", lang="eng+fra",
            output_type=pytesseract.Output.DICT, timeout=TESSERACT_TIMEOUT)
        scale_x, scale_y = img.width / processed.width, img.height / processed.height
        words, lines = [], []
        previous = None
        for i, text in enumerate(data["text"]):
            if not text.strip():
                continue
            key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
            if key != previous:
                if previous and key[:2] != previous[:2]:
                    lines.append([])  # blank line between paragraphs
                lines.append([])
                line = 0 if previous is None else line + 1
                previous = key
            lines[-1].append(text)
            left, top = data["left"][i], data["top"][i]
            words.append(make_word(
                text,
                (left * scale_x, top * scale_y,
                 (left + data["width"][i]) * scale_x, (top + data["height"][i]) * scale_y),
                line, img.size))
        return "\n".join(" ".join(parts) for parts in lines), words

    def clean_text(self, text: str) -> str:
        """Remove OCR noise while preserving meaningful content."""
        if not text:
            return ""
        # Normalise line endings
        text = re.sub(r'\r\n|\r', '\n', text)
        # Collapse 3+ blank lines to one blank line
        text = re.sub(r'\n{3,}', '\n\n', text)
        # Collapse runs of spaces/tabs within a line
        text = re.sub(r'[ \t]{2,}', ' ', text)
        # Drop lines that are pure OCR noise: ≤2 chars with no alphanumeric character
        lines = text.split('\n')
        lines = [
            l for l in lines
            if len(l.strip()) > 2 or l.strip() == '' or re.search(r'\w', l)
        ]
        return '\n'.join(lines).strip()

    def extract_urls(self, text: str) -> List[str]:
        """Extract URLs from OCR text."""
        pattern = r'https?://[^\s<>"{}|\\^`\[\]]+'
        return re.findall(pattern, text)

    def auto_tag(self, text: str, app_name: str, window_title: str = "", url: str = "") -> List[str]:
        """Generate smart tags from content, app name, window title, and URL."""
        tags = []
        text_lower = text.lower()
        app_lower = app_name.lower()
        title_lower = (window_title or "").lower()
        url_lower = (url or "").lower()
        # Combined context for app/title/url checks
        context = f"{app_lower} {title_lower} {url_lower}"

        # ── Browser / web ──────────────────────────────────────────────────────
        if any(b in app_lower for b in ["chrome", "firefox", "edge", "brave", "safari", "opera"]):
            tags.append("web")

        # ── Code editor ───────────────────────────────────────────────────────
        if any(a in app_lower for a in ["code", "cursor", "vim", "neovim", "intellij",
                                         "pycharm", "webstorm", "rider", "clion", "goland"]):
            tags.append("code")

        # ── Meeting / video call ───────────────────────────────────────────────
        if any(a in app_lower for a in ["zoom", "teams", "meet", "webex", "discord", "whereby"]):
            tags.append("meeting")

        # ── Document / notes ──────────────────────────────────────────────────
        if any(a in app_lower for a in ["word", "notion", "docs", "obsidian", "onenote", "typora"]):
            tags.append("document")

        # ── Design / image editing ────────────────────────────────────────────
        if any(a in app_lower for a in ["figma", "photoshop", "gimp", "lightroom",
                                         "sketch", "canva", "affinity"]):
            tags.append("design")
        if any(a in app_lower for a in ["figma", "photoshop", "gimp", "lightroom",
                                         "sketch", "canva", "affinity"]):
            tags.append("image")

        # ── Terminal / shell ───────────────────────────────────────────────────
        _TERMINAL_APPS = ["terminal", "cmd", "powershell", "wsl", "bash", "zsh",
                          "iterm", "hyper", "alacritty", "conemu", "wt"]
        if any(a in app_lower for a in _TERMINAL_APPS):
            tags.append("terminal")

        # ── Email ─────────────────────────────────────────────────────────────
        if (any(a in app_lower for a in ["outlook", "thunderbird", "gmail", "mail"]) or
                re.search(r'\b(From|To|Subject)\s*:', text)):
            tags.append("email")

        # ── Calendar ──────────────────────────────────────────────────────────
        # Nearly every window shows a time somewhere: that alone says nothing.
        if any(a in context for a in ["calendar", "outlook", "agenda", "calendrier"]):
            tags.append("calendar")

        # ── Database / SQL ────────────────────────────────────────────────────
        if (any(a in app_lower for a in ["tableplus", "datagrip", "dbeaver",
                                          "sequel", "pgadmin", "mysql"]) or
                re.search(r'\b(SELECT|INSERT|UPDATE|CREATE\s+TABLE)\b', text)):
            tags.append("database")

        # ── AI tools ──────────────────────────────────────────────────────────
        if (any(k in context for k in ["chatgpt", "claude", "gemini", "copilot",
                                        "gpt", "openai"]) or
                re.search(r'\b(ChatGPT|Claude)\b', text)):
            tags.append("ai")

        # ── Git / version control ─────────────────────────────────────────────
        if (any(a in app_lower for a in ["sourcetree", "fork", "github", "gitkraken"]) or
                re.search(r'\bgit\s+(commit|push|pull|merge|branch|diff)\b', text_lower) or
                re.search(r'\b(merge|branch|diff)\b', text_lower)):
            tags.append("git")

        # ── Finance ───────────────────────────────────────────────────────────
        if (any(a in app_lower for a in ["excel", "numbers"]) or
                re.search(r'\b(budget|invoice|revenue|profit)\b', text_lower) or
                re.search(r'[€$][\d,]+|[\d,]+\s*[€$]', text)):
            tags.append("finance")

        # ── Social media ──────────────────────────────────────────────────────
        if any(s in context for s in ["twitter", "linkedin", "facebook",
                                       "instagram", "reddit", "youtube"]):
            tags.append("social")

        # ── Reading (long-form article / document) ────────────────────────────
        words = text.split()
        if len(words) > 500:
            # Check for long average sentence length as a proxy for prose
            sentences = re.split(r'[.!?]+', text)
            non_empty = [s for s in sentences if s.strip()]
            if non_empty:
                avg_len = sum(len(s.split()) for s in non_empty) / len(non_empty)
                if avg_len > 12:
                    tags.append("reading")

        # ── Text-based code detection ─────────────────────────────────────────
        if re.search(r'def |class |import |function|const |let |var |=>|#!/', text):
            tags.append("code")

        # ── Link presence ─────────────────────────────────────────────────────
        if re.search(r'https?://', text):
            tags.append("link")

        # ── Commerce (legacy + improved) ──────────────────────────────────────
        if re.search(r'price|cost|buy|sale|shop|cart|checkout', text_lower):
            tags.append("commerce")

        return list(set(tags))


ocr_engine = OCREngine()
