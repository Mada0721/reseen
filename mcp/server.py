"""The program an agent starts by itself. The same tools also answer at http://127.0.0.1:47891/mcp,
and cli.py gives them as a command.

Set RESEEN_AGENT_TOKEN to a key created in Settings → AI agents.
The local Reseen API must be running. No direct database access occurs here.
"""
import os

from reseen_tools import mcp

if __name__ == "__main__":
    if "OMNIMIND_AGENT_TOKEN" in os.environ:      # an agent connected before the release
        os.environ.setdefault("RESEEN_AGENT_TOKEN", os.environ["OMNIMIND_AGENT_TOKEN"])
    if not os.environ.get("RESEEN_AGENT_TOKEN", "").startswith("oma_"):
        raise SystemExit("Create an Agent access key and set RESEEN_AGENT_TOKEN")
    mcp.run()
