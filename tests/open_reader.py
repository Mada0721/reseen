"""An independent reader and writer of the open file: written from sdk/FORMAT.md alone, nothing of the app."""
import hashlib
import json
import sys

REQUIRED = {
    "manifest": "format version origin created_at scope encrypted pictures",
    "deletion": "of from to",
    "observation": "id time recorded_at source app title url text description tags metadata",
    "claim": "id kind title body status certainty version created_at updated_at",
    "evidence": "claim observation quote",
    "revision": "claim version title body status certainty reason changed_at evidence_count evidence",
    "project": "id name created_at observations",
    "end": "counts sha256",
}
OPTIONAL = {"deletion": {"origin"}, "observation": {"imported"}, "claim": {"imported"}, "project": {"imported"}}


def read(path):
    with open(path, "rb") as file:
        content = file.read()
    if not content.endswith(b"\n"):
        raise ValueError("cut")
    lines = content[:-1].split(b"\n")
    records = [json.loads(line) for line in lines[:1]]
    if records[0].get("format") != "reseen-memory" or records[0].get("version") != 1:
        raise ValueError("another format or version")
    records += [json.loads(line) for line in lines[1:]]
    counts = {}
    for record in records:
        kind = record["record"]
        fields = set(record) - {"record"}
        needed = set(REQUIRED[kind].split())
        if not needed <= fields or fields - needed - OPTIONAL.get(kind, set()):
            raise ValueError(f"fields of {kind}")
        if kind not in ("manifest", "end"):
            counts[kind] = counts.get(kind, 0) + 1
    end = records[-1]
    if end["record"] != "end" or end["counts"] != counts or \
            end["sha256"] != hashlib.sha256(content[:-len(lines[-1]) - 1]).hexdigest():
        raise ValueError("changed")
    return records


def write(path, records):
    """The same records in this program's own way of writing JSON: other spaces, other order, \\u escapes."""
    digest, counts = hashlib.sha256(), {}
    with open(path, "wb") as file:
        for record in records:
            if record["record"] == "end":
                continue
            if record["record"] != "manifest":
                counts[record["record"]] = counts.get(record["record"], 0) + 1
            line = json.dumps(record, sort_keys=True).encode("ascii") + b"\n"
            digest.update(line)
            file.write(line)
        file.write(json.dumps({"record": "end", "counts": counts, "sha256": digest.hexdigest()}).encode() + b"\n")


if __name__ == "__main__":
    write(sys.argv[2], read(sys.argv[1]))
