"""Finding a page from misleading words, sites and dates. Invented pages only.

    python tests/measure/clues/run_text.py dev          tune with this one
    python tests/measure/clues/run_text.py heldout      never tune with this one

Each page is asked in seven ways through the function the window uses, among 400 filler pages.
"First five" counts the right page there. "weak" is the label "nothing convincing": wrong when it
is on a right first answer (a miss), or absent when nothing was there to find (a false alarm).
"""
import os
import random
import sys
import tempfile
import time
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "daemon")]
os.environ["RESEEN_LANGUAGE"] = "en"
SITES = {"youtube": ("https://www.youtube.com/watch?v={:011d}", "{} - YouTube"), "reddit": ("https://www.reddit.com/r/all/{}", "{} : reddit"),
         "x": ("https://x.com/someone/status/{}", "{} / X"), "github": ("https://github.com/some/{}", "{} · GitHub"),
         "wikipedia": ("https://en.wikipedia.org/wiki/{}", "{} - Wikipedia"), "news": ("https://news.test/{}", "{}"),
         "docs": ("https://docs.google.com/document/{}", "{} - Google Docs"), "shop": ("https://shop.test/{}", "{}"),
         "mail": ("https://mail.google.com/{}", "{} - Gmail")}
OTHER = {"youtube": "Reddit", "reddit": "YouTube", "x": "LinkedIn", "github": "Reddit", "wikipedia": "YouTube",
         "news": "Reddit", "docs": "Notion", "shop": "YouTube", "mail": "Slack"}
FILLER = ("projet réunion données rapport client version système équipe budget semaine message page accueil recherche menu "
          "user file open report value index window service update settings share comment reply project team meeting week "
          "home search video music travel work garden school water light paper night morning city country "
          "maison jardin école eau lumière papier nuit matin ville pays route livre table prix nouveau grand petit").split()


def load(name):
    pages, absent = [], []
    for line in (HERE / f"text_{name}.txt").read_text("utf8").splitlines():
        if line.startswith("absent|"):
            absent.append(line.split("|")[1:])
        elif line and line[0] != "#":
            pages.append(line.split("|"))
    return pages, absent


def typo(word):
    return word[:2] + word[3:]


def questions(page):
    language, site, _, _, words, wrong, meaning, other = page
    longest = max(words.split(), key=len)
    yesterday, on, a = (("yesterday", "on", "the page") if language == "en" else ("hier", "sur", "la page"))
    return {"right words": words, "a typing mistake": words.replace(longest, typo(longest)),
            "a wrong word": f"{words} {wrong}", "a wrong site": f"{words} {on} {OTHER[site]}",
            "a wrong day": f"{words} {yesterday}", "a wrong day and site": f"{a} {on} {OTHER[site]} {words} {yesterday}",
            "a wrong word and day": f"{words} {wrong} {yesterday}",
            "same meaning": meaning, "the other language": other}


def main():
    name = sys.argv[1]
    pages, absent = load(name)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        os.environ["RESEEN_DATA"] = folder
        import embeddings
        from api.models import RecallRequest, SearchRequest
        from api.routes.search import search
        from api.routes.recall import recall_search
        from db import db, encode_vector
        import logging
        logging.disable(logging.WARNING)
        rng, now = random.Random(17), datetime.now().replace(hour=15, minute=0)
        rows = []
        for n, (_, site, title, text, *_) in enumerate(pages):
            url, shown = SITES[site]
            rows.append((now - timedelta(days=4 + n % 20, minutes=7 * n), "chrome", shown.format(title), url.format(n + 1), text))
        for n in range(400):
            # Yesterday holds one word of many pages, never all of them: the trap of a wrong day.
            borrowed = rng.choice(pages)[4].split()[rng.randrange(2)] if n % 2 else ""
            site = rng.choice(list(SITES))
            url, shown = SITES[site]
            words = rng.choices(FILLER, k=30) + [borrowed]
            rng.shuffle(words)
            rows.append((now - timedelta(days=1 if n % 4 < 3 else rng.randrange(2, 30), minutes=n), "chrome",
                         shown.format(" ".join(rng.choices(FILLER, k=4))), url.format(1000 + n), " ".join(words)))
        vectors = embeddings.embed_batch([f"App: {r[1]}\nWindow: {r[2]}\nURL: {r[3]}\n{r[4]}" for r in rows])
        with db.conn() as c:
            c.executemany("INSERT INTO captures(timestamp,app_name,window_title,url,ocr_text,embedding,source,image_hash,"
                          "source_metadata) VALUES (?,?,?,?,?,?,'screen',?,'{}')",
                          [(int(r[0].timestamp()), *r[1:5], encode_vector(v) if v else None, str(n))
                           for n, (r, v) in enumerate(zip(rows, vectors))])

        def ask(query):
            started = time.perf_counter()
            answer = recall_search(RecallRequest(query=query))
            return answer, 1000 * (time.perf_counter() - started)

        print(f"{name}: {len(pages)} pages among {len(rows)}, model {'ready' if any(vectors) else 'absent'}")
        table, spent, passages = defaultdict(list), [], [0, 0]
        for n, page in enumerate(pages):
            for kind, query in questions(page).items():
                answer, ms = ask(query)
                spent.append(ms)
                ids = [r.id for r in answer.results]
                place = ids.index(n + 1) if n + 1 in ids else 99
                table[kind, page[0]].append((place == 0, place < 5, getattr(answer, "weak", None)))
                if kind == "right words" and place < 5 and hasattr(answer.results[place], "passage"):
                    passages[1] += 1
                    passages[0] += all(w in answer.results[place].passage for w in answer.results[place].passage_words) and bool(
                        answer.results[place].passage_words)
                if "-v" in sys.argv and place >= 5:
                    print("   missed", kind, "|", query)
                if "-v" in sys.argv and place < 5 and getattr(answer, "weak", None) and kind != "same meaning":
                    print("   weak", kind, "|", query)
        print(f"  {'':24}{'first':>12}{'first five':>12}{'found but weak':>16}")
        for kind in questions(pages[0]):
            for language in ("en", "fr"):
                got = table[kind, language]
                print(f"  {kind:21}{language}{sum(g[0] for g in got):>8}/{len(got)}{sum(g[1] for g in got):>9}/{len(got)}"
                      f"{sum(bool(g[2]) for g in got if g[1]):>12}/{sum(g[1] for g in got)}")
        if any(vectors):   # the embedding model by itself, without any word in common to help it
            for kind in ("same meaning", "the other language"):
                for language in ("en", "fr"):
                    places = []
                    for n, page in enumerate(pages):
                        if page[0] == language:
                            ids = [r.id for r in search(SearchRequest(query=questions(page)[kind], mode="semantic", limit=200)).results]
                            places.append(ids.index(n + 1) if n + 1 in ids else 99)
                    print(f"  by the model alone, {kind}, {language} page: first {sum(p == 0 for p in places)}/{len(places)}, "
                          f"first five {sum(p < 5 for p in places)}/{len(places)}")
        quiet = 0
        for language, query in absent:
            answer, ms = ask(query)
            spent.append(ms)
            alarm = bool(answer.results) and not getattr(answer, "weak", False)
            quiet += not alarm
            if alarm and "-v" in sys.argv:
                print("   false alarm |", query, "|", answer.results[0].window_title, "|", getattr(answer.results[0], "passage_words", ""))
        print(f"  nothing to find: {quiet}/{len(absent)} labelled or empty, {len(absent) - quiet} false alarms")
        print(f"  passages with their words: {passages[0]}/{passages[1]};  {sorted(spent)[len(spent) // 2]:.0f} ms median, "
              f"{sorted(spent)[int(.95 * len(spent))]:.0f} ms p95")


main()
