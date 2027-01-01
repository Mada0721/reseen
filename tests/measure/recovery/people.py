"""Real people, their own clues 1 to 7 days later, Reseen against their usual tools.

    python tests/measure/recovery/people.py 7 add        right after browsing: one glimpsed item
    python tests/measure/recovery/people.py 7 clue       1 to 7 days later, before any search
    python tests/measure/recovery/people.py 7 search     the timed searches, in the given order
    python tests/measure/recovery/people.py report       numbers of everyone, without any content
    python tests/measure/recovery/people.py 7 erase      forget participant 7

7 is a number given to the participant: no name is asked. The protocol is in PEOPLE.md. Everything
stays in data/measures/people on this computer, outside git and outside Reseen; no network is used.
"""
import argparse
import json
import math
import statistics
import sys
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE)]

from tasks import item_of, wilson

FOLDER = HERE.parents[2] / "data" / "measures" / "people"
DAY = 86400
LIMIT, TARGET = 300, 30          # seconds: when a search stops, and the published target
METHODS = ("reseen", "usual")


def same(expected, opened):
    """The same item, whatever was added to its address."""
    def key(url):
        parts = urlsplit(url.strip())
        kept = sorted((k, v) for k, v in parse_qsl(parts.query) if not k.startswith("utm_"))
        return item_of(url) or (parts.netloc.lower().removeprefix("www."), parts.path.rstrip("/"), urlencode(kept))
    return bool(opened.strip()) and key(expected) == key(opened)


def copied(clue, title):
    """Three words in a row taken from the title: a title is not a memory of it."""
    clue, title = clue.casefold().split(), f" {' '.join(title.casefold().split())} "
    return any(f" {' '.join(clue[i:i + 3])} " in title for i in range(len(clue) - 2))


def order(participant, items):
    """[(index, method)]: matched pairs, one item for each method. Over four people or four pairs,
    each item meets both methods and each method comes first as often as second."""
    plan = []
    ready = sorted(range(len(items)), key=lambda i: (items[i]["site"], items[i]["seen"]))
    groups = {}
    for i in ready:
        groups.setdefault(items[i]["site"], []).append(i)
    pairs = [(group[k], group[k + 1]) for group in groups.values() for k in range(0, len(group) - 1, 2)]
    for number, (a, b) in enumerate(pairs):
        turn = (participant + number) % 4
        pair = [(a, METHODS[turn % 2]), (b, METHODS[1 - turn % 2])]
        plan += pair if turn < 2 else pair[::-1]
    return plan


def outcome(opened, expected, seconds):
    """A timeout, a wrong item and giving up are failures, counted at the full time."""
    if seconds > LIMIT:
        return {"result": "timeout", "seconds": LIMIT}
    if not opened.strip():
        return {"result": "gave up", "seconds": LIMIT}
    if not same(expected, opened):
        return {"result": "wrong item", "seconds": LIMIT}
    return {"result": "found", "seconds": round(seconds, 1)}


def numbers(people):
    """Pairs finished with both methods only, so that both face matched items."""
    pairs = []
    for person in people:
        done = person.get("searches", [])
        pairs += [{row["method"]: row for row in done[k:k + 2]} for k in range(0, len(done) - 1, 2)]
    answer = {"participants": len(people), "pairs": len(pairs), "methods": {}}
    if not pairs:
        return answer
    for method in METHODS:
        rows = [pair[method] for pair in pairs]
        found = [r for r in rows if r["result"] == "found"]
        quick = sum(r["seconds"] <= TARGET for r in found)
        answer["methods"][method] = {
            "found": len(found), "interval": [round(v, 3) for v in wilson(len(found), len(rows))],
            "found_in_30_s": quick, "interval_30_s": [round(v, 3) for v in wilson(quick, len(rows))],
            "median_seconds": statistics.median(r["seconds"] for r in rows),
            "failures": {kind: sum(r["result"] == kind for r in rows) for kind in ("timeout", "wrong item", "gave up")}}
    only = {m: sum(pair[m]["result"] == "found" and pair[o]["result"] != "found" for pair in pairs) for m, o in (METHODS, METHODS[::-1])}
    split = sum(only.values())
    answer["found_by_one_method_only"] = only
    # Exact two-sided test on the pairs where only one method succeeded.
    answer["p_value"] = round(min(1, 2 * sum(math.comb(split, k) for k in range(min(only.values()) + 1)) / 2 ** split), 4) if split else 1
    medians = {m: answer["methods"][m]["median_seconds"] for m in METHODS}
    # A median at the limit means that most searches failed: no speed can be claimed from it.
    answer["times_faster"] = None if medians["usual"] >= LIMIT or medians["reseen"] >= LIMIT or not medians["reseen"] \
        else round(medians["usual"] / medians["reseen"], 1)
    return answer


def add(person):
    url = input("Address of the item (paste it): ").strip()
    if urlsplit(url).scheme not in ("http", "https"):
        return print("This is not a web address. Nothing was saved.")
    title = input("Its title or first words: ").strip()
    reminder = input("Which one it is, without its words (for example: the thing about repairing): ").strip()
    if not title or not reminder or copied(reminder, title):
        return print("The reminder is empty or repeats the title. Nothing was saved.")
    person["items"].append({"url": url, "title": title, "reminder": reminder, "site": urlsplit(url).netloc.lower().removeprefix("www."), "seen": int(time.time())})
    print(f"{len(person['items'])} items. Come back in 1 to 7 days, without looking for them before.")


def clue(person):
    for item in person["items"]:
        days = (time.time() - item["seen"]) / DAY
        if item.get("clue") or not 1 <= days <= 7:
            continue
        text = input(f"\nSeen {days:.0f} day(s) ago: {item['reminder']}\nWhat do you remember of it? Words, colours, place, moment: ").strip()
        if copied(text, item["title"]):
            print("Kept, and marked: it holds words of the title in a row.")
        if text:
            item.update(clue=text, exact=copied(text, item["title"]), clue_at=int(time.time()))
    print(f"{sum(bool(i.get('clue')) for i in person['items'])} clues ready.")


def search(person, participant, save):
    if "plan" not in person:
        ready = [i for i, item in enumerate(person["items"]) if item.get("clue") and not item["exact"]]
        person["plan"] = [[ready[i], method] for i, method in order(participant, [person["items"][i] for i in ready])]
        person["searches"] = []
        save()
    for index, method in person["plan"][len(person["searches"]):]:
        item = person["items"][index]
        tool = "Reseen only" if method == "reseen" else "your usual tools, without Reseen"
        print(f"\nFind: {item['reminder']}\nYour clue: {item['clue']}\nUse {tool}. Open the item, copy its address, paste it here. Leave empty to give up. {LIMIT} s at most.")
        input("Press Enter to start the clock. ")
        started = time.monotonic()
        opened = input("Address: ")
        person["searches"].append({"method": method, "days": round((item["clue_at"] - item["seen"]) / DAY, 1),
                                   **outcome(opened, item["url"], time.monotonic() - started)})
        save()
        print(person["searches"][-1]["result"])
    print("Finished. Thank you.")


def main():
    options = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    options.add_argument("words", nargs="+", metavar="NUMBER add|clue|search|erase, or report")
    words = options.parse_args().words
    if words == ["report"]:
        people = [json.loads(path.read_text("utf-8")) for path in sorted(FOLDER.glob("*.json"))]
        return print(json.dumps(numbers(people), indent=1))
    if len(words) != 2 or not words[0].isdecimal() or words[1] not in ("add", "clue", "search", "erase"):
        options.error("give a participant number and add, clue, search or erase")
    participant, action = int(words[0]), words[1]
    path = FOLDER / f"{participant}.json"
    if action == "erase":
        path.unlink(missing_ok=True)
        return print("Forgotten.")
    person = json.loads(path.read_text("utf-8")) if path.exists() else {"items": []}

    def save():
        FOLDER.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(person, ensure_ascii=False), "utf-8")
    if action == "search":
        search(person, participant, save)
    else:
        (add if action == "add" else clue)(person)
        save()


if __name__ == "__main__":
    main()
