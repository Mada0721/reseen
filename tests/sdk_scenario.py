"""The scenario of tests/test_sdk.py with the Python client. sdk_scenario.ts is the same in TypeScript."""
import json
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sdk" / "python"))
from reseen import Cancel, Cancelled, Reseen, ReseenError

given = json.loads(sys.stdin.readline())
memory = Reseen(given["key"], given["port"])


def say(value):
    print(json.dumps(value), flush=True)
    return sys.stdin.readline()


def status(tool, **arguments):
    try:
        memory.call(tool, **arguments)
        return 200
    except ReseenError as error:
        return error.status


found = [[item["id"] for item in page["memories"]] for page in memory.pages("search_memory", query="lantern", mode="text", limit=3)]
recent = [[item["id"] for item in page["captures"]] for page in memory.pages("get_recent_captures", hours=48, limit=4)]
neighbour = memory.call("search_memory", query="neighbourquokka", mode="text")["memories"]

cancel, outcome = Cancel(), []


def wait():
    try:
        memory.call("ask_memory", cancel, question="lantern")
        outcome.append("answered")
    except Cancelled:
        outcome.append("cancelled")


waiting = threading.Thread(target=wait)
waiting.start()
while not cancel._links and waiting.is_alive():
    time.sleep(.0005)
cancel.cancel()
waiting.join()

fact = {"kind": "decision", "title": "Lantern " + given["name"], "body": "Buy the lantern"}
proposal = memory.call("propose_memory", source_ids=[found[0][0]], **fact)
refused = status("propose_memory", source_ids=[given["neighbour"]], **fact)
approved = memory.call("list_verified_memories")["memories"][0]
change = {"memory_id": approved["id"], "expected_version": approved["version"], "action": "correct",
          "title": approved["title"], "body": "Corrected by " + given["name"], "reason": "Newer page"}
memory.call("propose_memory_change", **change)
say({"found": found, "recent": recent, "neighbour": neighbour, "cancel": outcome, "after_cancel": status("get_today_summary"),
     "proposal": proposal["id"], "state": proposal["state"], "refused": refused})
stale = status("propose_memory_change", **change)           # the person approved a correction meanwhile
cursor = memory.call("search_memory", query="lantern", mode="text", limit=3)["next_cursor"]
say({"stale": stale})
say({"next_page": status("search_memory", query="lantern", mode="text", limit=3, cursor=cursor),   # revoked meanwhile
     "read": status("get_recent_captures"), "write": status("propose_memory", source_ids=[found[0][0]], **fact)})
