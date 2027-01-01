"""Prepares the pictures and the plan, then lets Chromium show the feeds off screen."""
import hashlib
import json
import os
import subprocess
import time
from pathlib import Path

import art
import tasks

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def electron():
    """The project's own Electron: here, or in the main checkout when this is a git worktree."""
    places = [ROOT]
    found = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=ROOT,
                           capture_output=True, encoding="utf-8")
    if found.returncode == 0:
        places.append(Path(found.stdout.strip()).parent)
    for place in [Path(os.environ["RESEEN_ELECTRON"])] if os.environ.get("RESEEN_ELECTRON") else \
            [p / "ui/node_modules/electron/dist/electron.exe" for p in places]:
        if place.is_file():
            return place
    raise SystemExit("Electron is missing: run npm install in ui, or set RESEEN_ELECTRON")


def every_card(session):
    more = [session["recycle"]["to"]] if session.get("recycle") else []
    return [*session["cards"], *session["brief"], *more, *([session["allowed"]] if "allowed" in session else [])]


def show(names, folder, port, together=4, readable=False, limit=240):
    sessions = [s for name in names for s in tasks.build(name)]
    for index, session in enumerate(sessions):
        session["offline"] = index % 2 == 0   # the memory stops answering for 1.2 s in half of them
    shown = sessions + tasks.forbidden(names[-1])
    drawings = folder / "art"
    drawings.mkdir(parents=True)
    for session in shown:
        part = tasks.PARTS[session["part"]]
        for card in every_card(session):
            card["file"] = hashlib.sha256((session["part"] + "|".join(card["picture"])).encode()).hexdigest()[:20] + ".jpg"
            if not (drawings / card["file"]).exists():
                art.draw(part, card["picture"]).save(drawings / card["file"], quality=90)
    (folder / "plan.json").write_text(json.dumps(
        {"port": port, "together": together, "readable": readable, "limit": limit, "sessions": shown}), encoding="utf-8")
    started = time.time()
    environment = {k: v for k, v in os.environ.items() if k != "ELECTRON_RUN_AS_NODE"}
    subprocess.run([electron(), HERE / "feed.cjs", folder], timeout=limit + 30, env=environment,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    if (folder / "error.txt").exists() or not (folder / "shown.json").exists():
        raise SystemExit("The feeds could not be shown: " + (
            (folder / "error.txt").read_text("utf-8") if (folder / "error.txt").exists() else "no result"))
    return time.time() - started
