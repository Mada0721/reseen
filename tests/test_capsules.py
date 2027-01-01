"""Capsules stay redacted and bounded; temporary access reaches only its captures."""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "daemon")]
# Removed at interpreter exit: later test modules share these imports.
_IMPORT_DATA = tempfile.TemporaryDirectory(dir=ROOT / "tests", prefix="tmp-capsules-", ignore_cleanup_errors=True)
os.environ["RESEEN_DATA"] = _IMPORT_DATA.name

from fastapi.testclient import TestClient

import agent_data
import agent_grants
import capsules
import config
import db as db_module
import find
import memory_broker
import recall
from api.main import app


class Capsules(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=ROOT / "tests", prefix="tmp-capsules-", ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        for patcher in (patch.object(db_module, "DB_PATH", Path(temp.name) / "memory.db"),
                        patch.object(db_module, "CAPTURES_DIR", Path(temp.name))):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.db = db_module.Database()
        for module in (agent_data, agent_grants, capsules, find, memory_broker, recall):
            patcher = patch.object(module, "db", self.db)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(find, "embed_text", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = TestClient(app)
        self.app = {"Authorization": f"Bearer {config.get_api_token()}"}

    def add(self, text="needle", title="Page", url="https://example.com/a", private=0):
        with self.db.conn() as c:
            return c.execute(
                "INSERT INTO captures(timestamp,app_name,window_title,url,ocr_text,source,is_private) "
                "VALUES (?,?,?,?,?,?,?)",
                (int(time.time()) - 60, "Chrome", title, url, text, "screen", private)).lastrowid

    def handoff(self, ids, **extra):
        return self.client.post("/api/capsules/handoff", headers=self.app, json={"capture_ids": ids, **extra})

    def as_agent(self, token, method, path, body=None):
        return self.client.request(method, path, json=body, headers={"Authorization": f"Bearer {token}"})

    def test_secrets_are_masked_in_every_field_and_format(self):
        secrets_seen = {
            "password": "password: hunter2secret", "json": '"api_key": "abc def ghi"',
            "env": "STRIPE_SECRET_KEY=whatever99", "french": "Mot de passe : azerty42",
            "bearer": "Bearer abc.def-123", "openai": "sk-proj-abcdefghijklmnop1234",
            "github": "ghp_abcdefghijklmnopqrstuvwxyz0123", "aws": "AKIAABCDEFGHIJKLMNOP",
            "jwt": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJl", "card": "4111 1111 1111 1111",
            "stripe": "whsec_abcdefghij", "grant": "oma_abcdefghijklmnopqrstuvwxyz", "login": "https://bob:letmein@host.test/x",
            "key": "-----BEGIN RSA PRIVATE KEY-----\nMIIEabc\n-----END RSA PRIVATE KEY-----",
        }
        capture = self.add("\n".join(secrets_seen.values()) + "\nvisible needle",
                           title="Console token=titlesecret1",
                           url="https://user:pw1@example.com/reset/token=pathsecret?key=querysecret#frag")
        capsule = self.client.post("/api/capsules", headers=self.app, json={"capture_ids": [capture]}).json()
        for rendered in (json.dumps(capsule["items"]), capsule["markdown"], capsule["json"]):
            for leaked in ("hunter2", "abc def", "ghi", "whatever99", "azerty42", "abc.def", "sk-proj", "ghp_",
                           "AKIA", "whsec", "eyJ", "4111", "oma_", "letmein", "MIIE", "titlesecret", "pathsecret",
                           "querysecret", "pw1", "frag"):
                self.assertNotIn(leaked, rendered)
            self.assertIn("visible needle", rendered)
        self.assertEqual(capsule["items"][0]["url"], "https://example.com/")

    def test_secret_straddling_the_cut_is_still_masked(self):
        text = "a " * 440 + "password=" + "Z" * 3000
        self.assertNotIn("Z", capsules.build_capsule([self.add(text)])["items"][0]["excerpt"])

    def test_ordinary_numeric_links_survive(self):
        url = "https://x.com/someone/status/1870000000000000000"
        self.assertEqual(capsules.build_capsule([self.add(url=url)])["items"][0]["url"], url)

    def test_private_and_missing_captures_are_left_out(self):
        public, private = self.add("public needle"), self.add("hidden needle", private=1)
        capsule = capsules.build_capsule([private, public, 999999])
        self.assertEqual([item["id"] for item in capsule["items"]], [public])
        self.assertEqual(capsule["omitted"], 2)
        self.assertNotIn("hidden", capsule["markdown"] + capsule["json"])
        empty = capsules.build_capsule([private])
        self.assertEqual((empty["items"], empty["markdown"], empty["json"]), ([], "", ""))

    def test_size_is_bounded_and_the_list_matches_the_content(self):
        ids = [self.add("é\n" * 5000, title=f"T{i} " + "x" * 400, url="https://example.com/" + "p" * 450)
               for i in range(100)]
        capsule = capsules.build_capsule(ids)
        self.assertLessEqual(len(capsule["markdown"]), capsules.MAX_CHARS)
        self.assertLessEqual(len(capsule["json"]), capsules.MAX_CHARS)
        self.assertEqual(len(json.loads(capsule["json"])["captures"]), len(capsule["items"]))
        self.assertEqual(len(capsule["items"]) + capsule["omitted"], 100)
        self.assertEqual(self.client.post("/api/capsules", headers=self.app,
                                          json={"capture_ids": list(range(1, 102))}).status_code, 422)

    def test_excerpt_follows_the_query_without_storing_it(self):
        capture = self.add("menu " * 1000 + "the needle passage")
        capsule = capsules.build_capsule([capture], "needle zebraquery")
        self.assertIn("needle passage", capsule["items"][0]["excerpt"])
        self.assertNotIn("zebraquery", capsule["markdown"] + capsule["json"])

    def test_handoff_reads_only_the_chosen_captures(self):
        chosen, other = self.add("needle chosen"), self.add("needle other")
        grant = self.handoff([chosen]).json()
        self.assertAlmostEqual(grant["expires_at"], time.time() + 3600, delta=5)
        stored = agent_grants.find_grant(grant["token"])
        self.assertEqual((stored["scopes"], stored["source_ids"]), (["context.read"], [chosen]))
        pack = self.as_agent(grant["token"], "POST", "/api/insights/context-pack", {"query": "needle"})
        self.assertEqual([item["id"] for item in pack.json()["memories"]], [chosen])
        recent = self.as_agent(grant["token"], "GET", "/api/agent-data/recent").json()
        self.assertEqual([item["id"] for item in recent["captures"]], [chosen])
        for method, path, body in (("POST", "/api/capsules", {"capture_ids": [other]}),
                                   ("POST", "/api/capsules/handoff", {"capture_ids": [other]}),
                                   ("DELETE", f"/api/capsules/handoff/{grant['id']}", None),
                                   ("GET", "/api/memory", None), ("GET", "/api/agents", None),
                                   ("POST", "/api/search", {"query": "needle"})):
            self.assertEqual(self.as_agent(grant["token"], method, path, body).status_code, 403, path)

    def test_handoff_cannot_be_widened(self):
        public, private = self.add(), self.add(private=1)
        for ids, extra, status in (([], {}, 422), ([private], {}, 400), ([public, 999999], {}, 400),
                                   ([public], {"seconds": 604800}, 400), ([public], {"scopes": ["memory.read"]}, 422)):
            self.assertEqual(self.handoff(ids, **extra).status_code, status, (ids, extra))
        with self.assertRaises(ValueError):
            capsules.create_handoff([])
        self.assertEqual(agent_grants.list_grants(), [])

    def test_expired_access_is_refused_and_listed_as_expired(self):
        grant = self.handoff([self.add()], seconds=900).json()
        self.assertFalse(agent_grants.list_grants()[0]["expired"])
        with self.db.conn() as c:
            c.execute("UPDATE agent_grants SET expires_at=?", (int(time.time()),))
        self.assertIsNone(agent_grants.find_grant(grant["token"]))
        self.assertEqual(self.as_agent(grant["token"], "GET", "/api/agent-data/recent").status_code, 401)
        listed = self.client.get("/api/agents", headers=self.app).json()["agents"][0]
        self.assertTrue(listed["expired"])
        with self.assertRaisesRegex(ValueError, "future"):
            agent_grants.create_grant("Late", ["context.read"], expires_at=int(time.time()) - 1)

    def test_revocation_is_immediate_and_limited_to_handoffs(self):
        capture = self.add()
        grant = self.handoff([capture]).json()
        permanent = agent_grants.create_grant("Permanent", ["context.read"], source_ids=[capture])
        delete = lambda grant_id: self.client.delete(f"/api/capsules/handoff/{grant_id}", headers=self.app).status_code
        self.assertEqual(delete(permanent["id"]), 404)
        self.assertIsNotNone(agent_grants.find_grant(permanent["token"]))
        self.assertEqual(delete(grant["id"]), 200)
        self.assertEqual(self.as_agent(grant["token"], "GET", "/api/agent-data/recent").status_code, 401)
        self.assertEqual(delete(grant["id"]), 404)

    def test_agents_and_capsules_mask_the_same_secrets(self):
        from memory_broker import _safe_excerpt, _safe_url
        for secret in ("sk-proj-Ab3dE5fG7hJ9kL1mN3pQ5r", "ghp_Ab3dE5fG7hJ9kL1mN3pQ5rS7tU9vW1xY3zA5",
                       "oma_Ab3dE5fG7hJ9kL1mN3pQ5rS7", "mot de passe : Tr0ub4dor&3"):
            value = secret.split(" : ")[-1]
            self.assertNotIn(value, _safe_excerpt(f"Note {secret} fin", 900))
            # Cut in the middle of the secret: its beginning must not remain either.
            self.assertNotIn(value[:8], _safe_excerpt(f"Note {secret} fin", 16))
        self.assertEqual(_safe_url("https://x.io/reset/ghp_Ab3dE5fG7hJ9kL1mN3pQ5rS7tU9vW1xY3zA5?a=1"), "https://x.io/")
        self.assertEqual(_safe_url("https://x.io/a/12345678901234?a=1"), "https://x.io/a/12345678901234")


if __name__ == "__main__":
    unittest.main()
