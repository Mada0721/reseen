"""Which programs of this computer really read the memory, through which door, and do they all get the same items?

  python tests/measure/clients.py

Starts the real service on an invented memory, gives one key limited to one project, and asks the same question
through each client found here. Prints one line for each: verified, or what went wrong, or not installed.
No account and no configuration of the person is used: Claude Code gets an empty configuration folder of its own.
"""
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
import test_sdk

QUESTION = {"query": "lantern", "mode": "text", "limit": 12}
HIDDEN = {"creationflags": subprocess.CREATE_NO_WINDOW}


def ids(text):
    return sorted(item["id"] for item in json.loads(text)["memories"])


class Clients(test_sdk.TwoClients):
    def runTest(self):
        key = self.app("POST", "/api/agents", {**self.limits, "name": "Matrix"})["token"]
        body, url = json.dumps(QUESTION), self.url("/v1/tools/search_memory")
        env = {**os.environ, "RESEEN_AGENT_TOKEN": key, "RESEEN_API_PORT": str(self.port), "QUESTION": body, "ADDRESS": url}
        folder = Path(tempfile.mkdtemp(dir=self.temp.name))
        cli, server = ROOT / "mcp" / "cli.py", ROOT / "mcp" / "server.py"
        script = folder / "ask.ts"
        script.write_text(f"import {{ Reseen }} from {json.dumps((ROOT / 'sdk/typescript/reseen.ts').as_uri())};\n"
                          "const e = process.env as any;\n"
                          "const memory = new Reseen(e.RESEEN_AGENT_TOKEN, e.RESEEN_API_PORT);\n"
                          "console.log(JSON.stringify(await memory.call('search_memory', JSON.parse(e.QUESTION))));\n", encoding="utf-8")
        python = "import json,os,sys;sys.path.insert(0,sys.argv[1]);from reseen import Reseen;print(json.dumps(Reseen().call('search_memory',**json.loads(os.environ['QUESTION']))))"
        perl = ("use HTTP::Tiny; my $r = HTTP::Tiny->new->post($ENV{ADDRESS}, {headers => {Authorization => \"Bearer $ENV{RESEEN_AGENT_TOKEN}\"}, "
                "content => $ENV{QUESTION}}); print $r->{content};")
        shell = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; Invoke-RestMethod $env:ADDRESS -Method Post -Body $env:QUESTION "
                 "-Headers @{Authorization=\"Bearer $env:RESEEN_AGENT_TOKEN\"} | ConvertTo-Json -Depth 9")
        lines = {
            "HTTP, sdk/python": [sys.executable, "-c", python, str(ROOT / "sdk" / "python")],
            "HTTP, sdk/typescript in Node": ["node", str(script)],
            "HTTP, sdk/typescript in Bun": ["bun", "run", str(script)],
            "HTTP, curl": ["curl.exe", "-s", "-H", f"Authorization: Bearer {key}", "-d", body, url],
            "HTTP, PowerShell 5.1": ["powershell", "-NoProfile", "-Command", shell],
            "HTTP, Perl": ["perl", "-e", perl],
            "CLI, reseen-cli": [sys.executable, str(cli), "call", "search_memory", *(f"{k}={v}" for k, v in QUESTION.items())],
        }
        out = {}
        for name, line in lines.items():
            program = shutil.which(line[0])
            if not program:
                out[name] = "not installed"
                continue
            done = subprocess.run([program, *line[1:]], capture_output=True, timeout=60, env=env, cwd=folder, **HIDDEN)
            try:
                out[name] = "verified" if ids(done.stdout) == sorted(self.inside) else "other items"
            except (ValueError, KeyError):
                out[name] = "failed: " + (done.stderr or done.stdout).decode("utf-8", "replace").replace(key, "<key>")[-200:]
        out |= asyncio.run(self.mcp(key, server, env))
        out |= self.claude_code(key, server, env, folder)
        print("\n" + "\n".join(f"{name:34} {result}" for name, result in out.items()))

    async def mcp(self, key, server, env):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        from mcp.client.streamable_http import streamable_http_client
        import httpx
        out = {}

        async def ask(streams):
            async with ClientSession(*streams[:2]) as client:
                await client.initialize()
                result = await client.call_tool("search_memory", QUESTION)
                return "verified" if ids("".join(part.text for part in result.content)) == sorted(self.inside) else "other items"
        async with stdio_client(StdioServerParameters(command=sys.executable, args=[str(server)], env=env)) as streams:
            out["MCP by program, official Python"] = await ask(streams)
        async with httpx.AsyncClient(headers={"Authorization": "Bearer " + key}) as http:
            async with streamable_http_client(self.url("/mcp"), http_client=http) as streams:
                out["MCP by address, official Python"] = await ask(streams)
        return out

    def claude_code(self, key, server, env, folder):
        """Only the connection: a question would need an account."""
        program = shutil.which("claude")
        if not program:
            return {"MCP, Claude Code": "not installed"}
        env = {**{k: v for k, v in env.items() if not k.startswith(("CLAUDE", "ANTHROPIC"))}, "CLAUDE_CONFIG_DIR": str(folder / "claude")}
        def run(*words):
            done = subprocess.run([program, "mcp", *words], capture_output=True, timeout=90, env=env, cwd=folder, **HIDDEN)
            return (done.stdout + done.stderr).decode("utf-8", "replace")
        run("add", "--scope", "user", "by-program", "-e", f"RESEEN_AGENT_TOKEN={key}", "-e", f"RESEEN_API_PORT={self.port}", "--", sys.executable, str(server))
        run("add", "--scope", "user", "--transport", "http", "by-address", self.url("/mcp"), "--header", f"Authorization: Bearer {key}")
        said = run("list")
        return {f"MCP {door}, Claude Code": "connects" if re.search(rf"by-{door[3:]}:.*Connected", said) else
                "failed: " + said.replace(key, "<key>")[-300:] for door in ("by program", "by address")}


if __name__ == "__main__":
    import unittest
    unittest.TextTestRunner().run(unittest.TestSuite([Clients()]))
