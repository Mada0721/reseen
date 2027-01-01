"""Nothing forbidden comes back, whichever way it is asked. The ways are listed in forbidden_paths.py."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


# A capture is only ever hidden because it shows the application itself. What the person wrote and
# accepted from it stays theirs, in their own window. A backup is closed, and holds the whole memory
# with its settings, so the forbidden word itself.
KEPT = {f"window: {name}": {"control", "hidden"} for name in (
    "memories", "memory", "proposals", "corrections", "memories to review", "agent access, what was given")} | {
    "window: backup": {"control", "hidden", "excluded word"}}


@unittest.skipUnless(os.name == "nt", "Windows only")
class Forbidden(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(dir=ROOT / "tests", ignore_cleanup_errors=True)
        cls.addClassCleanup(temp.cleanup)
        cls.data = Path(temp.name) / "memory"
        cls.found = cls.run_paths()
        cls.found |= cls.run_paths(json.dumps({key: cls.found[key] for key in ("ids", "agent")}))

    @classmethod
    def run_paths(cls, *words):
        done = subprocess.run([sys.executable, str(ROOT / "tests" / "forbidden_paths.py"), str(cls.data), *words],
                              capture_output=True, env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                              creationflags=subprocess.CREATE_NO_WINDOW, timeout=300)
        output = done.stdout.decode("utf-8", "replace")
        line = next((line for line in output.splitlines() if line.startswith("RESULT ")), None)
        assert line, done.stderr.decode("utf-8", "replace")[-3000:]
        return json.loads(line[7:])

    def test_every_way_really_answers_before(self):
        """A way that finds nothing would pass every other test here."""
        silent = {"window: coverage", "window: inventory", "window: memories to review"}
        for name, states in self.found["before"].items():
            if name not in silent and "close words" not in name:
                with self.subTest(way=name):
                    self.assertTrue(set(states) & {"control", "deleted", "hidden", "expired"}, states)

    def test_only_what_is_kept_comes_back_with_warm_caches(self):
        for name, states in self.found["after"].items():
            with self.subTest(way=name):
                self.assertLessEqual(set(states), KEPT.get(name, {"control"}))

    def test_only_what_is_kept_comes_back_after_a_restart(self):
        self.assertEqual(self.found["restart"].keys(), self.found["after"].keys())
        for name, states in self.found["restart"].items():
            with self.subTest(way=name):
                self.assertLessEqual(set(states), KEPT.get(name, {"control"}))

    def test_what_is_kept_still_comes_back(self):
        for moment in ("after", "restart"):
            for name in ("window: search, words", "window: search, meaning", "window: recall", "window: pictures, description",
                         "window: pictures, region", "window: preview", "window: timeline", "window: export, day and results",
                         "window: export, table and CSV", "window: memories", "window: backup",
                         "window: open file", "window: open file, project", "window: agent access, preview",
                         "window: agent access, what was given", "agent: search", "agent: recent, page by page",
                         "agent: tool: search", "agent: command: search", "agent: tool: ask"):
                with self.subTest(moment=moment, way=name):
                    self.assertIn("control", self.found[moment][name])

    def test_a_key_that_ended_opens_nothing_even_during_the_answer(self):
        for state, ways in self.found["grants"].items():
            for name, states in ways.items():
                with self.subTest(state=state, way=name):
                    self.assertEqual(states, [])


if __name__ == "__main__":
    unittest.main()
