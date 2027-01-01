"""Two clients in two languages and the window, against the real service: the same permissions for all.

With RESEEN_DAEMON_EXE set, the packaged service answers instead of the sources.
"""
import json
import os
import shutil
import subprocess
import sys
import time
import unittest
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
import _isolated   # before anything of the service
import test_any_agent
from api import contract

CLIENTS = {"Python": [sys.executable, "-X", "utf8", str(ROOT / "tests" / "sdk_scenario.py")]}
if shutil.which("node"):
    CLIENTS["TypeScript"] = ["node", "--disable-warning=ExperimentalWarning", str(ROOT / "tests" / "sdk_scenario.ts")]


def fits(value, schema, where="answer"):
    """What differs from the contract. The part of JSON Schema that api/contract.py uses."""
    kinds = {"object": dict, "array": list, "string": str, "integer": int, "boolean": bool, "null": type(None)}
    allowed = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
    if type(value) not in [kinds[kind] for kind in allowed]:
        return [f"{where}: {type(value).__name__}"]
    if isinstance(value, list):
        return [error for item in value for error in fits(item, schema["items"], where + "[]")]
    if isinstance(value, dict):
        return [f"{where}.{name} is missing" for name in schema["required"] if name not in value] + [
            error for name, part in schema["properties"].items() if name in value for error in fits(value[name], part, f"{where}.{name}")]
    return []


@unittest.skipUnless(os.name == "nt", "Windows only")
class TwoClients(unittest.TestCase):
    close_the_window = classmethod(test_any_agent.AnyAgent.close_the_window.__func__)
    url = classmethod(test_any_agent.AnyAgent.url.__func__)
    person = classmethod(test_any_agent.AnyAgent.person.__func__)
    app, ask = test_any_agent.AnyAgent.app, test_any_agent.AnyAgent.ask

    @classmethod
    def setUpClass(cls):
        test_any_agent.AnyAgent.setUpClass.__func__(cls)
        now = int(time.time())
        def seen(i, words):
            done = cls.app(cls, "POST", "/api/ingest", {
                "content": f"Page {i} about {words}, with enough words to be kept.", "title": f"{words} {i}", "source_type": "browser",
                "url": f"https://example.org/{words}/{i}", "timestamp": now - i * 600})
            assert done["ok"], done
            return done["capture_id"]
        cls.inside = [seen(i, "lantern") for i in range(1, 9)]
        cls.outside = [seen(i, "lantern neighbourquokka") for i in range(11, 15)]
        cls.mine, cls.theirs = (cls.app(cls, "POST", "/api/projects", {"name": name})["id"] for name in ("Mine", "Theirs"))
        for project, captures in ((cls.mine, cls.inside), (cls.theirs, cls.outside)):
            cls.app(cls, "POST", f"/api/projects/{project}/captures", {"capture_ids": captures})
        cls.limits = {"scopes": ["context.read", "memory.read", "memory.propose"], "project_ids": [cls.mine], "seconds": 3600}

    def fact(self, sources):
        made = self.app("POST", "/api/memory/proposals", {"kind": "decision", "title": "The lantern", "body": "Buy it", "source_ids": sources})
        return self.app("POST", f"/api/memory/proposals/{made['id']}/accept")["memory_id"]

    def test_the_same_scenario_in_both_languages_and_in_the_window(self):
        looked, seen = self.app("POST", "/api/agents/preview", {**self.limits, "query": "lantern"}), []
        self.assertEqual({item["id"] for item in looked["captures"]}, set(self.inside))
        self.assertEqual(looked["total"], len(self.inside))
        window = self.app("POST", "/api/search", {"query": "lantern", "mode": "text", "limit": 50})["results"]
        self.assertEqual({item["id"] for item in window}, set(self.inside + self.outside))
        for name, line in CLIENTS.items():
            with self.subTest(client=name):
                memory = self.fact(self.inside[:1])
                grant = self.app("POST", "/api/agents", {**self.limits, "name": name})
                with subprocess.Popen(line, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                      encoding="utf-8", creationflags=subprocess.CREATE_NO_WINDOW) as agent:
                    def go(value="go"):
                        agent.stdin.write((value if isinstance(value, str) else json.dumps(value)) + "\n")
                        agent.stdin.flush()
                        return json.loads(agent.stdout.readline() or self.fail(agent.stderr.read()[-2000:]))
                    first = go({"key": grant["token"], "port": self.port, "name": name, "neighbour": self.outside[0]})
                    self.assertEqual([len(page) for page in first["found"]], [3, 3, 2])
                    self.assertEqual([len(page) for page in first["recent"]], [4, 4])
                    self.assertEqual(sum(first["recent"], []), [item["id"] for item in looked["captures"]])
                    self.assertEqual(set(sum(first["found"], [])), set(self.inside))
                    self.assertEqual((first["neighbour"], first["cancel"], first["after_cancel"], first["refused"], first["state"]),
                                     ([], ["cancelled"], 200, 400, "pending"))
                    waiting = {p["id"]: p for p in self.app("GET", "/api/memory/proposals")["proposals"]}
                    self.assertIn(first["proposal"], waiting)           # the person sees it, and who asked
                    self.assertIn(name, json.dumps(waiting[first["proposal"]]))
                    self.app("POST", f"/api/memory/proposals/{first['proposal']}/" + ("reject" if name == "Python" else "accept"))
                    change = next(c for c in self.app("GET", "/api/memory/change-proposals")["proposals"] if name in c["body"])
                    self.app("POST", f"/api/memory/change-proposals/{change['id']}/accept")
                    self.assertEqual(go(), {"stale": 400})
                    before = len(self.app("GET", "/api/memory/proposals")["proposals"])
                    self.app("DELETE", f"/api/agents/{grant['id']}")
                    self.assertEqual(go(), {"next_page": 401, "read": 401, "write": 401})
                    agent.stdin.close()
                self.assertEqual(len(self.app("GET", "/api/memory/proposals")["proposals"]), before)
                self.assertNotIn(f"Lantern {name}" if name == "Python" else "\0", json.dumps(self.app("GET", "/api/memory")))
                log = [event for event in self.app("GET", "/api/agents/access-log")["events"] if event["agent_name"] == name]
                named = {item["id"] for event in log for item in event["items"] if item["kind"] == "capture"}
                self.assertEqual(named, set(self.inside))
                seen.append((first["found"], first["recent"]))
        self.assertTrue(all(one == seen[0] for one in seen), "each client gets the same pages")

    def test_every_answer_is_what_the_contract_says(self):
        self.fact(self.inside[:1])
        key = self.app("POST", "/api/agents", {**self.limits, "name": "Contract"})["token"]
        writer = self.app("POST", "/api/agents", {"name": "Writer", "scopes": ["capture.write"]})["token"]
        facts = self.ask("/v1/tools/list_verified_memories", key, {})[1]["memories"]
        asked = {"search_memory": {"query": "lantern", "limit": 2}, "get_context_pack": {"query": "lantern"},
                 "get_context_for_current_work": {"app_name": "lantern"}, "get_recent_captures": {"hours": 48, "limit": 2},
                 "get_today_summary": {}, "ask_memory": {"question": "lantern"}, "list_verified_memories": {},
                 "propose_memory": {"kind": "decision", "title": "A", "body": "B", "source_ids": self.inside[:1]},
                 "propose_memory_change": {"memory_id": facts[0]["id"], "expected_version": facts[0]["version"], "action": "correct",
                                           "title": "A", "body": "B", "reason": "C"},
                 "ingest_text": {"content": "A note of an agent, long enough."}}
        self.assertEqual(set(asked), set(contract.ANSWERS))
        for tool, body in asked.items():
            with self.subTest(tool=tool):
                status, answer = self.ask("/v1/tools/" + tool, writer if tool == "ingest_text" else key, body)
                self.assertEqual((status, fits(answer, contract.ANSWERS[tool])), (200, []), answer)
        for body in ({}, {"query": "lantern", "cursor": "bm9wZQ=="}):
            status, answer = self.ask("/v1/tools/search_memory", key, body)
            self.assertEqual((status, fits(answer, contract.ERROR)), (400, []), answer)
        self.assertEqual(self.ask("/v1/tools/search_entities", key, {})[0], 404)     # gone, and the key still works
        self.assertEqual(self.ask("/v1/openapi.json")[1]["info"]["version"], contract.VERSION)

    def test_without_any_window_the_same_rules_hold(self):
        """Ingest, search, inspect, correct, delete, over the authenticated API alone."""
        made = self.app("POST", "/api/ingest", {"content": "The headless walrus eats at noon every day.", "title": "Walrus",
                                                "source_type": "browser", "url": "https://example.org/walrus"})["capture_id"]
        found = lambda: [item["id"] for item in self.app("POST", "/api/search", {"query": "walrus", "mode": "text"})["results"]]
        self.assertEqual(found(), [made])
        self.assertEqual(self.app("GET", f"/api/captures/{made}")["window_title"], "Walrus")
        memory = self.fact([made])
        self.app("PATCH", f"/api/memory/{memory}", {"title": "Walrus", "body": "It eats at one", "expected_version": 1,
                                                       "status": "active", "certainty": "user_confirmed", "reason": "Seen again"})
        self.assertEqual(self.app("GET", f"/api/memory/{memory}")["body"], "It eats at one")
        key = self.app("POST", "/api/agents", {"name": "Headless", "scopes": ["context.read", "memory.read"], "source_ids": [made]})["token"]
        reads = lambda: [item["id"] for item in self.ask("/v1/tools/search_memory", key, {"query": "walrus", "mode": "text"})[1]["memories"]]
        shown = self.app("POST", "/api/agents/preview", {"scopes": ["context.read", "memory.read"], "source_ids": [made], "query": "walrus"})
        self.assertEqual((reads(), [item["id"] for item in shown["search"]["memories"]], [m["id"] for m in shown["memories"]]),
                         ([made], [made], [memory]))
        for method, path in (("DELETE", f"/api/captures/{made}"), ("PATCH", f"/api/memory/{memory}"), ("POST", "/api/open-memory/export"),
                             ("GET", "/api/open-memory"), ("POST", "/api/open-memory/import"), ("POST", "/api/agents/preview"),
                             ("GET", "/api/agents/access-log"), ("GET", f"/api/captures/{made}")):
            with self.subTest(path=path), self.assertRaises(urllib.error.HTTPError) as refused:
                type("Agent", (), {"app": test_any_agent.AnyAgent.app, "key": key, "url": self.url})().app(method, path, {} if method != "GET" else None)
            self.assertEqual(refused.exception.code, 403)
        self.app("DELETE", f"/api/captures/{made}")
        self.assertEqual((found(), reads()), ([], []))
        self.assertNotIn(made, [item["id"] for item in self.app("GET", "/api/captures")["captures"]])


if __name__ == "__main__":
    unittest.main()
