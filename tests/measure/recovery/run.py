"""The recovery measure: what a person glimpsed in a feed, found again from an imperfect clue.

    python tests/measure/recovery/run.py                      the frozen part, JSON and readable report
    python tests/measure/recovery/run.py --part development   while working on the product, with examples
    python tests/measure/recovery/run.py --part both          the longer run
    python tests/measure/recovery/run.py --fast               the extension alone: no screen reading, no control
    python tests/measure/recovery/run.py --keep FOLDER        also keep what the browser showed and sent
    python tests/measure/recovery/run.py --replay FOLDER      the same showing again, to compare two builds
    python tests/measure/recovery/run.py --without posts      as if post numbers were not taken for card numbers
    python tests/measure/recovery/run.py --without pictures   as if the page could read its pictures

Nothing here reads a real memory, a browser profile or the network. The feeds are drawn by this
folder and shown off screen by Chromium. Everything temporary is deleted at the end.
"""
import argparse
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(HERE)]

import browser
import tasks

PATHS = {"extension": "Extension only", "screen": "Screen only", "combined": "Both"}


def rate(found, total):
    low, high = tasks.wilson(found, total)
    return f"{found}/{total} ({100 * found / total:.0f}%, {100 * low:.0f}–{100 * high:.0f})" if total else "0/0"


def best(row):
    return min([rank for rank in (row["rank_list"], row["rank_strip"]) if rank], default=None)


def stages(rows):
    """Tasks still alive after each stage. Every number counts the same tasks."""
    shown = [r for r in rows if r["visible_ms"] >= tasks.MINIMUM_MS]
    ranked = [r for r in shown if best(r)]
    return {"eligible": len(shown), "delivered": sum(r["delivered"] for r in shown), "indexed": sum(r["indexed"] for r in shown),
            "returned": len(ranked), "first_five": sum(best(r) <= 5 for r in ranked), "first": sum(best(r) == 1 for r in ranked),
            "right_link": sum(r["linked"] for r in shown), "list_first_five": sum(bool(r["rank_list"]) and r["rank_list"] <= 5 for r in shown),
            "too_brief": len(rows) - len(shown), "mrr": round(sum(1 / best(r) for r in ranked) / len(shown), 3) if shown else 0,
            "unsaved": sum(not r["indexed"] for r in shown),
            "unexplained": sum(not r["linked"] and not r["reason"] for r in rows)}


def summary(results):
    """The numbers of one part, from the raw rows of its processes."""
    paths = {name: rows for result in results for name, rows in result["paths"].items() if name in PATHS}
    main = next((result for result in results if "controls" in result), results[0])
    answer = {"paths": {}, "absent": main.get("absent"), "controls": main.get("controls", []), "brief": main.get("brief"),
              "screen_pictures": main.get("screen_pictures"), "captures": main["captures"], "model": main["model"]}
    for name, rows in paths.items():
        answer["paths"][name] = {**stages(rows), "reasons": dict(Counter(r["reason"] for r in rows if r["reason"]).most_common()),
                                 "by": {field: {value: stages([r for r in rows if r[field] == value]) for value in sorted({r[field] for r in rows})}
                                        for field in ("kind", "site", "language", "layout")}}
    def middle(values):
        ordered = sorted(values)
        return {"n": len(ordered), "median": round(statistics.median(ordered)), "p95": round(ordered[int(.95 * (len(ordered) - 1))])} if ordered else {"n": 0}
    answer["times_ms"] = {"seen to received": middle(main.get("delay_ms", [])), **{
        label: middle([ms for result in results if "again" not in result for ms in result["times_ms"][key]]) for key, label in (
            ("ingest", "store an item"), ("read", "read a screen picture"), ("index", "index a picture"),
            ("search", "answer one search"), ("open", "press Open in details"))}}
    return answer


def restarted(results):
    again = next((r for r in results if "restarted" in r["paths"]), None)
    if not again:
        return None
    before = {row["name"]: row for r in results for row in r["paths"].get("combined", [])}
    rows = again["paths"]["restarted"]
    return {"asked": len(rows), "same": sum(best(row) == best(before[row["name"]]) for row in rows), "forbidden": again["forbidden_after_restart"]}


# ── Readable report ───────────────────────────────────────

def table(head, rows):
    return ["| " + " | ".join(head) + " |", "|" + " --- |" * len(head), *("| " + " | ".join(map(str, row)) + " |" for row in rows), ""]


def readable(report):
    out = [f"# Recovery measure, {report['when']}", "",
           f"Build {report['commit']}{' with local changes' if report['changed'] else ''}. {report['machine']}. "
           f"{report['seconds']:.0f} s in all. Local synthetic feeds, original drawings, rendered by Chromium off screen{', replayed from a recording' if report.get('replayed') else ''}."]
    if report["without"]:
        out += ["", "**DIAGNOSIS, not the product as it is:** " + " and ".join({"posts": "post numbers are short", "pictures": "the page can read its pictures"}[w] for w in report["without"]) + "."]
    out.append("")
    for name, part in report["parts"].items():
        out += [f"## {'Held-out part' if name == 'held-out' else 'Development part'}", ""]
        lines = (("Shown for 0.5 s or more", "eligible"), ("Delivered", "delivered"), ("Indexed", "indexed"), ("Returned at any rank", "returned"),
                 ("In the first five", "first_five"), ("First", "first"), ("Right link opens", "right_link"))
        paths = {p: part["paths"][p] for p in PATHS if p in part["paths"]}
        titles = [PATHS[p] for p in paths]
        out += table(["Stage", *titles], [[label, *(rate(paths[p][key], paths[p]["eligible"]) for p in paths)] for label, key in lines])
        out += ["95% Wilson intervals. A task counts for the first five in the list or in the row of similar images; "
                f"in the list alone: {', '.join(str(paths[p]['list_first_five']) for p in paths)}. "
                f"Mean reciprocal rank: {', '.join(str(paths[p]['mrr']) for p in paths)}. Tasks shown too briefly, apart: {next(iter(paths.values()))['too_brief']}.", ""]
        out += ["### Why tasks were lost", ""]
        reasons = sorted({r for p in paths for r in paths[p]["reasons"]}, key=lambda r: -max(paths[p]["reasons"].get(r, 0) for p in paths))
        out += table(["Reason", *titles], [[r, *(paths[p]["reasons"].get(r, 0) for p in paths)] for r in reasons])
        out += [f"Losses without a reason: {sum(paths[p]['unexplained'] for p in paths)}. "
                f"Eligible items never saved, about which the product says nothing: {', '.join(str(paths[p]['unsaved']) for p in paths)}.", ""]
        out += ["### First five, then right link", ""]
        rows = [[value, *(f"{paths[p]['by'][field][value]['first_five']} → {paths[p]['by'][field][value]['right_link']} of {paths[p]['by'][field][value]['eligible']}" for p in paths)]
                for field in ("kind", "site", "language", "layout") for value in (tasks.KINDS if field == "kind" else next(iter(paths.values()))["by"][field])]
        out += table(["", *titles], rows)
        if part["controls"]:
            words = [a for a in part["absent"] if a["clue"] == "words"]
            crops = [a for a in part["absent"] if a["clue"] == "picture"]
            out += ["### What must not come out", ""]
            out += table(["Rule", "Leaked", "Permitted neighbour found"], [[c["rule"], "YES" if c["leaked"] else "no", "yes" if c["neighbour_found"] else "NO"] for c in part["controls"]])
            out += [f"Absent items: {sum(bool(sum(a['returned'])) for a in words)} of {len(words)} descriptions of something never seen still got results; "
                    f"{sum(bool(a['returned'][0]) for a in crops)} of {len(crops)} absent picture fragments got suggestions, {sum(bool(a['outlined']) for a in crops)} with a claimed exact place. "
                    f"The product itself said that nothing convincing was found for {sum(a.get('unsure', False) for a in words)} of these descriptions "
                    f"and {sum(a.get('unsure', False) for a in crops)} of these fragments. It also said so for "
                    f"{sum(r.get('unsure', False) for r in part['rows']['combined'] if best(r) and best(r) <= 5)} of the {part['paths']['combined']['first_five']} items it did find.", ""]
            brief = [b for b in part["brief"] if 0 < b["visible_ms"] < tasks.MINIMUM_MS]
            out += [f"Short appearances ({len(brief)} items under 0.5 s, outside the target): {sum(b['extension'] for b in brief)} kept by the extension, {sum(b['screen'] for b in brief)} on a screen picture.", ""]
            if part["restart"]:
                r = part["restart"]
                out += [f"After a restart: {r['same']} of {r['asked']} questions gave the same rank, {r['forbidden']} forbidden records.", ""]
        out += ["### Time per stage", ""]
        out += table(["Stage", "Times", "Median ms", "p95 ms"], [[k, v["n"], v.get("median", "–"), v.get("p95", "–")] for k, v in part["times_ms"].items()])
        if part.get("examples"):
            out += ["### Examples (development part only)", ""]
            out += table(["Clue", "Seen", "Path", "Lost at"], part["examples"])
    out += ["Limits: reading is not queued behind other pictures, so a saturated computer is not simulated. The address of a screen picture is the address of the feed. "
            "Opening is checked in the real details panel up to the address given to Windows; no person is timed. Browser and memory share this computer, so times are indicative.", ""]
    return "\n".join(out)


def examples(results):
    """One lost task per kind and reason. Never from the held-out part: reading it would teach it."""
    asked = {task["name"]: task for session in tasks.build("development") for task in session["tasks"]}
    rows, told = [], set()
    for path in PATHS:
        for row in next((r["paths"][path] for r in results if path in r["paths"]), []):
            key = path, row["reason"]
            if row["reason"] and key not in told:
                told.add(key)
                task = asked[row["name"]]
                rows.append([task["clue"] or "a fragment of the picture", f"{task['site']}: {task['title']}", PATHS[path], row["reason"]])
    return rows


# ── The run ───────────────────────────────────────────────

def git(*words):
    return subprocess.run(["git", *words], cwd=ROOT, capture_output=True, encoding="utf-8").stdout.strip()


def memories(names, folder, environment, steps):
    """Each path and part has its own process and its own memory, side by side."""
    def start(name, way):
        result = folder / f"{name}-{way}.json"
        journal = open(folder / f"{name}-{way}.txt", "w", encoding="utf-8")
        return result, journal, subprocess.Popen([sys.executable, HERE / "memory.py", folder, name, way, result], cwd=ROOT,
                                                 env=environment, stdout=journal, stderr=journal, creationflags=subprocess.CREATE_NO_WINDOW)
    results = {name: [] for name in names}
    for ways in steps:
        running = [(name, start(name, way)) for name in names for way in ways]
        try:
            for name, (result, journal, process) in running:
                code = process.wait(timeout=1800)
                journal.close()
                if code or not result.exists():
                    raise SystemExit(f"{result.stem} stopped: " + Path(journal.name).read_text("utf-8", "replace")[-1500:])
                results[name].append(json.loads(result.read_text("utf-8")))
        finally:
            for _, (_, _, process) in running:
                if process.poll() is None:
                    process.kill()
                    process.wait()
    return results


def main():
    options = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    options.add_argument("--part", choices=["development", "held-out", "both"], default="held-out")
    options.add_argument("--fast", action="store_true", help="the extension path only")
    options.add_argument("--keep", type=Path, help="new folder for the recording: pictures of the feeds and what the extension sent")
    options.add_argument("--replay", type=Path, help="folder made by --keep: no browser, only the memory is measured again")
    options.add_argument("--without", action="append", choices=["posts", "pictures"], default=[],
                         help="diagnosis: remove one known loss from the feed to see what it hides")
    options.add_argument("--out", type=Path, default=ROOT / "data" / "measures", help="folder of the two reports")
    options.add_argument("--port", type=int, default=int(os.environ.get("RESEEN_TEST_PORT", 47974)))
    given = options.parse_args()
    if tasks.frozen_digest() != tasks.FROZEN_SHA256:
        raise SystemExit("The frozen part changed: earlier numbers no longer compare. See tests/test_recovery_measure.py")
    if given.replay and (given.without or given.keep):
        options.error("--replay cannot be used with --without or --keep")
    names = ["development", "held-out"] if given.part == "both" else [given.part]
    started = time.time()
    environment = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONWARNINGS": "ignore"}
    environment.pop("RESEEN_LAUNCH", None)
    if "posts" in given.without:
        environment["RESEEN_SHORT_POSTS"] = os.environ["RESEEN_SHORT_POSTS"] = "1"
    folder = Path(tempfile.mkdtemp(prefix="reseen-measure-"))
    try:
        if given.replay:   # two showings never paint the same pictures at the same instants
            shutil.copytree(given.replay, folder, dirs_exist_ok=True)
            shown = 0
        else:
            shown = browser.show(names, folder, given.port, together=6, readable="pictures" in given.without)
        if given.keep:
            given.keep.mkdir(parents=True)
            for name in ("plan.json", "shown.json"):
                shutil.copy2(folder / name, given.keep / name)
            shutil.copytree(folder / "frames", given.keep / "frames")
        results = memories(names, folder, environment, [["extension"]] if given.fast else [["screen", "extension"], ["again"]])
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    report = {"when": time.strftime("%Y-%m-%d %H:%M"), "commit": git("rev-parse", "--short", "HEAD") or "unknown",
              "changed": bool(git("status", "--porcelain", "--", "daemon", "api", "ui", "browser-extension")),
              "machine": f"{platform.system()} {platform.version()}, {os.cpu_count()} logical processors", "without": sorted(set(given.without)),
              "frozen": tasks.FROZEN_SHA256, "replayed": bool(given.replay), "browser_seconds": round(shown, 1), "seconds": round(time.time() - started, 1), "parts": {}}
    for name in names:
        report["parts"][name] = {**summary(results[name]), "restart": restarted(results[name]),
                                 "rows": {path: rows for r in results[name] for path, rows in r["paths"].items() if path in PATHS}}
        if name == "development":
            report["parts"][name]["examples"] = examples(results[name])
    given.out.mkdir(parents=True, exist_ok=True)
    stem = given.out / (time.strftime("recovery-%Y%m%d-%H%M%S") + "-fast" * given.fast + "".join("-without-" + name for name in sorted(set(given.without))))
    stem.with_suffix(".json").write_text(json.dumps(report, ensure_ascii=False, indent=1), "utf-8")
    text = readable(report)
    stem.with_suffix(".md").write_text(text, "utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    print(text + "\n" + str(stem.with_suffix(".json")))
    leaks = [c for part in report["parts"].values() for c in part["controls"] if c["leaked"] or not c["neighbour_found"]]
    lost = sum(p["unexplained"] for part in report["parts"].values() for p in part["paths"].values())
    return 1 if leaks or lost or any(part["restart"] and part["restart"]["forbidden"] for part in report["parts"].values()) else 0


if __name__ == "__main__":
    sys.exit(main())
