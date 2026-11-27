#!/usr/bin/env python3
"""One-off move from the committee/date folders to the URL-mirror layout.

    data/<類別>/<委員會>/<日期>/x.pdf  ->  data/pdf/<URL path>/x.pdf
    data/<日期>/snapshot.json          ->  data/snapshots/<日期>.json

Each stored PDF gets one entry in data/pdf/manifest.json. Snapshot documents
lose local_path, sha256 and downloaded_at. Council votes and voting sheets
are dropped from meetings whose agenda is not under /counmtg/.

Safe to run again: a second run finds nothing to move and changes nothing.
It stops before deleting anything when two different files claim one path.
"""

import json
import re
import sys
from pathlib import Path

import store

DATE_DIR = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def migrate(repo):
    repo = Path(repo)
    data = repo / "data"
    manifest = store.load_manifest(repo)
    moves, dedup, dropped_votes = {}, [], []
    old_snapshots = sorted(p for p in data.glob("*/snapshot.json") if DATE_DIR.match(p.parent.name))
    converted = {}
    for path in old_snapshots:
        payload = json.loads(path.read_text(encoding="utf-8"))
        for meeting in payload.get("meetings") or []:
            council = "/counmtg/" in (meeting.get("agenda_url") or "")
            if not council and meeting.get("motions"):
                dropped_votes.append((meeting["meet_id"], len(meeting["motions"])))
                meeting["motions"] = []
            documents = []
            for doc in meeting.get("documents") or []:
                if not council and doc.get("role") == "voting_sheet":
                    continue
                old = doc.pop("local_path", None)
                downloaded_at = doc.pop("downloaded_at", None)
                doc.pop("sha256", None)
                new = store.store_path(doc.get("url"))
                if old and new and (repo / old).is_file():
                    moves.setdefault(old, new)
                    if moves[old] != new:
                        raise SystemExit(f"{old} is claimed by two URLs: {moves[old]} and {new}")
                    entry = manifest.setdefault(new, {"url": doc["url"]})
                    if downloaded_at and (not entry.get("downloaded_at") or downloaded_at < entry["downloaded_at"]):
                        entry["downloaded_at"] = downloaded_at
                elif new and doc.get("on_site_at_cutoff") and (doc.get("bytes") or 0) > store.MAX_STORED_PDF:
                    manifest.setdefault(
                        new,
                        {"url": doc["url"], "bytes": doc["bytes"], "omitted": "larger than GitHub's 100 MB limit"},
                    )
                documents.append(doc)
            meeting["documents"] = documents
        converted[path.parent.name] = payload

    for old, new in sorted(moves.items()):
        source, target = repo / old, repo / new
        if target.is_file():
            if store.sha256_of(source) != store.sha256_of(target):
                raise SystemExit(f"{old} and {new} differ; nothing deleted")
            dedup.append(old)
            source.unlink()
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            source.replace(target)

    for rel, entry in manifest.items():
        target = repo / rel
        if target.is_file() and not entry.get("omitted"):
            entry["bytes"] = target.stat().st_size
            entry["sha256"] = store.sha256_of(target)

    leftovers = sorted(
        p.relative_to(repo).as_posix()
        for p in data.rglob("*.pdf")
        if not p.relative_to(repo).as_posix().startswith("data/pdf/")
    )
    if leftovers:
        raise SystemExit("PDFs no snapshot points at, left in place:\n" + "\n".join(leftovers))

    for day, payload in converted.items():
        store.write_if_changed(data / "snapshots" / f"{day}.json", json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    for path in old_snapshots:
        path.unlink()
    store.save_manifest(repo, manifest)

    for folder in sorted((p for p in data.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
        if not any(folder.iterdir()):
            folder.rmdir()

    from export_meetings_csv import write_meetings_csv

    write_meetings_csv(repo)
    return {
        "snapshots_moved": len(old_snapshots),
        "pdf_moved": len(moves) - len(dedup),
        "pdf_duplicates_removed": dedup,
        "votes_dropped_from_non_council_meetings": dropped_votes,
        "manifest_entries": len(manifest),
    }


def main():
    print(json.dumps(migrate(Path(__file__).resolve().parents[1]), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    sys.exit(main())
