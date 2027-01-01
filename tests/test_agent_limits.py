"""What a key opens: shown before it exists, written down when used, and closed at once when it ends."""
import json
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "daemon"), str(ROOT / "tests")]
import _isolated   # before anything of the service
from fastapi.testclient import TestClient

import agent_grants
import agent_ingest
import memory_objects
import programs
import projects
from api.main import app
from config import get_api_token
from db import db

ME = {"Authorization": "Bearer " + get_api_token()}


class Limits(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.now = int(time.time())
        def add(i, title, source="browser"):
            return db.insert_capture({"timestamp": cls.now - i * 60, "app_name": "Reader", "window_title": title, "source": source,
                                      "image_hash": f"limits{title}", "ocr_text": f"compass {title}"})
        cls.mine = [add(i, f"Mine {i}") for i in range(1, 6)]
        cls.old, cls.mail = add(3 * 1440, "Mine old"), add(7, "Mine mail", "email")
        cls.theirs, cls.hidden = add(6, "Theirs"), add(8, "Mine hidden")
        with db.conn() as c:
            c.execute("UPDATE captures SET is_private=1 WHERE id=?", (cls.hidden,))
        cls.project, cls.other = (projects.create_project(name)["id"] for name in ("Limits mine", "Limits theirs"))
        projects.add_captures(cls.project, [*cls.mine, cls.old, cls.mail])
        with db.conn() as c:   # hidden after it was filed
            c.execute("INSERT INTO project_captures(project_id,capture_id) VALUES(?,?)", (cls.project, cls.hidden))
        projects.add_captures(cls.other, [cls.theirs])
        cls.limits = {"scopes": ["context.read", "memory.read", "memory.propose"], "project_ids": [cls.project],
                      "source_types": ["browser"], "not_before": cls.now - 86400, "seconds": 3600}

    def me(self, method, path, body=None):
        answer = self.client.request(method, path, json=body, headers=ME)
        self.assertEqual(answer.status_code, 200, answer.text)
        return answer.json()

    def key(self, **more):
        return self.me("POST", "/api/agents", {"name": "Compass agent", **self.limits, **more})

    def agent(self, grant, method, path, body=None):
        return self.client.request(method, path, json=body, headers={"Authorization": "Bearer " + grant["token"]})

    def found(self, grant):
        return {item["id"] for item in self.agent(grant, "POST", "/api/agent-data/search", {"query": "compass", "mode": "text"}).json()["memories"]}

    def test_the_preview_is_what_the_agent_gets_and_makes_no_key(self):
        before = len(agent_grants.list_grants())
        shown = self.me("POST", "/api/agents/preview", {**self.limits, "query": "compass"})
        self.assertEqual(len(agent_grants.list_grants()), before)
        grant = self.key()
        got = self.agent(grant, "GET", "/api/agent-data/recent?hours=48").json()["captures"]
        self.assertEqual(shown["captures"], got)
        self.assertEqual((shown["total"], {item["id"] for item in got}), (5, set(self.mine)))
        self.assertEqual(self.found(grant), set(self.mine))
        self.assertEqual({item["id"] for item in shown["search"]["memories"]}, set(self.mine))
        for wrong in ({"seconds": 5}, {"project_ids": [99999]}, {"scopes": []}, {"source_ids": [self.hidden]}, {"cursor": "x"}):
            with self.subTest(wrong=wrong):
                self.assertIn(self.client.post("/api/agents/preview", json={**self.limits, **wrong}, headers=ME).status_code, (400, 422))
        write_only = self.me("POST", "/api/agents/preview", {"scopes": ["capture.write"]})
        self.assertEqual((write_only["total"], write_only["captures"], write_only["memories"]), (0, [], []))

    def test_an_access_ends_at_its_hour(self):
        grant = self.key()
        self.assertAlmostEqual(grant["expires_at"], time.time() + 3600, delta=5)
        self.assertEqual(self.found(grant), set(self.mine))
        with patch("agent_grants.time.time", return_value=time.time() + 3601):
            for method, path, body in (("GET", "/api/agent-data/recent", None), ("POST", "/api/agent-data/search", {"query": "compass"}),
                                       ("POST", "/api/memory/proposals", {"kind": "decision", "title": "A", "body": "B", "source_ids": self.mine[:1]})):
                self.assertEqual(self.agent(grant, method, path, body).status_code, 401)

    def test_pages_neither_repeat_nor_open_more(self):
        grant, other = self.key(), self.key(project_ids=[self.other])
        first = self.agent(grant, "POST", "/api/agent-data/search", {"query": "compass", "mode": "text", "limit": 2}).json()
        self.assertNotIn("score", json.dumps(first))
        # The place of one key gives another only what it may read itself.
        borrowed = self.agent(other, "POST", "/api/agent-data/search", {"query": "compass", "mode": "text", "cursor": first["next_cursor"]}).json()
        self.assertEqual([item["id"] for item in borrowed["memories"]], [self.theirs])
        rest = self.agent(grant, "POST", "/api/agent-data/search", {"query": "compass", "mode": "text", "cursor": first["next_cursor"]}).json()
        ids = [item["id"] for item in first["memories"] + rest["memories"]]
        self.assertEqual((len(ids), set(ids), rest["next_cursor"]), (5, set(self.mine), None))
        for cursor in ("x", "e30=", "bnVsbA==", "é"):
            for method, path, body in (("POST", "/api/agent-data/search", {"query": "a", "cursor": cursor}),
                                       ("GET", "/api/agent-data/recent?cursor=" + cursor, None)):
                self.assertEqual(self.agent(grant, method, path, body).status_code, 400, cursor)

    def test_a_key_revoked_while_a_request_waits_neither_reads_nor_writes(self):
        proposal = {"kind": "decision", "title": "Too late", "body": "B", "source_ids": self.mine[:1]}
        memory = memory_objects.review_proposal(memory_objects.propose_memory("decision", "Kept", "B", self.mine[:1])["id"], True)["memory_id"]
        change = {"memory_id": memory, "expected_version": 1, "action": "correct", "title": "Too late", "body": "C", "reason": "D"}
        for method, path, body in (("POST", "/api/memory/proposals", proposal), ("POST", "/api/memory/change-proposals", change),
                                   ("GET", "/api/agent-data/recent", None), ("POST", "/api/agent-data/search", {"query": "compass"})):
            with self.subTest(path=path):
                grant = self.key()
                async def meanwhile(*_):       # after the key was read, before the work
                    agent_grants.revoke_grant(grant["id"])
                    return True
                with patch.object(programs, "allowed", meanwhile):
                    answer = self.agent(grant, method, path, body)
                self.assertEqual(answer.status_code, 401)
                self.assertNotIn("Mine", answer.text)
        with db.conn() as c:
            for table in ("memory_proposals", "memory_change_proposals"):
                self.assertEqual(c.execute(f"SELECT COUNT(*) FROM {table} WHERE title='Too late'").fetchone()[0], 0)

    def test_a_note_written_while_its_key_ends_is_taken_back(self):
        grant = self.me("POST", "/api/agents", {"name": "Writer", "scopes": ["capture.write"]})
        real = agent_ingest._AgentNoteConnector.ingest
        def slow(connector, *words, **more):
            made = real(connector, *words, **more)
            agent_grants.revoke_grant(grant["id"])
            return made
        with patch.object(agent_ingest._AgentNoteConnector, "ingest", slow):
            answer = self.agent(grant, "POST", "/api/agent-data/note", {"content": "Sextantquokka note, long enough to keep."})
        self.assertEqual(answer.status_code, 401)
        self.assertEqual(db.search_fts('"sextantquokka"'), [])

    def test_what_leaves_a_project_during_the_answer_does_not_leave_the_computer(self):
        from api.routes import agent_data as route
        grant, real = self.key(), route.recent_captures
        def slow(*words):
            made = real(*words)
            with db.conn() as c:
                c.execute("DELETE FROM project_captures WHERE project_id=? AND capture_id=?", (self.project, self.mine[0]))
            return made
        try:
            with patch.object(route, "recent_captures", slow):
                answer = self.agent(grant, "GET", "/api/agent-data/recent")
            self.assertEqual(answer.status_code, 409)
            self.assertNotIn("Mine", answer.text)
        finally:
            projects.add_captures(self.project, self.mine[:1])

    def test_the_log_says_who_when_what_and_which(self):
        grant, extra = self.key(name="Logged agent"), db.insert_capture({
            "timestamp": self.now - 30, "app_name": "Reader", "window_title": "Soon gone", "source": "browser", "image_hash": "soon", "ocr_text": "compass"})
        projects.add_captures(self.project, [extra])
        self.assertIn(extra, self.found(grant))
        def last():
            return next(event for event in self.me("GET", "/api/agents/access-log")["events"] if event["agent_name"] == "Logged agent")
        self.assertEqual((last()["action"], last()["given"], {item["id"] for item in last()["items"]}), ("search", 6, {*self.mine, extra}))
        self.assertIn("Soon gone", json.dumps(last()))
        db.delete_capture(extra)
        self.assertEqual((last()["given"], len(last()["items"])), (6, 5))
        self.assertNotIn("Soon gone", json.dumps(last()))
        self.assertNotIn("compass", json.dumps(last()))             # nor what was asked
        self.agent(grant, "DELETE", "/api/captures/1")
        self.assertEqual((last()["allowed"], last()["given"]), (0, 0))


if __name__ == "__main__":
    unittest.main()
