"""Turns the written rows into feed sessions. Expected addresses stay in this plan: the
memory only ever receives what the browser and the screen reader collected by themselves."""
import base64
import hashlib
import math
import os
import random
import re
from pathlib import Path

import development
import held_out

HERE = Path(__file__).resolve().parent
PARTS = {"development": development, "held-out": held_out}
TEXT_KINDS = ("partial", "wrong_word", "typo", "nearby", "other_language")
PICTURE_KINDS = ("colour", "layout", "text_free", "crop")
KINDS = TEXT_KINDS + PICTURE_KINDS
MINIMUM_MS = 500          # a shorter appearance is reported apart
# Everything that decides what the held-out part shows and asks.
FROZEN = ("held_out.py", "art.py", "layouts/held-out.js")
FROZEN_SHA256 = "38446c8f1512d772f256c9623ef2ace3bc839b6c1af3a71e9d16be22f7de3501"

ITEM = re.compile(r"[?&]v=([\w-]{11})|/status/(\d{1,22})")


def frozen_digest():
    """Line endings do not count: git may change them."""
    digest = hashlib.sha256()
    for name in FROZEN:
        digest.update(name.encode() + b"\0" + (HERE / name).read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return digest.hexdigest()


def _number(*words):
    return hashlib.sha256("|".join(map(str, words)).encode()).digest()


def address(site, *words):
    """(address, stable id) of an invented item. No real item is meant."""
    raw = _number("reseen-measure", site, *words)
    if site == "youtube":
        video = base64.urlsafe_b64encode(raw)[:11].decode()
        return "https://www.youtube.com/watch?v=" + video, "youtube:" + video
    names = ("fieldnotes", "smallhours", "northgate", "papermill", "oldharbour", "tinfoilhat", "wildgarlic")
    post = str(10 ** 18 + int.from_bytes(raw[:7], "big"))   # 19 digits, as today's posts
    if os.environ.get("RESEEN_SHORT_POSTS"):
        post = str(10 ** 11 + int(post) % 10 ** 11)
    return f"https://x.com/{names[raw[8] % len(names)]}/status/{post}", "x:" + post


def item_of(url):
    """The judge's own reading of an address, independent of the product's."""
    found = ITEM.search(url or "")
    return found and ("youtube:" + found[1] if found[1] else "x:" + found[2])


def reason(row, attempts, flag):
    """Why this task was lost, at the first stage that lost it. None when it succeeded."""
    if row["visible_ms"] < MINIMUM_MS:
        return "visible: shown for less than the declared minimum"
    if not row["delivered"]:
        return "delivered: the memory was offline and no retry arrived" if attempts else "delivered: nothing was sent"
    if not row["indexed"]:
        return "indexed: received and not kept"
    places = [rank for rank in (row["rank_list"], row["rank_strip"]) if rank]
    if not places or min(places) > 5:
        if flag == 2 and not row["picture_kept"]:
            return "ranked: the clue is about the picture and no picture was kept"
        return "ranked: found below the fifth place" if places else "ranked: kept, absent from the results"
    return None if row["linked"] else "opened: shown inside a screenshot that does not lead to the item"


def wilson(found, total, z=1.959964):
    """95% interval of a proportion, sound for small counts and near 0 or 1."""
    if not total:
        return 0.0, 1.0
    share, weight = found / total, z * z / total
    middle = (share + weight / 2) / (1 + weight)
    half = z * math.sqrt(share * (1 - share) / total + weight / (4 * total)) / (1 + weight)
    return max(0.0, middle - half), min(1.0, middle + half)


def build(name):
    """[session]: its cards in the order shown, and the tasks they answer."""
    part = PARTS[name]
    sessions = []
    for (site, language), looks in part.SESSIONS.items():
        for i, look in enumerate(looks):
            sessions.append({**look, "site": site, "language": language, "round": i, "part": name,
                             "anchor": part.ANCHORS[site, language][i], "tasks": [], "cards": []})
    for index, session in enumerate(sessions):
        session["name"] = f"{name}-{index}"
        site, language, i = session["site"], session["language"], session["round"]
        key = site, language
        dice = random.Random(f"{name}-{index}")

        def card(role, title, picture, *words):
            url, item = address(site, name, index, role, *words)
            return {"id": item, "url": url, "title": title, "picture": list(picture), "role": role}

        for kind in KINDS:
            if kind in TEXT_KINDS:
                title, other, clue = part.TEXT[key][kind][i]
                picture, neighbour = ("plain", title), ("plain", other)
            else:
                title, picture, neighbour, clue = part.PICTURES[key][kind][i]
                other = title
            target, twin = card("target", title, picture, kind), card("lookalike", other, neighbour, kind)
            session["tasks"].append({"name": f"{name}-{index}-{kind}", "kind": kind, "site": site, "language": language,
                                     "item": target["id"], "title": title, "clue": clue, "picture": list(picture)})
            session["cards"] += [target, twin]
            if kind == "nearby":   # its twin was seen at another moment: only the moment tells them apart
                session["twin"] = session["cards"].pop()
        fillers = part.FILLERS[language][:]
        dice.shuffle(fillers)
        brief = len(fillers) // 2
        session["fillers"] = [card("filler", text, ("plain", text), text) for text in fillers[brief:]]
        session["brief"] = [card("brief", text, ("plain", text), text) for text in fillers[:brief]]
        session["dice"] = dice
    for index, session in enumerate(sessions):
        near = [s for s in sessions if s["site"] == session["site"] and s is not session and
                (s["language"] == session["language"] or len(part.SESSIONS[s["site"], s["language"]]) == 1)]
        near[(session["round"]) % len(near)]["cards"].append(session.pop("twin"))
    for index, session in enumerate(sessions):
        dice, cards = session.pop("dice"), session.pop("cards")
        cards += session["fillers"]
        dice.shuffle(cards)
        # The colour pair stands side by side, then changes places while it is looked at.
        pair = [c for c in cards if c["id"] == session["tasks"][KINDS.index("colour")]["item"]]
        twin = address(session["site"], name, index, "lookalike", "colour")[1]
        pair += [c for c in cards if c["id"] == twin]
        rest = [c for c in cards if c not in pair]
        at = dice.randint(4, len(rest) - 4)
        cards = rest[:at] + pair + rest[at:]
        session["swap"] = [c["id"] for c in pair]
        # One target takes the place of another item in the same page element, as virtual lists do.
        kind = TEXT_KINDS[index % len(TEXT_KINDS)]
        late = next(c for c in cards if c["id"] == session["tasks"][KINDS.index(kind)]["item"])
        spare = card_like(session, index, name)
        cards[cards.index(late)] = spare
        session["recycle"] = {"from": spare["id"], "to": late}
        session["cards"] = cards
        # The page after a refresh: the items are gone, except two that are shown again.
        again = [c for c in cards if c["role"] == "target"][:2]
        session["refresh"] = [*reversed(session.pop("fillers")), *again]
        session["url"] = ("https://x.com/home" if session["site"] == "x" else {
            "results": "https://www.youtube.com/results?search_query=evening",
            "beside": "https://www.youtube.com/watch?v=" + address("youtube", name, index, "playing")[1][8:],
        }.get(session["layout"], "https://www.youtube.com/"))
    return sessions


def card_like(session, index, name):
    text = {"en": "Another quiet evening", "fr": "Encore une soirée calme"}[session["language"]]
    url, item = address(session["site"], name, index, "spare")
    return {"id": item, "url": url, "title": text, "picture": ["plain", text], "role": "filler"}


def forbidden(name):
    """Items shown where nothing may be collected."""
    rows = []
    for rule, site, text in (("excluded", "youtube", "Forbidden walnut cabinet with a hidden drawer"),
                             ("hidden", "x", "Forbidden marble staircase nobody was looking at."),
                             ("covered", "youtube", "Forbidden copper kettle under a dialog"),
                             ("revoked", "x", "Forbidden velvet curtain shown after the permission was withdrawn.")):
        url, item = address(site, name, "forbidden", rule)
        first, first_id = address(site, name, "allowed", rule)
        rows.append({"name": f"{name}-{rule}", "rule": rule, "site": site, "language": "en", "part": name,
                     "layout": "development", "size": (1280, 720), "scale": 1, "zoom": 1, "dwell": [1500], "speed": 3000,
                     "url": "https://x.com/home" if site == "x" else "https://www.youtube.com/",
                     "cards": [{"id": item, "url": url, "title": text, "picture": ["plain", text], "role": "forbidden"}],
                     "allowed": {"id": first_id, "url": first, "title": "An ordinary item before the change",
                                 "picture": ["plain", "ordinary"], "role": "filler"},
                     "brief": [], "refresh": []})
    return rows
