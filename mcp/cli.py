"""Reseen as a command, for any agent, script or person that can start a program.

  reseen-cli guide                         how to use Reseen, for an AI that does not know it
  reseen-cli search <words>                search the memory
  reseen-cli ask <question>                an answer with its sources
  reseen-cli tools [openai|anthropic|gemini|mcp]
  reseen-cli call <tool> [name=value ...]  any tool; "-" reads the arguments in JSON from the input

Set RESEEN_AGENT_TOKEN to a key created in Settings → AI agents. Reseen must be open.
"""
# A program of its own, with nothing but the standard library: it starts at once.
import json
import sys

from api_client import ask_plain


def command(words: list[str]) -> int:
    name, rest = words[0], words[1:]
    if name == "search" and rest:
        path, payload = "/tools/search_memory", {"query": " ".join(rest)}
    elif name == "ask" and rest:
        path, payload = "/tools/ask_memory", {"question": " ".join(rest)}
    elif name == "tools" and len(rest) < 2:
        path, payload = "/tools?format=" + (rest[0] if rest and rest[0].isalpha() else "openai"), None
    elif name == "guide":
        path, payload = "", None
    elif name == "call" and rest and rest[0].replace("_", "").isalnum():
        path = "/tools/" + rest[0]
        try:   # some shells remove the quotes of a JSON argument: name=value needs none
            payload = (json.loads(sys.stdin.buffer.read().decode("utf-8-sig")) if rest[1:] == ["-"]
                       else dict(part.split("=", 1) for part in rest[1:]))
        except ValueError:
            print(json.dumps({"error": "Give the arguments as name=value, or in JSON on the input after -"}))
            return 2
    else:
        print(__doc__.split("\n\n", 1)[1])
        return 0 if name in ("help", "-h", "--help") else 2
    worked, text = ask_plain(path, payload)
    if name != "guide":   # escaped letters survive any shell, whatever alphabet it thinks it reads
        try:
            text = json.dumps(json.loads(text), ensure_ascii=not sys.stdout.isatty(), indent=1)
        except ValueError:
            pass
    print(text)
    return 0 if worked else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(command(sys.argv[1:] or ["help"]))
