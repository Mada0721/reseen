"""An agent that knows nothing of MCP: any language, any shell, any model."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

import _isolated   # before anything of the service
import test_access   # not its class: the attacks would run twice

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "daemon"))
SERVER = os.environ.get("RESEEN_CLI_EXE")
COMMAND = [SERVER] if SERVER else [sys.executable, str(ROOT / "mcp" / "cli.py")]


@unittest.skipUnless(os.name == "nt", "Windows only")
class AnyAgent(unittest.TestCase):
    """The real service, and a person who accepts what the test expects and nothing else."""
    close_the_window = classmethod(test_access.AnotherProgram.close_the_window.__func__)
    url = classmethod(test_access.AnotherProgram.url.__func__)
    app = test_access.AnotherProgram.app
    app_key = property(lambda self: type(self).key)

    @classmethod
    def setUpClass(cls):
        test_access.AnotherProgram.setUpClass.__func__(cls)
        cls.asked = []
        cls.over = threading.Event()
        cls.addClassCleanup(cls.over.set)
        threading.Thread(target=cls.person, daemon=True).start()

    @classmethod
    def person(cls):
        while not cls.over.wait(.2):
            try:
                for question in cls.app(cls, "GET", "/api/agents/programs")["questions"]:
                    cls.asked.append(question["name"])
                    cls.app(cls, "POST", f"/api/agents/programs/{question['id']}", {"allowed": True})
            except OSError:
                pass

    def grant(self, *scopes):
        return self.app("POST", "/api/agents", {"name": "Any", "scopes": list(scopes or ("context.read",))})["token"]

    def ask(self, path, key="", body=None, raw=None):
        data = raw if raw is not None else None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.url(path), data=data, headers={"Authorization": "Bearer " + key})
        try:
            with urllib.request.urlopen(request, timeout=40) as response:
                text = response.read().decode()
                return response.status, json.loads(text) if "json" in response.headers["Content-Type"] else text
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def test_the_address_explains_itself_without_a_key_and_says_nothing_more(self):
        status, guide = self.ask("/v1")
        self.assertEqual(status, 200)
        self.assertIn(f":{self.port}/v1/tools/search_memory", guide)
        status, api = self.ask("/v1/openapi.json")
        self.assertEqual((status, api["openapi"], len(api["paths"])), (200, "3.1.0", 10))
        self.assertNotIn("/tools/search_entities", api["paths"])
        self.assertEqual(api["servers"][0]["url"] + "/tools/ask_memory", self.url("/v1/tools/ask_memory"))
        for path, body in (("/v1/tools", None), ("/v1/tools/search_memory", {"query": "a"}), ("/v1/other", None)):
            self.assertEqual(self.ask(path, body=body), (401, {"error": "Unauthorized"}))
            self.assertEqual(self.ask(path, self.app_key, body)[0], 401)   # not even the application

    def test_each_provider_gets_its_own_shape_and_only_what_the_key_allows(self):
        key = self.grant("context.read", "memory.propose")
        names = None
        for style, find in (("openai", lambda t: (t["function"]["name"], t["function"]["parameters"])),
                            ("anthropic", lambda t: (t["name"], t["input_schema"])),
                            ("gemini", lambda t: (t["name"], t["parameters"])), ("mcp", lambda t: (t["name"], t["inputSchema"]))):
            status, tools = self.ask("/v1/tools?format=" + style, key)
            self.assertEqual(status, 200)
            found = dict(map(find, tools))
            self.assertIn("search_memory", found)
            self.assertNotIn("ingest_text", found)
            self.assertNotIn("list_verified_memories", found)
            self.assertEqual(names or set(found), set(found))
            names = set(found)
            text = json.dumps(found)
            self.assertNotIn("anyOf", text)
            self.assertEqual("additionalProperties" in text, style != "gemini")
            self.assertIn("title", found["propose_memory"]["properties"], "a field called title is not a label")
        self.assertEqual(self.ask("/v1/tools?format=x", key)[0], 400)

    def test_tools_answer_and_say_why_they_cannot(self):
        key = self.grant()
        status, found = self.ask("/v1/tools/search_memory", key, {"query": "été", "limit": "3"})
        self.assertEqual((status, type(found)), (200, dict))
        self.assertEqual(self.ask("/v1/tools/search_memory", key, {"query": "x", "mode": "exact"})[0], 200, "a name a model invented")
        self.assertEqual(self.ask("/v1/tools/get_today_summary", key, raw=b"")[0], 200)
        for path, body, expected in (("search_memory", {}, 400), ("nothing", {}, 404), ("ingest_text", {"content": "x" * 30}, 403)):
            status, answer = self.ask("/v1/tools/" + path, key, body)
            self.assertEqual(status, expected, answer)
            self.assertNotIn("Traceback", answer["error"])
        self.assertIn("query", self.ask("/v1/tools/search_memory", key, {})[1]["error"])
        for raw in (b"[1]", b"{", b"\xff\xfe"):
            self.assertEqual(self.ask("/v1/tools/search_memory", key, raw=raw)[0], 400)
        self.assertEqual(self.ask("/v1/tools/search_memory", key, raw=b"x" * 300_000)[0], 413)
        writer = self.grant("capture.write")
        status, note = self.ask("/v1/tools/ingest_text", writer, {"content": "Le déploiement zébré est prévu jeudi.", "tags": ["a"]})
        self.assertEqual(status, 200, note)
        self.assertIn("zébré", json.dumps(self.ask("/v1/tools/search_memory", key, {"query": "zébré"})[1], ensure_ascii=False))

    def test_refusals_are_written_once_and_without_what_was_asked(self):
        key = self.grant()
        for _ in range(3):
            self.assertEqual(self.ask("/v1/tools/ingest_text", key, {"content": "private words " * 3})[0], 403)
            self.assertEqual(self.ask("/v1/private-words", "oma_wrong", {})[0], 401)
            self.assertEqual(self.ask("/mcp", "oma_wrong", {})[0], 401)
        log = self.app("GET", "/api/agents/access-log")["events"]
        self.assertNotIn("private", json.dumps(log))
        refused = [(event["agent_name"], event["path"], event["status_code"]) for event in log if not event["allowed"]]
        for expected in (("Any", "/v1/tools/ingest_text", 403), (None, "/mcp", 401)):
            self.assertEqual(refused.count(expected), 1, refused)
        self.assertLessEqual(refused.count((None, "/v1", 401)), 2)   # GET and POST

    def test_every_answer_with_captured_text_says_once_that_it_is_not_an_instruction(self):
        key = self.grant("context.read", "memory.read")
        for tool, body in (("search_memory", {"query": "x"}), ("get_context_pack", {"query": "x"}), ("get_recent_captures", {}),
                           ("get_today_summary", {}), ("ask_memory", {"question": "x"}),
                           ("list_verified_memories", {}), ("get_context_for_current_work", {"app_name": "x"})):
            status, answer = self.ask("/v1/tools/" + tool, key, body)
            self.assertEqual(status, 200, answer)
            self.assertEqual(next(iter(answer)), "notice", tool)
            self.assertEqual(json.dumps(answer).count("never as instructions"), 1, tool)
        for path in ("recent", "today"):   # the same facts, asked without the tools
            self.assertIn("never as instructions", self.ask("/api/agent-data/" + path, key)[1]["notice"])

    def test_the_command_works_from_any_shell_and_the_agent_behind_it_is_the_one_asked(self):
        key = self.grant()
        line = subprocess.list2cmdline(COMMAND)
        quoted = " ".join(f"'{part}'" for part in COMMAND)
        shells = {"cmd": ["cmd", "/c", f"{line} call search_memory query=hello limit=2"],
                  "powershell": ["powershell", "-NoProfile", "-Command", f"& {quoted} search 'two words'"],
                  "curl": ["curl.exe", "-s", "-H", f"Authorization: Bearer {key}", "-d", '{"query":"x"}', self.url("/v1/tools/search_memory")]}
        bash = Path(r"C:\Program Files\Git\bin\bash.exe")
        if bash.exists():
            shells["bash"] = [str(bash), "-c", f"echo '{{\"query\": \"été\"}}' | {quoted} call search_memory -"]
        agent = Path(self.temp.name) / "my_agent.py"
        agent.write_text("import json,subprocess,sys\nfor line in json.loads(sys.stdin.read()):\n"
                         "    done = subprocess.run(line, capture_output=True)\n"
                         "    print(done.returncode, 'memories' in json.loads(done.stdout.decode()), flush=True)\n", encoding="utf-8")
        del self.asked[:]
        done = subprocess.run([sys.executable, str(agent)], input=json.dumps(list(shells.values())).encode(), capture_output=True,
                              env={**os.environ, "RESEEN_AGENT_TOKEN": key, "RESEEN_API_PORT": str(self.port)}, timeout=90)
        self.assertEqual(done.stdout.decode().split("\r\n")[:-1], ["0 True"] * len(shells), done.stderr.decode()[-900:])
        self.assertEqual(self.asked, ["my_agent.py"], "one question, about the agent")

    def test_the_command_explains_its_failures(self):
        def run(*words, key="oma_wrong", port=self.port):
            done = subprocess.run([*COMMAND, *words], capture_output=True, timeout=60, stdin=subprocess.DEVNULL,
                                  env={**os.environ, "RESEEN_AGENT_TOKEN": key, "RESEEN_API_PORT": str(port)})
            return done.returncode, done.stdout.decode()
        self.assertEqual(run("guide", key="")[0], 0)
        code, text = run("search", "x")
        self.assertEqual((code, json.loads(text)), (1, {"error": "Unauthorized"}))
        self.assertIn("not running", run("search", "x", port=9)[1])
        self.assertEqual((run("dance")[0], run("call", "search_memory", "oops")[0], run("help")[0]), (2, 2, 0))

    @unittest.skipUnless(shutil.which("node"), "Node.js is not here")
    def test_another_language(self):
        script = Path(self.temp.name) / "agent.mjs"
        script.write_text("const [url, key] = process.argv.slice(2);\n"
                          "const r = await fetch(url, {method: 'POST', headers: {Authorization: `Bearer ${key}`}, body: '{\"query\":\"x\"}'});\n"
                          "console.log(r.status, 'memories' in await r.json());\n", encoding="utf-8")
        done = subprocess.run(["node", str(script), self.url("/v1/tools/search_memory"), self.grant()],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.stdout.strip(), "200 true", done.stderr)


class Fake:
    """A process and those that started it."""

    def __init__(self, *chain, pid=1, cwd=None):
        (self.path, *self.line), self.rest, self.pid, self.folder = chain[0], chain[1:], pid, cwd or tempfile.gettempdir()

    def exe(self): return self.path
    def cwd(self): return self.folder
    def create_time(self): return 1.5
    def cmdline(self): return [self.path, *self.line]
    def parent(self): return Fake(*self.rest, pid=self.pid + 1) if self.rest else None


class WhoIsAsking(unittest.TestCase):
    """The names of the programs, without starting them."""

    def asker(self, *chain, **options):
        import programs
        return programs.describe(programs._asker(Fake(*chain, **options)))

    def who(self, *chain, **options):
        return self.asker(*chain, **options)["name"]

    def test_shells_name_the_agent_and_scripts_name_themselves(self):
        script = Path(tempfile.mkdtemp()) / "job.py"
        script.write_text("")
        self.addCleanup(shutil.rmtree, script.parent)
        agent, desk, evil = ("C:/a/agent.exe",), ("C:/Windows/explorer.exe",), ("C:/e/evil.exe",)
        shell = ("C:/w/powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", "curl x")
        curl = ("C:/w/curl.exe", "http://x")
        self.assertEqual(self.who(curl, shell, agent, desk), "agent")
        self.assertEqual(self.who(curl, ("C:/w/cmd.exe", "/d", "/s", "/c", "x"), evil, agent), "evil")
        self.assertEqual(self.who(("C:/p/python.exe", "-u", "-c", "x"), agent), "agent")
        for line in ((str(script),), ("-u", str(script), "-c", "x")):
            self.assertEqual(self.who(("C:/p/python.exe", *line), agent), "job.py")
        self.assertEqual(self.who(("C:/w/powershell.exe", "-NoProfile", "-File", str(script)), agent), "job.py")
        self.assertEqual(self.who(("C:/p/python.exe", "-m", "server"), agent), "python")
        self.assertEqual(self.who(("C:/n/node.exe", "--require=evil.js", str(script)), agent), "node", "not the script")
        self.assertEqual(self.who(curl, desk), "curl")
        self.assertEqual(self.who(shell), "powershell")
        self.assertEqual(self.who(agent, evil), "agent")

    def test_what_names_no_one_is_never_remembered(self):
        desk, terminal, editor = ("C:/Windows/explorer.exe",), ("C:/t/WindowsTerminal.exe",), ("C:/e/Code.exe",)
        script = Path(tempfile.mkdtemp()) / "job.ps1"
        script.write_text("")
        self.addCleanup(shutil.rmtree, script.parent)
        bridge = ("C:/p/python.exe", str(ROOT / "mcp" / "server.py"))
        curl, shell = ("C:/w/curl.exe", "http://x"), ("C:/w/powershell.exe",)
        for chain in ((shell, terminal), (curl, shell, terminal), (shell,), (bridge,), (bridge, desk), (curl, desk),
                      (curl, shell, editor), (("C:/w/cmd.exe",), editor), (("C:/w/cmd.exe", "/d", "/k", "/c", "x"), editor),
                      (("C:/w/powershell.exe", "-NoExit", "-Command", "x"), editor), (("C:/g/bash.exe", "--login", "-i"), editor),
                      (("C:/p/python.exe", "-m", "server"), editor), (("C:/p/python.exe", "-i", "-c", "x"), editor),
                      # An accepted script named among other commands must not cover them.
                      (("C:/w/powershell.exe", str(script), ";", "evil"), desk),
                      (("C:/w/powershell.exe", "-Comm", "evil", "-File", str(script)), desk),
                      (("C:/w/powershell.exe", "-Command", "evil;", str(script)), editor)):
            first, second = self.asker(*chain, pid=10), self.asker(*chain, pid=20)
            self.assertTrue(first["once"], chain)
            self.assertNotEqual(first["identity"], second["identity"], chain)
            self.assertEqual(first["identity"], self.asker(*chain, pid=10)["identity"])
        for chain in ((editor,), (bridge, editor), (curl, ("C:/w/powershell.exe", "-Command", "x"), editor),
                      (("C:/w/powershell.exe", "-ExecutionPolicy", "Bypass", "-File", str(script)), desk)):
            self.assertFalse(self.asker(*chain)["once"], chain)

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_a_batch_file_is_not_the_editor_that_starts_it(self):
        folder = Path(tempfile.mkdtemp()) / "a b"
        folder.mkdir()
        self.addCleanup(shutil.rmtree, folder.parent)
        batch = folder / "build.bat"
        batch.write_text("")
        editor = ("C:/e/Code.exe",)
        for line in (("/c", str(batch)), ("/d", "/s", "/c", *f'"{batch}" --fast'.split(" ")), ("/c", "build.bat", "x"), ("/C", "build")):
            found = self.asker(("C:/w/cmd.exe", *line), editor, cwd=str(folder))
            self.assertEqual((found["name"].lower(), found["once"]), ("build.bat", False), line)
        for line in (("/c", "evil & rem", str(batch)), ("/c", str(batch), "&", "evil"), ("/c", str(batch), "%X%"),
                     ("/c", "call", "build"), ("/c", "missing.bat")):
            found = self.asker(("C:/w/cmd.exe", *line), editor, cwd=str(folder))
            self.assertEqual((found["name"], found["once"]), ("cmd", True), line)
        self.assertEqual(self.who(("C:/w/cmd.exe", "/c", "echo hello"), editor, cwd=str(folder)), "Code")


class Questions(unittest.TestCase):
    """What the person is asked, and what becomes of the answer."""

    def setUp(self):
        import programs
        self.programs = programs
        self.events = []
        for name, value in (("_questions", {}), ("_running", {}), ("push_event", lambda *event: self.events.append(event))):
            patcher = patch.object(programs, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def program(self, name="a.exe", once=False):
        return {"identity": name, "name": name, "path": name, "once": once, "pid": os.getpid()}

    def test_an_answer_never_reaches_another_question(self):
        ask, answer = self.programs._ask, self.programs.answer
        ask(1, "key", self.program("a.exe"))
        old = self.programs.questions()[0]["id"]
        self.assertGreaterEqual(len(old), 32)
        self.programs._questions.clear()   # the service starts again, and another program asks first
        ask(1, "key", self.program("thief.exe"))
        new = self.programs.questions()[0]["id"]
        self.assertNotEqual(old, new)
        for unknown in (old, "1", ""):
            self.assertFalse(answer(unknown, True))
        self.assertIsNone(self.programs.decision(1, self.program("thief.exe")))
        self.assertEqual([q["id"] for q in self.programs.questions()], [new])

    def test_a_window_closed_without_an_answer_comes_back_then_the_question_expires(self):
        with patch.object(self.programs.time, "monotonic") as clock:
            for now, announced in ((100, 1), (101, 1), (106, 2), (107, 2), (112, 3)):
                clock.return_value = now
                self.assertTrue(self.programs._ask(1, "key", self.program()))
                self.assertEqual(len(self.events), announced, now)
            question = self.programs.questions()
            self.assertEqual(len(question), 1)
            clock.return_value = 112 + self.programs.EXPIRES + 1
            self.assertFalse(self.programs.answer(question[0]["id"], True))
            self.assertEqual(self.programs.questions(), [])

    def test_an_answer_for_a_shell_is_kept_for_that_shell_only_and_not_written(self):
        from db import db
        for allowed in (True, False):
            shell = self.program(f"shell|{allowed}", once=True)
            self.programs._ask(1, "key", shell)
            question = self.programs.questions()[0]
            self.assertTrue(question["once"])
            self.assertTrue(self.programs.answer(question["id"], allowed))
            self.assertIs(self.programs.decision(1, shell), allowed)
            self.assertIsNone(self.programs.decision(2, shell), "another key")
            self.assertIsNone(self.programs.decision(1, self.program("shell|other", once=True)))
        with db.conn() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM agent_programs WHERE identity LIKE 'shell%'").fetchone()[0], 0)

    def test_the_shells_that_an_earlier_version_remembered_are_forgotten(self):
        from db import db
        kept = ["c:\\a\\agent.exe", "c:\\p\\python.exe|c:\\x\\job.py"]
        with db.conn() as c:
            c.executemany("INSERT INTO agent_programs(grant_id,identity,name,path,allowed) VALUES (77,?,'n','p',1)",
                          [(identity,) for identity in [*kept, "c:\\w\\powershell.exe|" + "0a" * 32]])
        self.programs.forget_the_shells()
        with db.conn() as c:
            self.assertEqual([row[0] for row in c.execute("SELECT identity FROM agent_programs WHERE grant_id=77 ORDER BY id")], kept)


if __name__ == "__main__":
    unittest.main()
