"""Invented days with the boundaries a person would draw, and how well sessions find them.

    python tests/measure/session_days.py

Each line of a day: application | title | address | seconds | work. A letter names the work the person would
say they were doing; a glance shorter than a minute keeps the letter of the work it interrupts, and so does a page
without any sign of its own. "gap" is a silence in minutes. LEARNED days served to write the rules, the others did not.
"""
import os
import sys
import tempfile
from pathlib import Path

VS, W, X, GH = " - Visual Studio Code", " - Word", " - Excel", "https://github.com/"
LEARNED = {
    "two folders in one editor": f"""
code|api.py - atlas{VS}||300|a
code|models.py - atlas{VS}||240|a
code|index.html - bakery-site{VS}||400|b
code|style.css - bakery-site{VS}||200|b
code|api.py - atlas{VS}||20|b
code|index.html - bakery-site{VS}||200|b
code|test_api.py - atlas{VS}||500|a""",
    "a trip and a kitchen in one browser": """
chrome|Flights to Lisbon - Google Search|https://www.google.com/search?q=flights+lisbon|90|a
chrome|Cheap flights Lisbon - Skyscanner|https://www.skyscanner.net/lisbon|200|a
chrome|Hotels in Lisbon - Booking.com|https://www.booking.com/lisbon|240|a
chrome|Kitchen worktops - IKEA|https://www.ikea.com/kitchen-worktops|180|b
chrome|Oak kitchen worktop reviews|https://home.example/oak-worktop|200|b
chrome|Lisbon neighbourhoods: where to stay|https://travel.example/lisbon|300|a
chrome|Kitchen tiles - Leroy Merlin|https://www.leroymerlin.fr/kitchen-tiles|200|b""",
    "two documents": f"""
winword|Mémoire chapitre 2.docx{W}||600|a
winword|Mémoire bibliographie.docx{W}||200|a
winword|Devis cuisine.docx{W}||400|b
excel|Cuisine budget.xlsx{X}||300|b
winword|Mémoire chapitre 2.docx{W}||500|a""",
    "one work across programs": f"""
code|app.py - atlas{VS}||300|a
windowsterminal|npm test||60|a
chrome|python - How to retry a request - Stack Overflow|https://stackoverflow.com/questions/123/retry-request|120|a
chrome|Pull requests · me/atlas|{GH}me/atlas/pulls|200|a
code|app.py - atlas{VS}||300|a""",
    "a message in the middle": f"""
code|app.py - atlas{VS}||400|a
slack|general - Slack||40|a
code|app.py - atlas{VS}||400|a""",
    "a break": f"""
winword|Lease Dupont.docx{W}||300|a
gap|45
winword|Lease Dupont.docx{W}||300|b""",
}
UNSEEN = {
    "repositories in one browser": f"""
chrome|Issues · acme/rocket|{GH}acme/rocket/issues|200|a
chrome|Retry fails on timeout · Issue #12 · acme/rocket|{GH}acme/rocket/issues/12|300|a
chrome|Issues · acme/garden|{GH}acme/garden/issues|150|b
chrome|Watering schedule · Issue #3 · acme/garden|{GH}acme/garden/issues/3|200|b
chrome|Retry fails on timeout · Issue #12 · acme/rocket|{GH}acme/rocket/issues/12|250|a""",
    "course and taxes, in French": f"""
chrome|Déclaration de revenus 2026 - impots.gouv.fr|https://www.impots.gouv.fr/declaration-revenus|300|a
excel|Revenus 2026.xlsx{X}||400|a
chrome|Cours de biologie cellulaire - Moodle|https://moodle.example/biologie|400|b
winword|Biologie cellulaire résumé.docx{W}||500|b
chrome|Frais réels déclaration de revenus|https://fiscal.example/frais-reels-revenus|250|a""",
    "an evening of videos after work": f"""
winword|Annual report.docx{W}||700|a
excel|Annual report figures.xlsx{X}||300|a
chrome|Learn the piano in ten minutes - YouTube|https://www.youtube.com/watch?v=aaaaaaaaaaa|400|b
chrome|Piano chords for beginners - YouTube|https://www.youtube.com/watch?v=bbbbbbbbbbb|500|b""",
    "a purchase with changing words": """
chrome|Best noise cancelling headphones 2026|https://audio.example/best-headphones|200|a
chrome|Sony WH-1000XM6 review|https://audio.example/sony-wh1000xm6|250|a
chrome|Sony WH-1000XM6 | Fnac|https://www.fnac.com/sony-wh1000xm6|200|a
chrome|Bose QuietComfort Ultra | Fnac|https://www.fnac.com/bose-quietcomfort|240|a
chrome|Sony or Bose? Headphones compared|https://audio.example/sony-bose|200|a""",
    "designs of two clients": """
figma|Menu Trattoria Roma – Figma||500|a
figma|Logo Trattoria Roma – Figma||300|a
figma|Affiche Festival Jazz – Figma||400|b
figma|Menu Trattoria Roma – Figma||30|b
figma|Affiche Festival Jazz – Figma||300|b
chrome|Programme du festival de jazz|https://jazz.example/programme|200|b
figma|Menu Trattoria Roma – Figma||300|a""",
    "mail in the middle": f"""
winword|Thesis chapter 4.docx{W}||600|a
outlook|Inbox - Outlook||50|a
winword|Thesis chapter 4.docx{W}||300|a
chrome|Gmail|https://mail.google.com/mail/u/0/|150|a
winword|Thesis chapter 5.docx{W}||400|a""",
    "three works in turn": f"""
code|main.go - relay{VS}||300|a
pycharm64|billing – invoice.py||300|b
code|main.go - relay{VS}||240|a
pycharm64|billing – taxes.py||300|b
winword|Holiday letter.docx{W}||300|c""",
    "one long read": """
chrome|The history of bridges|https://read.example/bridges|900|a
chrome|Suspension bridges explained|https://read.example/suspension|400|a""",
    "same words, two works": f"""
winword|Contract Martin.docx{W}||400|a
winword|Contract Martin annex.docx{W}||200|a
winword|Contract Dupont.docx{W}||400|b
winword|Contract Dupont annex.docx{W}||200|b""",
}
EVERY = 20


def captures(day: str, start: int = 1_700_000_000) -> tuple[list, list]:
    """(captures, the positions where a person sees another session begin)."""
    rows, truth, time, last = [], [], start, None
    for line in day.strip().splitlines():
        if line.startswith("gap"):
            time += int(line.split("|")[1]) * 60
            continue
        # A title may hold the separator: the three last fields and the first one never do.
        app, rest = line.split("|", 1)
        title, url, seconds, work = rest.rsplit("|", 3)
        if work != last:
            truth.append(len(rows))
            last = work
        for _ in range(max(1, int(seconds) // EVERY)):
            rows.append({"id": len(rows) + 1, "timestamp": time, "app_name": app, "window_title": title, "url": url, "tags": []})
            time += EVERY
    return rows, truth


def score(days: dict, starts) -> tuple[int, int, int]:
    """(right, found, expected) boundaries, the beginning of the day left out: nobody can miss it."""
    right = found = expected = 0
    for day in days.values():
        rows, truth = captures(day)
        got = set(starts(rows)) - {0}
        truth = set(truth) - {0}
        right, found, expected = right + len(got & truth), found + len(got), expected + len(truth)
    return right, found, expected


def silence_only(rows):
    """How sessions were cut before."""
    return [0] + [i for i in range(1, len(rows)) if rows[i]["timestamp"] - rows[i - 1]["timestamp"] > 1800]


if __name__ == "__main__":
    folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    os.environ["RESEEN_DATA"] = folder.name
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "daemon"))
    from sessions import session_starts
    for name, days in (("days that served to write the rules", LEARNED), ("other days", UNSEEN)):
        for way, starts in (("silence only", silence_only), ("transitions", session_starts)):
            right, found, expected = score(days, starts)
            print(f"{name}, {way}: precision {right}/{found}, recall {right}/{expected}")
        for title, day in days.items():
            rows, truth = captures(day)
            if session_starts(rows) != truth:
                print("   ", title, "expected", truth, "found", session_starts(rows))
