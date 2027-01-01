"""Does one question get the same good answer from the window and for an agent? And how fast?

    RESEEN_MODELS=<models> python tests/measure/everyone.py [6000 50000]

The memory is invented and thrown away. A page counts as found first when it opens the list.
"""
import os
import random
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
os.environ["RESEEN_DATA"] = folder.name
sys.path[:0] = [str(ROOT), str(ROOT / "daemon")]

import numpy as np

from api.models import RecallRequest, SearchRequest
from api.routes.recall import recall_search
from api.routes.search import search
from db import db
from embeddings import embed_batch, embed_text
from memory_broker import build_context_pack

rng = random.Random(4)
NOW = datetime.now()
NIGHT = (NOW - timedelta(days=1)).replace(hour=21, minute=0, second=0)
MENU = "Accueil Menu Profil Paramètres Aide Notifications Connexion Rechercher Partager Imprimer " * 12
PAGES = {   # name: (application, title, text, address, when)
    "lease": ("winword", "Contract Dupont.docx - Word", "Lease between the owner and the tenant, deposit of two months", "", NOW - timedelta(days=20)),
    "mention": ("chrome", "Forum des bricoleurs", "Someone lost a contract in the garage. contract", "https://forum.example/1", NOW - timedelta(hours=2)),
    "sketch": ("chrome", "L'aperçu du projet Hélios - Notion", "Panneaux solaires, toiture, budget prévisionnel", "https://notion.so/helios", NOW - timedelta(days=9)),
    "recipe": ("chrome", "Tarte aux framboises - Marmiton", "Préchauffer le four, garniture amande et framboises", "https://marmiton.example/t", NOW - timedelta(days=4)),
    "bike": ("chrome", "Vélo électrique Moustache", "Autonomie batterie cadre aluminium livraison offerte", "https://velo.example/m", NOW - timedelta(days=5)),
    "socket": ("code", "retry.py - Visual Studio Code", "websocket handler exponential backoff reconnect jitter", "", NOW - timedelta(days=6)),
    "stripe": ("chrome", "Webhooks | Stripe Docs", "Verify the signature of each event endpoint idempotency", "https://stripe.example/w", NOW - timedelta(days=7)),
    "piano": ("chrome", "Leçon de piano pour débutants - YouTube", "accords mineurs tutoriel", "https://www.youtube.com/watch?v=aaaaaaaaaaa", NIGHT),
    "bridge": ("chrome", "Ponts célèbres - Wikipédia", "architecture suspension Golden Gate Millau", "https://fr.wikipedia.org/wiki/Pont", NIGHT + timedelta(minutes=2)),
    "bank": ("chrome", "Épargne réglementée", "Taux du livret, plafond, intérêts versés en décembre", "https://banque.example/e", NOW - timedelta(days=11)),
    "train": ("chrome", "Billets Lyon Marseille - SNCF", "Départ 08h12 voiture 7 place 43 billet échangeable", "https://sncf.example/b", NOW - timedelta(days=1, hours=2)),
    "doctor": ("chrome", "Doctolib - Dermatologue", "Rendez-vous confirmé avec le docteur Lemoine", "https://doctolib.example/r", NOW - timedelta(days=3)),
    "invoice": ("acrord32", "Facture-2291.pdf", "Montant hors taxes, échéance trente jours, plomberie Garnier", "", NOW - timedelta(days=13)),
    "garden": ("chrome", "Planter des hortensias", "Terre de bruyère, arrosage, exposition mi-ombre", "https://jardin.example/h", NOW - timedelta(days=15)),
    "sql": ("chrome", "SQLite FTS5 Extension", "Full-text search virtual table tokenizer porter bm25", "https://sqlite.example/f", NOW - timedelta(days=2)),
    "feed": ("chrome", "Fil d'actualité", "hortensias contract websocket framboises piano ponts facture billets", "https://fil.example/", NOW - timedelta(hours=1)),
}
ASKED = [("exact", "contract", "lease"), ("exact", "deposit tenant", "lease"), ("exact", "hortensias", "garden"),
         ("exact", "websocket jitter", "socket"), ("exact", "livret plafond", "bank"), ("exact", "Lemoine", "doctor"),
         ("typo", "framboizes", "recipe"), ("typo", "dermatolgue", "doctor"), ("typo", "exponentiel backof", "socket"),
         ("typo", "hortenssias", "garden"), ("typo", "idempotancy", "stripe"),
         ("beginning", "moustac", "bike"), ("beginning", "plomb", "invoice"), ("beginning", "tokeniz", "sql"),
         ("beginning", "webho", "stripe"), ("inside piece", "lectrique", "bike"), ("inside piece", "ermatolog", "doctor"),
         ("inside piece", "ruyère", "garden"), ("wrong word", "tarte framboises chocolat", "recipe"),
         ("wrong word", "billet Lyon Bordeaux", "train"), ("wrong word", "facture plomberie Martin", "invoice"),
         ("apostrophe", "l'aperçu du projet", "sketch"), ("apostrophe", "l’aperçu Hélios", "sketch"),
         ("apostrophe", "d'intérêts versés", "bank"), ("question mark", "word contract ?", "lease"),
         ("question mark", "où est la facture Garnier ?", "invoice"), ("question mark", "qu'est-ce que le livret ?", "bank"),
         ("question mark", "which voiture and place for Marseille?", "train"),
         ("date", "billets hier", "train"), ("date", "the page just after a YouTube video last night", "bridge"),
         ("date", "le site vu juste après une vidéo YouTube hier soir", "bridge"), ("date", "la vidéo de piano hier soir", "piano"),
         ("date", "contract les 30 derniers jours", "lease"), ("meaning", "how to grow flowers in the shade", "garden"),
         ("meaning", "medical appointment for my skin", "doctor")]


def fill(rows):
    """Many captures at once, as the service stores them."""
    with db.conn() as c:
        c.executemany("INSERT INTO captures(timestamp,app_name,window_title,ocr_text,url,image_hash,source,embedding) "
                      "VALUES (?,?,?,?,?,hex(randomblob(12)),'screen',?)", rows)


def noise(count):
    words = [f"{a}{b}{c}" for a in ("bar", "col", "dex", "fum", "gri") for b in ("ta", "lo", "mi", "ne", "su", "vor")
             for c in ("ne", "que", "ment", "son", "rie", "ble", "tif")]
    vectors = np.random.default_rng(4).normal(size=(count, 384)).astype(np.float32)
    start = int(NOW.timestamp())
    return ((start - rng.randrange(3 * 86400, 90 * 86400), rng.choice(("chrome", "code", "slack")),
             f"{rng.choice(words)} {rng.choice(words)} {i // 3}", " ".join(rng.choices(words, k=60)),
             f"https://noise.example/{i // 3}", vector.tobytes()) for i, vector in enumerate(vectors))


def quality():
    names = list(PAGES)
    vectors = embed_batch([f"App: {p[0]}\nWindow: {p[1]}\nURL: {p[3]}\n{p[2]}" for p in PAGES.values()])
    if not all(vectors):
        raise SystemExit("Set RESEEN_MODELS: the text model is needed")
    rows = []
    for name, vector in zip(names, vectors):
        app, title, text, url, when = PAGES[name]
        # The page left open all day is the one that used to hide the others.
        for i in range(200 if name == "feed" else 2):
            rows.append((int(when.timestamp()) - i, app, title, f"{MENU}{text}", url, np.array(vector, np.float32).tobytes()))
    fill(rows)
    fill(noise(600))
    title_of = {p[1]: name for name, p in PAGES.items()}
    first, shown, same, kinds = {"window": 0, "agent": 0}, 0, 0, {}
    for kind, question, page in ASKED:
        window = [r.window_title for r in recall_search(RecallRequest(query=question)).results][:5]
        pack = build_context_pack(question, limit=5, max_chars=8000)["memories"]
        agent = [m["title"] for m in pack]
        same += window == agent
        good = [bool(found) and title_of.get(found[0]) == page for found in (window, agent)]
        first["window"] += good[0]
        first["agent"] += good[1]
        shown += any(title_of.get(m["title"]) == page and PAGES[page][2] in m["excerpt"] for m in pack)
        total = kinds.setdefault(kind, [0, 0, 0])
        for i, value in enumerate((1, *good)):
            total[i] += value
        if "-v" in sys.argv and (not all(good) or window != agent):
            print(f"  {question!r}: window {window[:3]}, agent {agent[:3]}")
    count = len(ASKED)
    print(f"{count} questions: same five pages {same}, right page first {first['window']} (window) {first['agent']} (agent), "
          f"right passage given to the agent {shown}")
    for kind, (asked, window, agent) in kinds.items():
        print(f"  {kind:14} window {window}/{asked}  agent {agent}/{asked}")


def speed(sizes):
    vector = embed_text("a page")
    for size in sizes:
        with db.conn() as c:
            have = c.execute("SELECT count(*) FROM captures").fetchone()[0]
        fill(noise(size - have))
        search(SearchRequest(query="warm up"))
        times = []
        for i in range(7):
            db.insert_capture({"window_title": f"New {i}", "ocr_text": f"nouvelle page {i}", "image_hash": f"{size}-{i}",
                               "embedding": vector})
            started = time.perf_counter()
            search(SearchRequest(query="tarte aux framboises"))
            times.append(1000 * (time.perf_counter() - started))
        print(f"{size} captures: smart search right after a new one, median {sorted(times)[3]:.0f} ms, slowest {max(times):.0f} ms")


if __name__ == "__main__":
    quality()
    speed([int(value) for value in sys.argv[1:] if value.isdigit()] or [6000, 50000])
