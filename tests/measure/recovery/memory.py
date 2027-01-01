"""One disposable memory: stores what was collected, asks every clue, opens what was found.

    memory.py <folder of shown.json> <part> extension|screen <result.json>
    memory.py <folder> <part> again <result.json>       after a restart, same profile

"screen" goes on with what the extension sent in the same sessions and is asked again: that is
the combined path. Expected addresses are used only to judge the answers, after each question.
"""
import base64
import io
import json
import os
import random
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(HERE), str(ROOT), str(ROOT / "daemon")]
FOLDER, PART, WAY, RESULT = Path(sys.argv[1]), sys.argv[2], sys.argv[3], Path(sys.argv[4])
os.environ.update(RESEEN_DATA=str(FOLDER / f"memory-{PART}-{'screen' if WAY == 'again' else WAY}"),
                  HF_HUB_OFFLINE="1", RESEEN_LANGUAGE="en")

import art
import tasks
from tasks import item_of, reason

DAY, HOUR = 86400, 3600


def needed(task):
    """What had to be displayed to answer: the words (1) or the picture (2)."""
    return 1 if task["kind"] in tasks.TEXT_KINDS else 2


class Shown:
    """The independent record of what one session displayed."""

    def __init__(self, session, run):
        self.session, self.run = session, run
        self.seen = [(t, seen) for log in run["logs"] for t, seen in [*log["seen"], (self._end(log), {})]]
        self.moves = [move for log in run["logs"] for move in log["moves"]]

    @staticmethod
    def _end(log):
        return max([t for t, _ in log["seen"]] + [t for t, _ in log["events"]], default=0)

    def longest(self, item, flag):
        """Longest uninterrupted display, in milliseconds."""
        best = run = 0
        for (t, seen), (after, _) in zip(self.seen, self.seen[1:]):
            run = run + after - t if seen.get(item, 0) & flag else 0
            best = max(best, run)
        return round(best)

    def at(self, t, before=160):
        """What a picture received at this moment surely holds."""
        states = [seen for (begin, seen), end in zip(self.seen, [*(t for t, _ in self.seen[1:]), 9e15])
                  if begin <= t and end > t - before]
        return {item: flags for item in (states[0] if states else {})
                if (flags := min(state.get(item, 0) & 1 for state in states) | min(state.get(item, 0) & 2 for state in states))}

    def idle(self, t):
        if any(a <= t <= b for a, b in self.moves):
            return 0
        return (t - max([b for _, b in self.moves if b <= t], default=t)) / 1000


def base_time(now, index):
    return now - (index + 1) * 7 * HOUR


def load():
    plan = json.loads((FOLDER / "plan.json").read_text("utf-8"))["sessions"]
    runs = {run["name"]: run for run in json.loads((FOLDER / "shown.json").read_text("utf-8"))}
    return [Shown(session, runs[session["name"]]) for session in plan if session["part"] == PART and "rule" not in session]


def history():
    """Ordinary pages around the sessions, so that a search has something to choose from."""
    dice = random.Random(PART + "history")
    words = {"en": "meeting invoice recipe train garden school battery museum jacket winter report kitchen travel ticket window music doctor paint river lunch market paper bicycle phone camera".split(),
             "fr": "réunion facture recette train jardin école batterie musée veste hiver rapport cuisine voyage billet fenêtre musique médecin peinture rivière repas marché papier vélo téléphone photo".split()}
    for i in range(240):
        language = ("en", "fr")[i % 2]
        title = " ".join(dice.sample(words[language], 4)).capitalize()
        yield {"title": title, "content": title + ". " + " ".join(dice.choices(words[language], k=60)),
               "url": f"https://site{i % 24}.example/page/{i}", "source_type": "browser",
               "metadata": {}, "ago": dice.randint(HOUR, 6 * DAY)}


class Memory:
    def __init__(self):
        from fastapi.testclient import TestClient
        from config import config, get_api_token
        config.update({"feed_pictures_enabled": True, "capture_enabled": True, "visual_search_enabled": True,
                       "pause_on_battery": False, "retention_days": 30})
        import main
        import visual_search
        from api.main import app
        from api.routes import ingest
        from db import db
        visual_search.VISION_THREADS = 5   # faster, same vectors
        self.main, self.visual, self.db, self.ingest_route = main, visual_search, db, ingest
        self.client = TestClient(app)
        self.key = {"Authorization": "Bearer " + get_api_token()}
        self.frames = {}      # capture id -> what its picture surely holds
        self.times = {"ingest": [], "read": [], "index": [], "search": [], "open": []}
        self.now = int(time.time())

    def timed(self, name, action):
        started = time.perf_counter()
        try:
            return action()
        finally:
            self.times[name].append((time.perf_counter() - started) * 1000)

    def call(self, method, path, body=None, key=None):
        return self.client.request(method, path, json=body, headers=key or self.key)

    def ingest(self, document):
        request = SimpleNamespace(state=SimpleNamespace(auth_role="ingest"))
        answer = self.timed("ingest", lambda: self.ingest_route.ingest(self.ingest_route.IngestRequest(**document), request))
        capture = answer.get("capture_id")
        if capture and self.db.get_capture(capture)["image_path"]:
            self.timed("index", lambda: self.visual.indexer.index_one(capture))
        return capture

    def newest(self):
        with self.db.conn() as c:
            return c.execute("SELECT COALESCE(MAX(id),0) FROM captures").fetchone()[0]

    # ── What was collected ────────────────────────────────

    def add_history(self, sessions):
        for page in history():
            self.ingest({**page, "timestamp": self.now - page.pop("ago")})
        for index, shown in enumerate(sessions):
            title = shown.session["anchor"]
            video = tasks.address("youtube", PART, "anchor", index)[0]
            self.ingest({"content": title + "\n\nChannel: Plain Table\n\nPlayer position 4:10", "title": title, "url": video,
                         "source_type": "youtube", "timestamp": base_time(self.now, index) - 60,
                         "metadata": {"domain": "youtube.com", "video_id": video[-11:], "video_position": 250}})
        self.times["ingest"].clear()

    def add_extension(self, sessions):
        kept = {}
        for index, shown in enumerate(sessions):
            shift = base_time(self.now, index) - shown.seen[0][0] / 1000
            for received in shown.run["received"]:
                if received["offline"]:
                    continue
                document = received["document"]
                stamp = document.get("timestamp") or received["t"] / 1000
                capture = self.ingest({**document, "timestamp": int(stamp + shift)})
                if item := item_of(document["url"]):
                    kept.setdefault(item, []).append(capture)
        return kept

    def add_screen(self, sessions):
        """The product's own timer, scroll follower and scene sampler, on the recorded pictures
        and a simulated clock. Reading is not delayed: a saturated queue is not simulated."""
        from PIL import Image
        import capture as capture_module
        from screen_windows import Window
        main, kept, taken = self.main, {}, 0
        eyes, indexing = ThreadPoolExecutor(1), []   # as in the product: read first, looked at afterwards
        for index, shown in enumerate(sessions):
            shift = base_time(self.now, index) - shown.seen[0][0] / 1000
            frames, clock, current = shown.run["frames"], {"t": 0.0}, {"n": -1, "image": None}
            if not frames:
                continue
            chosen, order = [], {}

            def picture():
                n = max((i for i, frame in enumerate(frames) if frame["t"] <= clock["t"]), default=0)
                if n != current["n"]:
                    with Image.open(FOLDER / "frames" / frames[n]["file"]) as image:
                        current.update(n=n, image=image.convert("RGB"))
                    order[id(current["image"])] = (n, current["image"])   # kept alive: an id is unique
                return current["image"]
            fake = SimpleNamespace(monotonic=lambda: clock["t"] / 1000, time=lambda: clock["t"] / 1000 + shift, sleep=lambda _: None)
            title = ("Home / X" if shown.session["site"] == "x" else "YouTube") + " - Google Chrome"
            size = picture_size(FOLDER / "frames" / frames[0]["file"])
            window = Window(11, "chrome", title, (0, 0, *size), 0, True)
            url = shown.session["url"]
            with patch.object(main, "time", fake), patch.object(capture_module, "time", fake), \
                    patch.object(main, "idle_seconds", lambda: shown.idle(clock["t"])), \
                    patch.object(main.window_guard, "check", lambda *_: (False, url)), \
                    patch.object(main.screen_windows, "targets", lambda *_, **__: [window]), \
                    patch.object(main.screen_windows, "settled", lambda _: True), \
                    patch.object(main.screen_windows, "unchanged", lambda _: True), \
                    patch.object(main.screen_windows, "grab", lambda _: picture()), \
                    patch.object(main.screen_windows, "glance", lambda _: (picture(), current["n"])[1]), \
                    patch.object(main.pending, "put", lambda image, **details: chosen.append((image, details)) or True):
                watch = main.ScrollWatch()
                begin, end = frames[0]["t"], shown.seen[-1][0]
                timer, watcher = begin + 700, begin + 250
                while min(timer, watcher) < end:
                    if timer <= watcher:
                        clock["t"] = timer
                        main.capture_cycle()
                        timer += main.config.get("capture_interval_ms", 2000)
                    else:
                        clock["t"] = watcher
                        watch._hurry = False
                        watch.step()
                        watcher += 1000 * (watch.FAST if main.follower.busy or watch._hurry else watch.SLOW)
            for image, details in chosen:
                before = self.newest()
                self.timed("read", lambda: main.read_pending(image, **details))
                held = shown.at(frames[order[id(image)][0]]["t"])
                capture = self.newest()
                stored = capture if capture > before else None
                taken += 1
                if stored:
                    self.frames[stored] = held
                    indexing.append(eyes.submit(self.timed, "index", lambda stored=stored: self.visual.indexer.index_one(stored)))
                for item, flags in held.items():
                    kept.setdefault(item, []).append((stored, flags))
        for done in indexing:
            done.result()
        eyes.shutdown()
        return kept, taken

    # ── Questions ─────────────────────────────────────────

    def ask(self, clue, picture=None):
        """The two lists a person sees: results by words, and the row of similar images."""
        if picture is not None:
            packed = io.BytesIO()
            picture.convert("RGB").save(packed, "JPEG", quality=85)
            answer = self.timed("search", lambda: self.call("POST", "/api/visual/similar", {
                "jpeg": base64.b64encode(packed.getvalue()).decode()}))
            return self.heard(answer.json(), {"results": []})
        body = {"query": clue, "limit": 30}
        words = self.timed("search", lambda: self.call("POST", "/api/recall/search", body)).json()
        looks = self.timed("search", lambda: self.call("POST", "/api/visual/search", {"query": clue, "limit": 6})).json()
        return self.heard(words, looks)

    def heard(self, *answers):
        """The results, and whether the product itself calls all of them only suggestions."""
        shown = [answer for answer in answers if answer["results"]]
        self.unsure = bool(shown) and all(answer.get("weak", False) for answer in shown)
        return [distinct(answer["results"]) for answer in answers]

    def answer(self, task):
        part = tasks.PARTS[PART]
        fragment = art.fragment(art.draw(part, task["picture"]), task["name"]) if task["kind"] == "crop" else None
        flag = needed(task)

        def holds(hit):
            return item_of(hit["url"]) == task["item"] or bool(self.frames.get(hit["id"], {}).get(task["item"], 0) & flag)
        lists = self.ask(task["clue"], fragment)
        unsure = self.unsure
        ranks = [next((i + 1 for i, hit in enumerate(hits) if holds(hit)), None) for hits in lists]
        right = [hit for hits in lists for hit in hits[:5] if holds(hit)]
        opened = self.open([hit["id"] for hit in right])
        return {"rank_list": ranks[0], "rank_strip": ranks[1], "returned": [len(hits) for hits in lists], "unsure": unsure,
                "linked": any(item_of(url) == task["item"] for url in opened)}

    def open(self, ids):
        if not ids:
            return []
        captures = [self.call("GET", f"/api/captures/{capture}").json() for capture in ids]
        result = subprocess.run(["node", HERE / "open-each.js"], input=json.dumps(captures), capture_output=True,
                                encoding="utf-8", timeout=60, creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode:
            raise RuntimeError("The details panel could not be rendered: " + result.stderr[-300:])
        rows = json.loads(result.stdout)
        self.times["open"] += [row["ms"] for row in rows]
        return [row["url"] for row in rows]

    def round(self, sessions, extension=None, screen=None):
        rows = []
        for shown in sessions:
            for task in shown.session["tasks"]:
                flag, item = needed(task), task["item"]
                documents = (extension or {}).get(item, []) if extension is not None else []
                sights = [stored for stored, flags in (screen or {}).get(item, []) if flags & flag]
                attempts = [r for r in shown.run["received"] if item_of(r["document"]["url"]) == item] if extension is not None else []
                row = {"name": task["name"], "kind": task["kind"], "site": task["site"], "language": task["language"],
                       "layout": shown.session["layout"], "visible_ms": shown.longest(item, flag),
                       "delivered": bool(documents or sights), "indexed": any(documents) or any(sights),
                       "picture_kept": any(self.db.get_capture(d)["image_path"] for d in documents if d) or (flag == 2 and any(sights)),
                       **self.answer(task)}
                row["reason"] = reason(row, attempts, flag)
                rows.append(row)
        return rows


def picture_size(path):
    from PIL import Image
    with Image.open(path) as image:
        return image.size


def distinct(hits):
    seen, kept = set(), []
    for hit in hits:
        key = item_of(hit["url"]) or hit["id"]
        if key not in seen:
            seen.add(key)
            kept.append({"id": hit["id"], "url": hit["url"], "area": hit.get("area")})
    return kept


# ── What must never come out ──────────────────────────────

def controls(memory, plan):
    """Every rule has a neighbour that must be found, so that an empty memory cannot pass."""
    main, privacy = memory.main, __import__("privacy").privacy_engine
    part = tasks.PARTS[PART]
    picture = art.draw(part, part.ABSENT_PICTURES[0])
    small = picture.copy()
    small.thumbnail((384, 384))
    packed = io.BytesIO()
    small.save(packed, "JPEG", quality=85)

    def document(text, rule, ago=HOUR, url=None):
        address, item = tasks.address("youtube", PART, "control", rule)
        bounds = dict(left=10, top=70, right=330, bottom=250, viewportWidth=1280, viewportHeight=720, scale=1)
        return {"content": "YouTube recommendation\n" + text, "title": "YouTube recommendation · " + text, "url": url or address,
                "source_type": "browser", "timestamp": memory.now - ago, "metadata": {"exposure": "recommendation", "item_key": item},
                "feed_picture": {"item_key": item, "bounds": bounds, "jpeg": base64.b64encode(packed.getvalue()).decode()}}

    def found(text, with_picture=True):
        lists = memory.ask(text)
        with memory.db.conn() as c:
            stored = [row[0] for row in c.execute("SELECT id FROM captures WHERE window_title LIKE ? OR ocr_text LIKE ?", (f"%{text}%",) * 2)]
        hits = {hit["id"] for hits in lists for hit in hits}
        if with_picture:
            hits |= {hit["id"] for hit in memory.ask("", picture)[0] if hit["area"]}
        return bool(stored or hits & set(stored)), stored

    rows = []
    def rule(name, leaked, neighbour):
        rows.append({"rule": name, "leaked": bool(leaked), "neighbour_found": bool(neighbour)})

    ordinary = "Permitted cinnamon rolls recipe"
    memory.ingest(document(ordinary, "ordinary"))
    allowed = found(ordinary)[0]

    text = "Forbidden saffron ledger page"
    privacy.private_mode = True
    try:
        memory.ingest(document(text, "private"))
        main.read_pending(picture, app_name="chrome", window_title=text, url="https://example.org/a", monitor_id=0, ts=memory.now)
    finally:
        privacy.private_mode = False
    rule("private mode", found(text)[0], allowed)

    text = "Forbidden juniper balance sheet"
    main.read_pending(picture, app_name="msedge", window_title=text + " - [InPrivate] - Microsoft Edge", url="https://example.org/b", monitor_id=0, ts=memory.now)
    rule("private window", found(text)[0], allowed)

    text = "Forbidden cedar statement"
    memory.ingest(document(text, "excluded", url="https://www.paypal.com/activity"))
    main.read_pending(picture, app_name="chrome", window_title=text, url="https://www.paypal.com/activity", monitor_id=0, ts=memory.now)
    rule("site excluded on the desktop", found(text)[0], allowed)

    text = "Forbidden old lantern catalogue"
    capture = memory.ingest(document(text, "expired", ago=40 * DAY))
    path, before = memory.db.get_capture(capture)["image_path"], found(text)[0]
    memory.db.delete_old_captures(main.config.get("retention_days", 30))
    rule("expired", found(text)[0] or path and Path(path).exists(), before)

    text = "Forbidden copper beetle drawing"
    capture = memory.ingest(document(text, "deleted"))
    path, before = memory.db.get_capture(capture)["image_path"], found(text)[0]
    memory.call("DELETE", f"/api/captures/{capture}")
    left = memory.call("GET", f"/api/captures/{capture}/image").status_code == 200
    rule("deleted", found(text)[0] or left or path and Path(path).exists(), before)

    import agent_grants
    grant = agent_grants.create_grant("Recovery measure", ["context.read"])
    key = {"Authorization": "Bearer " + grant["token"]}
    question = {"question": ordinary}
    before = memory.call("GET", "/api/agent-data/recent", key=key)
    agent_grants.revoke_grant(grant["id"])
    after = [memory.call("GET", "/api/agent-data/recent", key=key), memory.call("POST", "/api/agent-data/answer", question, key=key),
             memory.call("POST", "/api/insights/context-pack", question, key=key)]
    rule("revoked agent", any(answer.status_code != 401 for answer in after), before.status_code == 200)

    runs = {run["name"]: run for run in json.loads((FOLDER / "shown.json").read_text("utf-8"))}
    for session in (s for s in plan if s["part"] == PART and "rule" in s):
        run = runs[session["name"]]
        sent = {item_of(r["document"]["url"]) for r in run["received"]} | \
            {card["id"] for card in session["cards"] for r in run["received"] if card["title"] in r["document"]["content"]}
        # The same script, on the same site, did collect what was allowed.
        neighbour = session["allowed"]["id"] in sent if session["rule"] == "revoked" else any(
            runs[other["name"]]["received"] for other in plan if "rule" not in other and other["site"] == session["site"])
        rule({"excluded": "site excluded in the extension", "hidden": "tab hidden behind another", "covered": "covered by a dialog",
              "revoked": "permission withdrawn while browsing"}[session["rule"]], session["cards"][0]["id"] in sent, neighbour)
    return rows


def absent(memory):
    part = tasks.PARTS[PART]
    rows = [{"clue": "words", "returned": [len(hits) for hits in memory.ask(clue)], "unsure": memory.unsure} for clue in part.ABSENT]
    for index, picture in enumerate(part.ABSENT_PICTURES):
        hits = memory.ask("", art.fragment(art.draw(part, picture), str(index)))[0]
        rows.append({"clue": "picture", "returned": [len(hits), 0], "unsure": memory.unsure, "outlined": sum(bool(hit["area"]) for hit in hits)})
    return rows


def main():
    started, sessions, memory = time.time(), load(), Memory()
    result = {"part": PART, "paths": {}, "model": {"pictures": memory.visual.model_ready(), "meaning": bool(__import__("embeddings").embed_text("test"))}}
    notes = Path(os.environ["RESEEN_DATA"]) / "measure-notes.json"
    if WAY == "again":
        saved = json.loads(notes.read_text("utf-8"))
        memory.frames = {int(key): value for key, value in saved["frames"].items()}
        result["paths"]["restarted"] = [{"name": task["name"], **memory.answer(task)}
                                        for shown in sessions for task in shown.session["tasks"][::2]]
        with memory.db.conn() as c:
            result["forbidden_after_restart"] = c.execute(
                "SELECT COUNT(*) FROM captures WHERE window_title LIKE '%Forbidden%' OR ocr_text LIKE '%Forbidden%'").fetchone()[0]
    else:
        memory.add_history(sessions)
        if WAY == "extension":
            result["paths"]["extension"] = memory.round(sessions, extension=memory.add_extension(sessions))
        else:
            screen, result["screen_pictures"] = memory.add_screen(sessions)
            result["paths"]["screen"] = memory.round(sessions, screen=screen)
            extension = memory.add_extension(sessions)
            result["paths"]["combined"] = memory.round(sessions, extension=extension, screen=screen)
            result["brief"] = [{"visible_ms": shown.longest(card["id"], 1), "extension": any(extension.get(card["id"], [])),
                                "screen": any(stored and flags & 1 for stored, flags in screen.get(card["id"], []))}
                               for shown in sessions for card in shown.session["brief"]]
            result["delay_ms"] = delays(sessions)
            result["absent"] = absent(memory)
            result["controls"] = controls(memory, json.loads((FOLDER / "plan.json").read_text("utf-8"))["sessions"])
            notes.write_text(json.dumps({"frames": memory.frames}), "utf-8")
        with memory.db.conn() as c:
            result["captures"] = c.execute("SELECT COUNT(*) FROM captures").fetchone()[0]
    result["times_ms"] = memory.times
    result["seconds"] = round(time.time() - started, 1)
    RESULT.write_text(json.dumps(result), "utf-8")


def delays(sessions):
    """From the first display of the words to the arrival of the item."""
    found = []
    for shown in sessions:
        for card in {task["item"] for task in shown.session["tasks"]}:
            first = next((t for t, seen in shown.seen if seen.get(card, 0) & 1), None)
            arrival = next((r["t"] for r in shown.run["received"] if not r["offline"] and item_of(r["document"]["url"]) == card), None)
            if first and arrival:
                found.append(arrival - first)
    return found


if __name__ == "__main__":
    main()
