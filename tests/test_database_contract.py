"""Foundation contracts using only Python's standard library."""
import os
from contextlib import closing
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "daemon"))
_IMPORT_DATA = tempfile.TemporaryDirectory(dir=ROOT / "tests")
assert Path(_IMPORT_DATA.name).resolve().is_relative_to(ROOT.resolve())
os.environ["RESEEN_DATA"] = _IMPORT_DATA.name

import db as db_module
import privacy as privacy_module
import find as find_module
import recall as recall_module
import memory_broker as broker_module
import embeddings as embeddings_module
import agent_grants as grants_module
import memory_objects as memories_module
import memory_changes as changes_module
import projects as projects_module
import agent_data as agent_data_module
import agent_answer as answer_module
import agent_ingest as agent_ingest_module
import config as config_module
import backup_verification as backup_module
from ingest_metadata import build_ingest_metadata, source_allowed_for_role
from connectors.base import BaseConnector
import time
from datetime import datetime


class DatabaseContract(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / "tests")
        self.assertTrue(Path(self.temp.name).resolve().is_relative_to(ROOT.resolve()))
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.captures = self.root / "captures"
        self.captures.mkdir()
        patch_db = patch.object(db_module, "DB_PATH", self.root / "memory.db")
        patch_files = patch.object(db_module, "CAPTURES_DIR", self.captures)
        patch_db.start()
        patch_files.start()
        self.addCleanup(patch_files.stop)
        self.addCleanup(patch_db.stop)
        self.db = db_module.Database()
        for module in (find_module, recall_module):   # what every search goes through
            patcher = patch.object(module, "db", self.db)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_v6_adds_grant_expiry_and_image_vectors_that_follow_their_capture(self):
        with self.db.conn() as c:
            c.execute("DROP TABLE visual_embeddings")
            c.execute("ALTER TABLE agent_grants DROP COLUMN expires_at")
            c.execute("PRAGMA user_version=5")
        upgraded = db_module.Database()
        capture_id = self._capture()
        with upgraded.conn() as c:
            self.assertEqual(c.execute("PRAGMA user_version").fetchone()[0], db_module.SUPPORTED_SCHEMA_VERSION)
            self.assertIn("expires_at", {row[1] for row in c.execute("PRAGMA table_info(agent_grants)")})
            c.execute("INSERT INTO visual_embeddings VALUES (?,?,?)", (capture_id, "test", b"x"))
        upgraded.delete_capture(capture_id)
        with upgraded.conn() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM visual_embeddings").fetchone()[0], 0)
            c.execute("DROP TABLE visual_embeddings")
        with self.assertRaisesRegex(RuntimeError, "visual_embeddings"):
            db_module.Database()

    def _capture(self, image_path=""):
        with self.db.conn() as c:
            return c.execute(
                "INSERT INTO captures(timestamp,ocr_text,image_path) VALUES (?,?,?)",
                (100, "foundation evidence", image_path),
            ).lastrowid

    def test_embedding_status_never_downloads_or_loads_a_model(self):
        with patch.multiple(embeddings_module, _model=None, _model_name=None, _resting=False), \
             patch.object(embeddings_module, "_get_model", side_effect=AssertionError("model loaded")):
            self.assertFalse(embeddings_module.is_available())
            self.assertEqual(embeddings_module.get_model_name(), "unavailable")

    def test_new_install_requires_explicit_screen_and_file_capture(self):
        self.assertFalse(config_module.DEFAULTS["capture_enabled"])
        self.assertFalse(config_module.DEFAULTS["connector_file_enabled"])

    def test_agent_change_proposals_need_review_and_reject_stale_versions(self):
        capture_id = self._capture()
        with patch.object(memories_module, "db", self.db), \
             patch.object(changes_module, "db", self.db), \
             patch.object(grants_module, "db", self.db):
            original = memories_module.propose_memory(
                "project", "Original", "Original body", [capture_id])
            memory_id = memories_module.review_proposal(original["id"], True)["memory_id"]
            grant = {"source_ids": [capture_id], "source_types": [],
                     "project_ids": [], "not_before": None}
            self.assertEqual(grants_module.required_scope(
                "POST", "/api/memory/change-proposals"), "memory.propose")
            self.assertIsNone(grants_module.required_scope(
                "POST", "/api/memory/change-proposals/1/accept"))
            suggested = changes_module.propose_change(
                memory_id, 1, "correct", "Corrected", "Corrected body",
                "Evidence clarifies the statement", "agent:test", grant)
            self.assertNotIn("memory", suggested)
            self.assertEqual(memories_module.get_memory(memory_id)["title"], "Original")
            changes_module.review_change(suggested["id"], True)
            updated = memories_module.get_memory(memory_id)
            self.assertEqual((updated["title"], updated["version"]), ("Corrected", 2))
            self.assertEqual(updated["revisions"][0]["evidence_sources"][0]["id"], capture_id)
            with self.assertRaisesRegex(ValueError, "Pending"):
                changes_module.review_change(suggested["id"], True)
            stale = changes_module.propose_change(
                memory_id, 2, "retract", "Corrected", "Corrected body",
                "Evidence disputed", "agent:test", grant)
            memories_module.revise_memory(
                memory_id, 2, "Human edit", "Corrected body", "active", "Manual review")
            with self.assertRaisesRegex(ValueError, "changed"):
                changes_module.review_change(stale["id"], True)
            changes_module.review_change(stale["id"], False)
            with self.assertRaisesRegex(ValueError, "outside the agent grant"):
                changes_module.propose_change(
                    memory_id, 3, "correct", "Denied", "Body", "No access", "agent:test",
                    {**grant, "source_ids": [999999]})

    def test_change_approval_rechecks_private_evidence(self):
        capture_id = self._capture()
        with patch.object(memories_module, "db", self.db), \
             patch.object(changes_module, "db", self.db):
            original = memories_module.propose_memory(
                "project", "Original", "Body", [capture_id])
            memory_id = memories_module.review_proposal(original["id"], True)["memory_id"]
            change = changes_module.propose_change(
                memory_id, 1, "retract", "Original", "Body", "Incorrect", "agent:test")
            with self.db.conn() as c:
                c.execute("UPDATE captures SET is_private=1 WHERE id=?", (capture_id,))
            with self.assertRaisesRegex(ValueError, "evidence changed"):
                changes_module.review_change(change["id"], True)
            self.assertEqual(memories_module.get_memory(memory_id)["status"], "active")

    def test_approved_retraction_is_versioned_and_source_deletion_removes_proposals(self):
        capture_id = self._capture()
        with patch.object(memories_module, "db", self.db), \
             patch.object(changes_module, "db", self.db):
            original = memories_module.propose_memory(
                "project", "Original", "Body", [capture_id])
            memory_id = memories_module.review_proposal(original["id"], True)["memory_id"]
            change = changes_module.propose_change(
                memory_id, 1, "retract", "Original", "Body", "False claim", "agent:test")
            changes_module.review_change(change["id"], True)
            memory = memories_module.get_memory(memory_id)
            self.assertEqual((memory["status"], memory["version"]), ("retracted", 2))
            self.assertEqual(memory["revisions"][0]["reason"], "False claim")
            with self.db.conn() as c:
                c.execute("DELETE FROM captures WHERE id=?", (capture_id,))
            self.assertIsNone(changes_module.get_change(change["id"]))
            self.assertIsNone(memories_module.get_memory(memory_id))

    def test_settings_of_removed_connections_leave_the_file(self):
        path = self.root / "settings.json"
        path.write_text('{"connector_email_password":"old","connector_caldav_url":"x","connector_audio_enabled":true,'
                        '"connector_file_enabled":true,"theme":"light"}', encoding="utf-8")
        settings = config_module.Config(path)
        settings.set("theme", "dark")
        for kept in (path.read_text(encoding="utf-8"), str(settings.all())):
            self.assertNotRegex(kept, "email|caldav|audio")
        self.assertTrue(settings.get("connector_file_enabled"))

    def test_capture_deletion_removes_derived_data_and_image(self):
        image = self.captures / "one.webp"
        image.write_bytes(b"test image")
        capture_id = self._capture(str(image))
        with self.db.conn() as c:
            c.execute("INSERT INTO embedding_chunks(capture_id,chunk_idx,chunk_text) VALUES (?,0,'chunk')", (capture_id,))
            proposal_id = c.execute(
                "INSERT INTO memory_proposals(kind,title,body,proposed_by,state) "
                "VALUES ('project','Goal','Body','test','accepted')"
            ).lastrowid
            c.execute("INSERT INTO memory_proposal_evidence(proposal_id,capture_id) VALUES (?,?)",
                      (proposal_id, capture_id))
            memory_id = c.execute(
                "INSERT INTO memory_objects(kind,title,body,created_from_proposal) "
                "VALUES ('project','Goal','Body',?)", (proposal_id,)
            ).lastrowid
            c.execute("INSERT INTO memory_evidence(memory_id,capture_id) VALUES (?,?)",
                      (memory_id, capture_id))
            c.execute("INSERT INTO memory_revisions(memory_id,version,title,body,status,reason) "
                      "VALUES (?,1,'Goal','Body','active','approved')", (memory_id,))
            c.execute("INSERT INTO resume_notes(source_id,goal) VALUES (?,'Goal')", (capture_id,))
            c.execute("INSERT INTO memory_feedback(context_key,capture_id,action) "
                      "VALUES ('context',?,'useful')", (capture_id,))
        self.assertEqual(len(self.db.search_fts("foundation")), 1)
        self.db.delete_capture(capture_id)
        self.assertFalse(image.exists())
        self.assertFalse(self.db.search_fts("foundation"))
        with self.db.conn() as c:
            for table in ("embedding_chunks", "memory_proposals", "memory_objects",
                          "memory_revisions", "resume_notes", "memory_feedback"):
                self.assertEqual(c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0, table)

    def test_memory_review_audit_flags_evidence_without_changing_memories(self):
        now = 2_000_000_000
        cases = [
            ("old", now - 100 * 86400, 0, "original passage", "original passage", ["old_evidence"]),
            ("private", now - 86400, 1, "private passage", "private passage", ["private_evidence"]),
            ("changed", now - 86400, 0, "current passage", "former passage", ["quote_changed"]),
            ("current", now - 86400, 0, "current passage", "current passage", []),
        ]
        ids = {}
        with self.db.conn() as c:
            for title, timestamp, private, content, quote, _ in cases:
                capture_id = c.execute(
                    "INSERT INTO captures(timestamp,ocr_text,is_private) VALUES (?,?,?)",
                    (timestamp, content, private),
                ).lastrowid
                memory_id = c.execute(
                    "INSERT INTO memory_objects(kind,title,body) VALUES ('project',?,'Body')",
                    (title,),
                ).lastrowid
                c.execute(
                    "INSERT INTO memory_evidence(memory_id,capture_id,quote) VALUES (?,?,?)",
                    (memory_id, capture_id, quote),
                )
                ids[title] = memory_id
        with patch.object(memories_module, "db", self.db), \
             patch.object(memories_module.time, "time", return_value=now):
            result = memories_module.review_evidence(now_ts=now)
            with self.assertRaises(ValueError):
                memories_module.review_evidence(stale_after_days=0, now_ts=now)
            listed = {item["title"]: item for item in memories_module.list_memories()}
            detail = memories_module.get_memory(ids["changed"])
        self.assertEqual(result["scanned"], 4)
        self.assertFalse(result["truncated"])
        found = {item["title"]: item for item in result["items"]}
        self.assertEqual(set(found), {"old", "private", "changed"})
        for title, _, _, _, _, expected_signals in cases:
            self.assertEqual(listed[title]["review_signals"], expected_signals)
            if expected_signals:
                self.assertEqual(found[title]["signals"], expected_signals)
                self.assertEqual(found[title]["memory_id"], ids[title])
        self.assertEqual(detail["review_signals"], ["quote_changed"])
        self.assertNotIn("quote_changed", detail["sources"][0])
        with self.db.conn() as c:
            self.assertEqual(c.execute(
                "SELECT COUNT(*) FROM memory_objects WHERE status='active'"
            ).fetchone()[0], 4)

    def test_evidence_repair_preserves_revisions_and_forgets_deleted_old_source(self):
        old = self._capture()
        with self.db.conn() as c:
            replacement = c.execute(
                "INSERT INTO captures(timestamp,ocr_text) VALUES (200,'replacement fact')"
            ).lastrowid
            private = c.execute(
                "INSERT INTO captures(timestamp,ocr_text,is_private) "
                "VALUES (200,'private fact',1)"
            ).lastrowid
        with patch.object(memories_module, "db", self.db):
            proposal = memories_module.propose_memory(
                "project", "Goal", "Evidence-backed goal", [old],
                source_quotes={old: "foundation evidence"})
            memory_id = memories_module.review_proposal(proposal["id"], True)["memory_id"]
            original = memories_module.get_memory(memory_id)
            self.assertEqual(original["revisions"][0]["evidence_count"], 1)
            with self.assertRaisesRegex(ValueError, "quoted passage"):
                memories_module.replace_memory_evidence(
                    memory_id, 1, [replacement], {replacement: "wrong quote"}, "Updated source")
            with self.assertRaisesRegex(ValueError, "unavailable"):
                memories_module.replace_memory_evidence(
                    memory_id, 1, [private], {}, "Updated source")
            updated = memories_module.replace_memory_evidence(
                memory_id, 1, [replacement], {replacement: "replacement fact"},
                "Replaced outdated capture")
            self.assertEqual(updated["version"], 2)
            self.assertEqual([source["id"] for source in updated["sources"]], [replacement])
            self.assertEqual([source["id"] for source in updated["revisions"][1]["evidence_sources"]], [old])
            with self.assertRaisesRegex(ValueError, "unchanged"):
                memories_module.replace_memory_evidence(
                    memory_id, 2, [replacement], {replacement: "replacement fact"},
                    "No actual change")
            revised = memories_module.revise_memory(
                memory_id, 2, "Goal", "Updated goal", "active", "Clarified wording")
            self.assertEqual(revised["version"], 3)
            self.assertEqual([source["id"] for source in revised["revisions"][0]["evidence_sources"]],
                             [replacement])
            with self.assertRaisesRegex(ValueError, "changed since"):
                memories_module.replace_memory_evidence(
                    memory_id, 1, [old], {}, "Stale edit")
            self.db.delete_capture(old)
            surviving = memories_module.get_memory(memory_id)
            self.assertEqual(surviving["revisions"][2]["evidence_count"], 1)
            self.assertEqual(surviving["revisions"][2]["evidence_sources"], [])
            self.assertNotIn("foundation evidence", str(surviving))
            self.assertIsNone(grants_module.required_scope("PATCH", f"/api/memory/{memory_id}/evidence"))
            self.db.delete_capture(replacement)
            self.assertIsNone(memories_module.get_memory(memory_id))

    def test_acceptance_rechecks_proposal_evidence(self):
        source_id = self._capture()
        with patch.object(memories_module, "db", self.db):
            proposal = memories_module.propose_memory(
                "project", "Goal", "Body", [source_id],
                source_quotes={source_id: "foundation evidence"})
            with self.db.conn() as c:
                c.execute("UPDATE captures SET ocr_text='changed text' WHERE id=?", (source_id,))
            with self.assertRaisesRegex(ValueError, "evidence changed"):
                memories_module.review_proposal(proposal["id"], True)
            with self.db.conn() as c:
                c.execute("UPDATE captures SET ocr_text='foundation evidence',is_private=1 "
                          "WHERE id=?", (source_id,))
            with self.assertRaisesRegex(ValueError, "evidence changed"):
                memories_module.review_proposal(proposal["id"], True)
            self.assertEqual(memories_module.get_proposal(proposal["id"])["state"], "pending")

    def test_deletion_never_unlinks_outside_managed_capture_directory(self):
        outside = self.root / "outside.txt"
        outside.write_text("keep me", encoding="utf-8")
        capture_id = self._capture(str(outside))
        self.db.delete_capture(capture_id)
        self.assertTrue(outside.exists())
        with self.db.conn() as c:
            pending = c.execute("SELECT error FROM file_deletion_queue WHERE path=?",
                                (str(outside),)).fetchone()
        self.assertIn("outside managed", pending["error"])

    def test_purge_clears_content_and_retries_file_removal(self):
        image = self.captures / "purge.webp"
        image.write_bytes(b"image")
        capture_id = self._capture(str(image))
        with self.db.conn() as c:
            c.execute("INSERT INTO clipboard_entries(timestamp,content) VALUES (100,'secret')")
            c.execute("INSERT INTO agent_access_log(method,path,allowed) VALUES ('GET','/api/memory',1)")
            project_id = c.execute("INSERT INTO projects(name) VALUES ('Private project')").lastrowid
            c.execute("INSERT INTO project_captures(project_id,capture_id) VALUES (?,?)",
                      (project_id, capture_id))
        with self.db.conn() as c:
            c.execute("CREATE TABLE context_switches (to_app TEXT)")
            c.execute("INSERT INTO context_switches VALUES ('Slack')")
        result = self.db.purge_all()
        with self.db.conn() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM context_switches").fetchone()[0], 0)
        self.assertEqual(result["pending_file_deletions"], 0)
        self.assertFalse(image.exists())
        with self.db.conn() as c:
            for table in ("captures", "clipboard_entries", "agent_access_log",
                          "projects", "project_captures"):
                self.assertEqual(c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0)
        self.assertFalse(self.db.search_fts("foundation"))

    def test_private_capture_never_enters_fts_index(self):
        with self.db.conn() as c:
            capture_id = c.execute(
                "INSERT INTO captures(timestamp,ocr_text,is_private) VALUES (100,'hiddenneedle',1)"
            ).lastrowid
            indexed = c.execute(
                "SELECT rowid FROM captures_fts WHERE captures_fts MATCH 'hiddenneedle'"
            ).fetchall()
        self.assertFalse(indexed)
        with self.db.conn() as c:
            c.execute("UPDATE captures SET is_private=0 WHERE id=?", (capture_id,))
            self.assertEqual(len(c.execute(
                "SELECT rowid FROM captures_fts WHERE captures_fts MATCH 'hiddenneedle'"
            ).fetchall()), 1)
            c.execute("UPDATE captures SET is_private=1 WHERE id=?", (capture_id,))
            self.assertFalse(c.execute(
                "SELECT rowid FROM captures_fts WHERE captures_fts MATCH 'hiddenneedle'"
            ).fetchall())

    def test_semantic_cache_follows_privacy_swap_with_unchanged_public_count(self):
        vector = db_module.encode_vector([1.0, 0.0])
        with self.db.conn() as c:
            first = c.execute(
                "INSERT INTO captures(timestamp,ocr_text,embedding,is_private) "
                "VALUES (100,'first',?,0)", (vector,),
            ).lastrowid
            second = c.execute(
                "INSERT INTO captures(timestamp,ocr_text,embedding,is_private) "
                "VALUES (100,'second',?,1)", (vector,),
            ).lastrowid
        self.assertEqual([item["id"] for item in self.db.semantic_search([1.0, 0.0])], [first])
        with self.db.conn() as c:
            c.execute("UPDATE captures SET is_private=1 WHERE id=?", (first,))
            c.execute("UPDATE captures SET is_private=0 WHERE id=?", (second,))
        self.assertEqual([item["id"] for item in self.db.semantic_search([1.0, 0.0])], [second])

    def test_semantic_app_filter_applies_before_result_limit(self):
        with self.db.conn() as c:
            c.execute(
                "INSERT INTO captures(timestamp,app_name,ocr_text,embedding,is_private) "
                "VALUES (200,'Browser','other',?,0)",
                (db_module.encode_vector([1.0, 0.0]),),
            )
            wanted = c.execute(
                "INSERT INTO captures(timestamp,app_name,ocr_text,embedding,is_private) "
                "VALUES (100,'Reader','wanted',?,0)",
                (db_module.encode_vector([0.8, 0.2]),),
            ).lastrowid
        results = self.db.semantic_search([1.0, 0.0], limit=1, app_filter="reader",
                                          start_ts=50, end_ts=150)
        self.assertEqual([item["id"] for item in results], [wanted])

    def test_old_fts_index_is_rebuilt_without_private_rows(self):
        with self.db.conn() as c:
            capture_id = c.execute(
                "INSERT INTO captures(timestamp,ocr_text,is_private) VALUES (100,'privatelegacy',1)"
            ).lastrowid
            c.execute(
                "INSERT INTO captures_fts(rowid,ocr_text) VALUES (?,?)",
                (capture_id, "privatelegacy"),
            )
            c.execute("PRAGMA user_version=0")
        reopened = db_module.Database()
        with reopened.conn() as c:
            self.assertFalse(c.execute(
                "SELECT rowid FROM captures_fts WHERE captures_fts MATCH 'privatelegacy'"
            ).fetchall())
            self.assertEqual(c.execute("PRAGMA user_version").fetchone()[0], db_module.SUPPORTED_SCHEMA_VERSION)

    def test_agent_source_allowlist_migrates_from_v1(self):
        with self.db.conn() as c:
            c.execute("ALTER TABLE agent_grants DROP COLUMN source_ids")
            c.execute("PRAGMA user_version=1")
        reopened = db_module.Database()
        with reopened.conn() as c:
            columns = {row["name"] for row in c.execute("PRAGMA table_info(agent_grants)")}
            self.assertIn("source_ids", columns)
            self.assertEqual(c.execute("PRAGMA user_version").fetchone()[0], db_module.SUPPORTED_SCHEMA_VERSION)
        reopened._upgrade()

    def test_project_schema_migrates_from_v2(self):
        with self.db.conn() as c:
            c.execute("ALTER TABLE agent_grants DROP COLUMN project_ids")
            c.execute("DROP TABLE project_captures")
            c.execute("DROP TABLE projects")
            c.execute("PRAGMA user_version=2")
        reopened = db_module.Database()
        with reopened.conn() as c:
            self.assertIn("project_ids", {row["name"] for row in c.execute("PRAGMA table_info(agent_grants)")})
            self.assertTrue(c.execute("SELECT 1 FROM sqlite_master WHERE name='projects'").fetchone())
            self.assertEqual(c.execute("PRAGMA user_version").fetchone()[0], db_module.SUPPORTED_SCHEMA_VERSION)
        reopened._upgrade()

    def test_revision_evidence_migrates_from_v3_without_inventing_older_history(self):
        capture_id = self._capture()
        with self.db.conn() as c:
            memory_id = c.execute(
                "INSERT INTO memory_objects(kind,title,body) VALUES ('project','Goal','Body')"
            ).lastrowid
            c.execute("INSERT INTO memory_evidence(memory_id,capture_id,quote) VALUES (?,?,?)",
                      (memory_id, capture_id, "foundation evidence"))
            c.executemany(
                "INSERT INTO memory_revisions(memory_id,version,title,body,status,reason) "
                "VALUES (?,?, 'Goal','Body','active','Earlier version')",
                [(memory_id, 1), (memory_id, 2)],
            )
            c.execute("DROP TABLE memory_revision_evidence")
            c.execute("ALTER TABLE memory_revisions DROP COLUMN evidence_count")
            c.execute("PRAGMA user_version=3")
        reopened = db_module.Database()
        with reopened.conn() as c:
            self.assertEqual(c.execute("PRAGMA user_version").fetchone()[0], db_module.SUPPORTED_SCHEMA_VERSION)
            rows = c.execute(
                "SELECT version,evidence_count FROM memory_revisions WHERE memory_id=? "
                "ORDER BY version", (memory_id,),
            ).fetchall()
            self.assertEqual([(r["version"], r["evidence_count"]) for r in rows],
                             [(1, None), (2, 1)])
            self.assertEqual(c.execute(
                "SELECT capture_id,quote FROM memory_revision_evidence "
                "WHERE memory_id=? AND version=2", (memory_id,),
            ).fetchone()["quote"], "foundation evidence")
        reopened._upgrade()

    def test_current_v4_missing_revision_evidence_is_rejected_before_repair(self):
        with self.db.conn() as c:
            c.execute("DROP TABLE memory_revision_evidence")
        with self.assertRaisesRegex(RuntimeError, "memory_revision_evidence"):
            db_module.Database()

    def test_change_proposal_schema_migrates_from_v4_and_detects_damage(self):
        with self.db.conn() as c:
            c.execute("DROP TABLE memory_change_proposals")
            c.execute("PRAGMA user_version=4")
        reopened = db_module.Database()
        with reopened.conn() as c:
            self.assertEqual(c.execute("PRAGMA user_version").fetchone()[0], db_module.SUPPORTED_SCHEMA_VERSION)
            self.assertTrue(c.execute("SELECT 1 FROM sqlite_master "
                                      "WHERE type='table' AND name='memory_change_proposals'").fetchone())
            c.execute("DROP TABLE memory_change_proposals")
        with self.assertRaisesRegex(RuntimeError, "memory_change_proposals"):
            db_module.Database()

    def test_file_queue_retries_on_restart(self):
        image = self.captures / "retry.webp"
        image.write_bytes(b"image")
        with self.db.conn() as c:
            c.execute("INSERT INTO file_deletion_queue(path) VALUES (?)", (str(image),))
        db_module.Database()
        self.assertFalse(image.exists())
        with self.db.conn() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM file_deletion_queue").fetchone()[0], 0)

    def test_live_sqlite_snapshot_roundtrip_restores_data_and_cleans_temp_files(self):
        capture_id = self._capture()
        result = backup_module.verify_backup_roundtrip(self.db.path, self.root)
        self.assertTrue(result["verified"])
        self.assertEqual(result["schema_version"], db_module.SUPPORTED_SCHEMA_VERSION)
        self.assertEqual(result["counts"]["captures"], 1)
        self.assertEqual(self.db.get_capture(capture_id)["id"], capture_id)
        self.assertFalse(list(self.root.glob("tmp*/snapshot.db")))
        self.assertFalse(list(self.root.glob("tmp*/restored.db")))

    def test_snapshot_verification_rejects_broken_foreign_keys(self):
        with closing(db_module.vault.connect(self.db.path)) as connection:
            connection.execute("INSERT INTO embedding_chunks(capture_id,chunk_idx,chunk_text) "
                               "VALUES (999999,0,'orphan')")
            connection.commit()
        with self.assertRaisesRegex(RuntimeError, "foreign key check failed"):
            backup_module.verify_backup_roundtrip(self.db.path, self.root)
        self.assertFalse(list(self.root.glob("tmp*/snapshot.db")))

    def test_migrations_are_idempotent_and_fail_if_schema_is_broken(self):
        self.db._upgrade()
        self.db._upgrade()
        with self.db.conn() as c:
            c.execute("DROP TABLE memory_evidence")
        with self.assertRaisesRegex(RuntimeError, "Missing Reseen schema objects: memory_evidence"):
            db_module.Database()

    def test_newer_database_version_is_rejected_without_modification(self):
        with self.db.conn() as c:
            c.execute("PRAGMA user_version=99")
        with self.assertRaisesRegex(RuntimeError, "newer than supported"):
            db_module.Database()
        with self.db.conn() as c:
            self.assertEqual(c.execute("PRAGMA user_version").fetchone()[0], 99)

    def test_current_database_missing_column_is_not_silently_repaired(self):
        with self.db.conn() as c:
            c.execute("ALTER TABLE agent_grants DROP COLUMN source_ids")
        with self.assertRaisesRegex(RuntimeError, "Missing Reseen columns in agent_grants: source_ids"):
            db_module.Database()

    def test_current_database_missing_privacy_trigger_is_not_repaired(self):
        with self.db.conn() as c:
            c.execute("DROP TRIGGER captures_au")
        with self.assertRaisesRegex(RuntimeError, "Missing Reseen schema objects: captures_au"):
            db_module.Database()

    def test_screen_privacy_corpus_fails_closed(self):
        settings = {
            "private_mode": False,
            "blacklisted_apps": ["Vault"],
            "blacklisted_urls": ["bank.example"],
        }
        with patch.object(privacy_module, "db", self.db), \
             patch.object(privacy_module.config, "get",
                          side_effect=lambda key, default=None: settings.get(key, default)):
            self.db.add_privacy_zone("keyword", "confidential-project")
            engine = privacy_module.PrivacyEngine()
            safe = ("Editor", "Working notes", "https://example.org", "Ordinary project notes")
            self.assertTrue(engine.should_store_screen(*safe))
            corpus = [
                ("Vault", safe[1], safe[2], safe[3], "", ""),
                (safe[0], safe[1], "https://bank.example/account", safe[3], "", ""),
                (safe[0], "confidential-project", safe[2], safe[3], "", ""),
                (safe[0], safe[1], safe[2], "", "", ""),
                (safe[0], safe[1], safe[2], "password: hunter2", "", ""),
                (*safe, "token: " + "a" * 32, ""),
                (*safe, "", "confidential-project details"),
            ]
            for row in corpus:
                with self.subTest(row=row[:3]):
                    self.assertFalse(engine.should_store_screen(*row))
            engine.private_mode = True
            self.assertFalse(engine.should_store_screen(*safe))

    def test_agent_context_excludes_private_legacy_capture_and_masks_secrets(self):
        now = int(time.time())
        with self.db.conn() as c:
            visible_id = c.execute(
                "INSERT INTO captures(timestamp,ocr_text,window_title,url,is_private) VALUES (?,?,?,?,0)",
                (now, "researchneedle token: " + "a" * 32,
                 "Research notes", "https://example.org/page?secret=legacy"),
            ).lastrowid
            c.execute(
                "INSERT INTO captures(timestamp,ocr_text,window_title,is_private) VALUES (?,?,?,1)",
                (now, "researchneedle privatelegacy", "Private notes"),
            )
        with patch.object(broker_module, "db", self.db), \
             patch.object(find_module, "embed_text", return_value=None):
            pack = broker_module.build_context_pack("researchneedle")
        self.assertEqual([item["id"] for item in pack["memories"]], [visible_id])
        self.assertNotIn("privatelegacy", str(pack))
        self.assertNotIn("a" * 32, str(pack))
        self.assertNotIn("secret=legacy", str(pack))

    def test_ingestion_metadata_cannot_override_privacy_fields(self):
        metadata = build_ingest_metadata(
            "browser", "Browser", "Private banking page", "https://bank.example/account",
            ["finance"], 123, {"url": "https://safe.example", "app_name": "Editor",
                               "source_type": "file", "note": "ordinary note"})
        self.assertEqual(metadata["url"], "https://bank.example/account")
        self.assertEqual(metadata["app_name"], "Browser")
        self.assertEqual(metadata["source_type"], "browser")
        self.assertEqual(metadata["note"], "ordinary note")
        self.assertTrue(source_allowed_for_role("ingest", "browser"))
        self.assertTrue(source_allowed_for_role("ingest", "youtube"))
        self.assertFalse(source_allowed_for_role("ingest", "screen"))
        self.assertFalse(source_allowed_for_role("ingest", "email"))
        self.assertTrue(source_allowed_for_role("app", "file"))

    def test_connector_rejects_private_url_and_sensitive_metadata(self):
        class SampleConnector(BaseConnector):
            def is_available(self):
                return True

        settings = {"private_mode": False, "blacklisted_apps": [],
                    "blacklisted_urls": ["bank.example"]}
        with patch.object(privacy_module, "db", self.db), \
             patch.object(privacy_module.config, "get",
                          side_effect=lambda key, default=None: settings.get(key, default)):
            engine = privacy_module.PrivacyEngine()
            with patch.object(privacy_module, "privacy_engine", engine):
                connector = SampleConnector()
                content = "Notes from an ordinary public research page."
                blocked = {"app_name": "Browser", "title": "Account page",
                           "url": "https://bank.example/account", "source_type": "browser"}
                self.assertIsNone(connector.ingest(content, blocked))
                sensitive = {"app_name": "Browser", "title": "Research notes",
                             "url": "https://example.org", "source_type": "browser",
                             "extra": "password: hunter2"}
                self.assertIsNone(connector.ingest(content, sensitive))
                structured_secret = {"app_name": "Browser", "title": "Research notes",
                                     "url": "https://example.org", "source_type": "browser",
                                     "headers": {"api_key": "synthetic-secret-value"}}
                self.assertIsNone(connector.ingest(content, structured_secret))
                with self.db.conn() as c:
                    self.assertEqual(c.execute("SELECT COUNT(*) FROM captures").fetchone()[0], 0)

    def test_agent_capture_allowlist_covers_context_memory_and_proposals(self):
        now = int(time.time())
        with self.db.conn() as c:
            first = c.execute(
                "INSERT INTO captures(timestamp,ocr_text,source) VALUES (?,?,?)",
                (now, "projectneedle allowed", "browser"),
            ).lastrowid
            second = c.execute(
                "INSERT INTO captures(timestamp,ocr_text,source) VALUES (?,?,?)",
                (now, "projectneedle restricted", "browser"),
            ).lastrowid
            c.execute("UPDATE captures SET embedding=? WHERE id IN (?,?)",
                      (db_module.encode_vector([1.0, 0.0]), first, second))
        with patch.object(grants_module, "db", self.db), \
             patch.object(broker_module, "db", self.db), \
             patch.object(find_module, "embed_text", return_value=None), \
             patch.object(memories_module, "db", self.db):
            with self.assertRaisesRegex(ValueError, "unavailable"):
                grants_module.create_grant("Bad", ["context.read"], source_ids=[999999])
            created = grants_module.create_grant(
                "Project helper", ["context.read", "memory.read", "memory.propose"],
                source_ids=[first],
            )
            grant = grants_module.find_grant(created["token"])
            self.assertEqual(grant["source_ids"], [first])
            self.assertTrue(grants_module.capture_allowed(self.db.get_capture(first), grant))
            self.assertFalse(grants_module.capture_allowed(self.db.get_capture(second), grant))
            pack = broker_module.build_context_pack("projectneedle", allowed_source_ids=grant["source_ids"])
            self.assertEqual([item["id"] for item in pack["memories"]], [first])
            self.assertEqual([item["id"] for item in self.db.semantic_search(
                [1.0, 0.0], allowed_ids=[first])], [first])
            self.assertTrue(grants_module.memory_allowed(
                {"sources": [self.db.get_capture(first)]}, grant))
            self.assertFalse(grants_module.memory_allowed(
                {"sources": [self.db.get_capture(first), self.db.get_capture(second)]}, grant))
            self.assertIsNotNone(memories_module.propose_memory(
                "project", "Allowed", "Evidence-backed", [first], access_policy=grant))
            with self.assertRaisesRegex(ValueError, "outside the agent grant"):
                memories_module.propose_memory(
                    "project", "Denied", "Evidence-backed", [second], access_policy=grant)
            self.assertTrue(grants_module.revoke_grant(created["id"]))
            self.assertIsNone(grants_module.find_grant(created["token"]))

    def test_agent_memory_list_filters_before_limit_across_pages(self):
        now = int(time.time())
        with self.db.conn() as c:
            allowed = c.execute(
                "INSERT INTO captures(timestamp,ocr_text,source) VALUES (?,?,?)",
                (now, "allowed evidence", "browser"),
            ).lastrowid
            older = c.execute(
                "INSERT INTO memory_objects(kind,title,body,updated_at) "
                "VALUES ('project','Allowed','Body',?)", (now - 1,),
            ).lastrowid
            c.execute("INSERT INTO memory_evidence(memory_id,capture_id) VALUES (?,?)",
                      (older, allowed))
            denied = c.execute(
                "INSERT INTO captures(timestamp,ocr_text,source) VALUES (?,?,?)",
                (now, "denied evidence", "browser"),
            ).lastrowid
            for index in range(201):
                memory_id = c.execute(
                    "INSERT INTO memory_objects(kind,title,body,updated_at) "
                    "VALUES ('project',?,'Body',?)", (f"Denied {index}", now),
                ).lastrowid
                c.execute("INSERT INTO memory_evidence(memory_id,capture_id) VALUES (?,?)",
                          (memory_id, denied))
        grant = {"source_ids": [allowed], "source_types": ["browser"]}
        with patch.object(memories_module, "db", self.db), \
             patch.object(grants_module, "db", self.db):
            found = memories_module.list_memories_for_grant(grant, limit=1)
            searched = memories_module.list_memories_for_grant(grant, limit=1, query="Body")
            title_match = memories_module.list_memories(query="Allowed")
            wildcard_match = memories_module.list_memories(query="%")
        self.assertEqual([item["id"] for item in found], [older])
        self.assertEqual([item["id"] for item in searched], [older])
        self.assertEqual([item["id"] for item in title_match], [older])
        self.assertEqual(wildcard_match, [])

    def test_memory_source_and_time_filters_respect_whole_memory_grant(self):
        now = int(time.time())
        with self.db.conn() as c:
            recent = c.execute("INSERT INTO captures(timestamp,ocr_text) VALUES (?,?)",
                               (now - 10, "recent evidence")).lastrowid
            old = c.execute("INSERT INTO captures(timestamp,ocr_text) VALUES (?,?)",
                            (now - 1000, "old evidence")).lastrowid
            mixed = c.execute("INSERT INTO memory_objects(kind,title,body) "
                              "VALUES ('project','Mixed','Body')").lastrowid
            single = c.execute("INSERT INTO memory_objects(kind,title,body) "
                               "VALUES ('project','Single','Body')").lastrowid
            c.executemany("INSERT INTO memory_evidence(memory_id,capture_id) VALUES (?,?)",
                          [(mixed, recent), (mixed, old), (single, recent)])
        grant = {"source_ids": [recent]}
        with patch.object(memories_module, "db", self.db), \
             patch.object(grants_module, "db", self.db):
            self.assertEqual({m["id"] for m in memories_module.list_memories(source_id=recent)},
                             {mixed, single})
            self.assertEqual(memories_module.list_memories(
                source_id=old, from_ts=now - 20), [])
            self.assertEqual([m["id"] for m in memories_module.list_memories_for_grant(
                grant, source_id=recent, from_ts=now - 20)], [single])
            self.assertEqual(memories_module.list_memories_for_grant(grant, source_id=old), [])
            with self.assertRaisesRegex(ValueError, "Start time"):
                memories_module.list_memories(from_ts=now, to_ts=now - 1)

    def test_project_membership_controls_agent_access_dynamically(self):
        now = int(time.time())
        with self.db.conn() as c:
            first = c.execute(
                "INSERT INTO captures(timestamp,ocr_text,source) VALUES (?,?,?)",
                (now, "projectscope first", "browser"),
            ).lastrowid
            second = c.execute(
                "INSERT INTO captures(timestamp,ocr_text,source) VALUES (?,?,?)",
                (now, "projectscope second", "browser"),
            ).lastrowid
        with patch.object(projects_module, "db", self.db), \
             patch.object(grants_module, "db", self.db), \
             patch.object(agent_data_module, "db", self.db), \
             patch.object(broker_module, "db", self.db), \
             patch.object(find_module, "embed_text", return_value=None), \
             patch.object(memories_module, "db", self.db):
            project = projects_module.create_project("Research")
            projects_module.add_captures(project["id"], [first])
            with self.assertRaisesRegex(ValueError, "unavailable"):
                grants_module.create_grant("Bad", ["context.read"], project_ids=[999999])
            created = grants_module.create_grant(
                "Research helper", ["context.read", "memory.read", "memory.propose"],
                project_ids=[project["id"]],
            )
            grant = grants_module.find_grant(created["token"])
            self.assertEqual(grants_module.allowed_capture_ids(grant), [first])
            self.assertEqual([item["id"] for item in agent_data_module.recent_captures(
                grant, hours=1)["captures"]], [first])
            self.assertFalse(grants_module.capture_allowed(self.db.get_capture(second), grant))
            pack = broker_module.build_context_pack(
                "projectscope", allowed_source_ids=grants_module.allowed_capture_ids(grant))
            self.assertEqual([item["id"] for item in pack["memories"]], [first])
            with self.assertRaisesRegex(ValueError, "outside the agent grant"):
                memories_module.propose_memory(
                    "project", "Denied", "Evidence-backed", [second], access_policy=grant)
            projects_module.add_captures(project["id"], [second])
            self.assertTrue(grants_module.capture_allowed(self.db.get_capture(second), grant))
            self.assertEqual(set(grants_module.allowed_capture_ids(grant)), {first, second})
            self.assertTrue(projects_module.remove_capture(project["id"], first))
            self.assertFalse(grants_module.capture_allowed(self.db.get_capture(first), grant))
            self.db.delete_capture(second)
            self.assertEqual(grants_module.allowed_capture_ids(grant), [])
            self.assertTrue(projects_module.delete_project(project["id"]))
            self.assertEqual(grants_module.allowed_capture_ids(grant), [])
            self.assertEqual(agent_data_module.recent_captures(grant)["captures"], [])
            self.assertEqual(broker_module.build_context_pack(
                "projectscope", allowed_source_ids=[])["memories"], [])

    def test_agent_recent_list_filters_before_limit_and_redacts_metadata(self):
        now = int(time.time())
        with self.db.conn() as c:
            allowed = c.execute(
                "INSERT INTO captures(timestamp,ocr_text,window_title,url,source) VALUES (?,?,?,?,?)",
                (now - 30, "ordinary text", "token: " + "a" * 32,
                 "https://example.org/path?secret=hidden", "browser"),
            ).lastrowid
            c.execute(
                "INSERT INTO captures(timestamp,ocr_text,source) VALUES (?,?,?)",
                (now, "newer but not granted", "browser"),
            )
            c.execute(
                "INSERT INTO captures(timestamp,ocr_text,source,is_private) VALUES (?,?,?,1)",
                (now, "private", "browser"),
            )
        grant = {"source_ids": [allowed], "source_types": ["browser"],
                 "not_before": now - 60}
        with patch.object(agent_data_module, "db", self.db), \
             patch.object(grants_module, "db", self.db):
            result = agent_data_module.recent_captures(grant, hours=1, limit=1)
            self.assertEqual([capture["id"] for capture in result["captures"]], [allowed])
            self.assertNotIn("a" * 32, str(result))
            self.assertNotIn("secret=hidden", str(result))
            self.assertEqual(grants_module.required_scope("GET", "/api/agent-data/recent"),
                             "context.read")

    def test_context_pack_retrieval_mode_is_explicit(self):
        now = int(time.time())
        with self.db.conn() as c:
            capture_id = c.execute(
                "INSERT INTO captures(timestamp,ocr_text) VALUES (?,?)",
                (now, "modeneedle evidence"),
            ).lastrowid
        with patch.object(broker_module, "db", self.db), \
             patch.object(find_module, "embed_text", side_effect=AssertionError("semantic called")):
            pack = broker_module.build_context_pack("modeneedle", mode="text")
        self.assertEqual([item["id"] for item in pack["memories"]], [capture_id])
        with self.assertRaisesRegex(ValueError, "Unsupported retrieval mode"):
            broker_module.build_context_pack("modeneedle", mode="wrong")

    def test_context_search_filters_source_type_before_ranking_limit(self):
        now = int(time.time())
        with self.db.conn() as c:
            browser = c.execute(
                "INSERT INTO captures(timestamp,ocr_text,source,embedding) VALUES (?,?,?,?)",
                (now - 1, "scopeproof browser", "browser", db_module.encode_vector([0.8, 0.2])),
            ).lastrowid
            for _ in range(30):
                c.execute(
                    "INSERT INTO captures(timestamp,ocr_text,source,embedding) VALUES (?,?,?,?)",
                    (now, "scopeproof scopeproof scopeproof", "screen",
                     db_module.encode_vector([1.0, 0.0])),
                )
        with patch.object(broker_module, "db", self.db), \
             patch.object(find_module, "embed_text", return_value=[1.0, 0.0]):
            text_pack = broker_module.build_context_pack(
                "scopeproof", limit=1, mode="text", allowed_source_types=["browser"])
            semantic_pack = broker_module.build_context_pack(
                "scopeproof", limit=1, mode="semantic", allowed_source_types=["browser"])
        self.assertEqual([item["id"] for item in text_pack["memories"]], [browser])
        self.assertEqual([item["id"] for item in semantic_pack["memories"]], [browser])

    def test_scoped_answer_only_sends_permitted_evidence_to_model(self):
        now = int(time.time())
        with self.db.conn() as c:
            allowed = c.execute(
                "INSERT INTO captures(timestamp,ocr_text,source) VALUES (?,?,?)",
                (now, "answertest permitted detail", "browser"),
            ).lastrowid
            c.execute("INSERT INTO captures(timestamp,ocr_text,source) VALUES (?,?,?)",
                      (now, "answertest forbidden detail", "screen"))
        grant = {"source_ids": [allowed], "source_types": ["browser"],
                 "not_before": now - 60}
        with patch.object(grants_module, "db", self.db), \
             patch.object(broker_module, "db", self.db), \
             patch.object(find_module, "embed_text", return_value=None), \
             patch.object(answer_module, "generate", return_value=f"Permitted [source:{allowed}]") as model:
            answer = answer_module.answer_question("answertest", grant)
            self.assertEqual(answer["status"], "answered")
            self.assertEqual([s["id"] for s in answer["sources"]], [allowed])
            self.assertNotIn("forbidden detail", model.call_args.args[0])
            self.assertEqual(grants_module.required_scope("POST", "/api/agent-data/answer"),
                             "context.read")
            model.return_value = "Unsupported [source:99999]"
            self.assertEqual(answer_module.answer_question("answertest", grant)["status"],
                             "uncited_answer")
            model.reset_mock()
            self.assertEqual(answer_module.answer_question("missingevidence", grant)["status"],
                             "no_evidence")
            model.assert_not_called()

    def test_answer_warns_when_its_citation_uses_old_evidence(self):
        now = 2_000_000_000
        old = {"id": 17, "timestamp": now - 100 * 86400, "source": "browser",
               "title": "Older note", "url": "", "excerpt": "Historical detail"}
        recent = {"id": 18, "timestamp": now - 86400, "source": "browser",
                  "title": "Recent note", "url": "", "excerpt": "Recent detail"}
        with patch.object(answer_module.time, "time", return_value=now), \
             patch.object(answer_module, "build_context_pack",
                          return_value={"memories": [old, recent]}), \
             patch.object(answer_module, "generate", return_value="Historical detail [source:17]") as model:
            answer = answer_module.answer_question("What happened?")
            self.assertEqual(answer["warnings"], ["cited_old_evidence"])
            self.assertEqual(answer["sources"][0]["review_signals"], ["old_evidence"])
            self.assertEqual(answer["sources"][1]["review_signals"], [])
            self.assertIn("Review: old_evidence", model.call_args.args[0])
            model.return_value = "Recent detail [source:18]"
            self.assertEqual(answer_module.answer_question("What happened?")["warnings"], [])

    def test_agent_note_requires_write_scope_and_fixed_provenance(self):
        grant = {"id": 7, "name": "Research agent", "scopes": ["capture.write"],
                 "source_types": ["agent_note"]}
        with patch.object(grants_module, "db", self.db):
            with self.assertRaisesRegex(ValueError, "separate key"):
                grants_module.create_grant("Unsafe", ["capture.write"], source_ids=[1])
            with self.assertRaisesRegex(ValueError, "agent_note"):
                grants_module.create_grant("Unsafe", ["capture.write"], source_types=["email"])
        with patch.object(agent_ingest_module._AgentNoteConnector, "ingest", return_value=42) as ingest, \
                patch.object(grants_module, "is_active", return_value=True):
            result = agent_ingest_module.save_agent_note(
                "A sufficiently long agent note", "Finding", ["research"], grant)
        self.assertEqual(result["capture_id"], 42)
        metadata = ingest.call_args.args[1]
        self.assertEqual(metadata["source_type"], "agent_note")
        self.assertEqual(metadata["app_name"], "Reseen Agent")
        self.assertEqual(metadata["agent_id"], 7)
        self.assertEqual(grants_module.required_scope("POST", "/api/agent-data/note"),
                         "capture.write")
        with self.assertRaisesRegex(ValueError, "not permitted"):
            agent_ingest_module.save_agent_note("A sufficiently long agent note", "", [],
                                                {**grant, "scopes": ["context.read"]})
        with patch("privacy.privacy_engine.should_capture", return_value=(False, "private_mode")):
            blocked = agent_ingest_module.save_agent_note(
                "A sufficiently long agent note", "Finding", [], grant)
        self.assertEqual(blocked["ok"], False)

    def test_agent_today_and_entities_never_count_excluded_captures(self):
        noon = int(datetime.now().astimezone().replace(
            hour=12, minute=0, second=0, microsecond=0).timestamp())
        with self.db.conn() as c:
            visible = [c.execute(
                "INSERT INTO captures(timestamp,ocr_text,app_name,source) VALUES (?,?,?,?)",
                (noon - offset, "work", "Editor", "browser"),
            ).lastrowid for offset in (60, 30)]
            denied = c.execute(
                "INSERT INTO captures(timestamp,ocr_text,app_name,source) VALUES (?,?,?,?)",
                (noon, "other work", "HiddenApp", "browser"),
            ).lastrowid
            private = c.execute(
                "INSERT INTO captures(timestamp,ocr_text,app_name,source,is_private) "
                "VALUES (?,?,?,?,1)", (noon, "secret work", "PrivateApp", "browser"),
            ).lastrowid
            shared_entity = c.execute(
                "INSERT INTO entities(type,value) VALUES ('repo','shared-repo')"
            ).lastrowid
            hidden_entity = c.execute(
                "INSERT INTO entities(type,value) VALUES ('repo','hidden-repo')"
            ).lastrowid
            c.executemany("INSERT INTO capture_entities(capture_id,entity_id) VALUES (?,?)",
                          [(visible[0], shared_entity), (denied, shared_entity),
                           (denied, hidden_entity), (private, hidden_entity)])
        grant = {"source_ids": visible, "source_types": ["browser"]}
        with patch.object(agent_data_module, "db", self.db), \
             patch.object(grants_module, "db", self.db):
            today = agent_data_module.today_summary(grant, now_ts=noon + 10)
            self.assertEqual(today["capture_count"], 2)
            self.assertEqual(today["work_sessions"], 1)
            self.assertEqual(today["top_apps"], [{"app_name": "Editor", "capture_count": 2}])
            self.assertEqual(grants_module.required_scope("GET", "/api/agent-data/today"),
                             "context.read")
            self.assertIsNone(grants_module.required_scope("GET", "/api/agent-data/entities"))


if __name__ == "__main__":
    unittest.main()
