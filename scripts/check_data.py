#!/usr/bin/env python3
"""Fail when data/ breaks the storage rules. No network.

    python3 scripts/check_data.py           # rules below
    python3 scripts/check_data.py --hash    # also re-hash every stored PDF

CI runs this before any ingest commit and on every pull request.
"""

import argparse
import collections
import json
import re
import sys
from pathlib import Path

import store
from export_meetings_csv import render_csv

SNAPSHOT_NAME = re.compile(r"^data/snapshots/\d{4}-\d{2}-\d{2}\.json$")
ALLOWED = (
    lambda rel: rel == "data/meetings.csv",
    lambda rel: rel == store.MANIFEST,
    lambda rel: SNAPSHOT_NAME.match(rel) is not None,
    lambda rel: rel.startswith("data/pdf/") and rel.endswith(".pdf"),
    lambda rel: rel.endswith(".sqlite"),
)
STORE_FIELDS = ("local_path", "sha256", "downloaded_at")


def problems(repo, rehash=False):
    repo = Path(repo)
    data = repo / "data"
    found = []
    files = sorted(p.relative_to(repo).as_posix() for p in data.rglob("*") if p.is_file())
    for rel in files:
        if not any(rule(rel) for rule in ALLOWED):
            found.append(f"layout: {rel} is outside data/snapshots, data/pdf and data/meetings.csv")

    snapshots = {}
    owner = {}
    pdf_urls = set()
    for path in sorted((data / "snapshots").glob("*.json")):
        day = path.stem
        payload = json.loads(path.read_text(encoding="utf-8"))
        snapshots[day] = payload
        for meeting in payload.get("meetings") or []:
            meet_id = meeting.get("meet_id")
            if meeting.get("meeting_date") != day:
                found.append(f"snapshot: meeting {meet_id} dated {meeting.get('meeting_date')} is in {path.name}")
            if meet_id in owner:
                found.append(f"snapshot: meeting {meet_id} is in both {owner[meet_id]} and {path.name}")
            owner[meet_id] = path.name
            council = "/counmtg/" in (meeting.get("agenda_url") or "")
            if not council and meeting.get("motions"):
                found.append(f"votes: meeting {meet_id} is not a Council meeting but has {len(meeting['motions'])} motions")
            for doc in meeting.get("documents") or []:
                for field in STORE_FIELDS:
                    if field in doc:
                        found.append(f"snapshot: {path.name} meeting {meet_id} still carries {field}; storage lives in {store.MANIFEST}")
                        break
                if not council and doc.get("role") == "voting_sheet":
                    found.append(f"votes: meeting {meet_id} is not a Council meeting but has a voting sheet")
                if doc.get("on_site_at_cutoff") and store.store_path(doc.get("url")):
                    pdf_urls.add(doc["url"])

    manifest = store.load_manifest(repo)
    on_disk = {rel for rel in files if rel.startswith("data/pdf/") and rel.endswith(".pdf")}
    for rel, entry in sorted(manifest.items()):
        expected = store.store_path(entry.get("url"))
        if expected != rel:
            found.append(f"manifest: {rel} should be at {expected} for {entry.get('url')}")
        if not store.is_stored(entry):
            if rel in on_disk:
                found.append(f"manifest: {rel} has no sha256 or is omitted but the file is on disk")
            continue
        if rel not in on_disk:
            found.append(f"manifest: {rel} is listed but missing on disk")
            continue
        size = (repo / rel).stat().st_size
        if size != entry.get("bytes"):
            found.append(f"manifest: {rel} is {size} bytes on disk, manifest says {entry.get('bytes')}")
        elif rehash and store.sha256_of(repo / rel) != entry.get("sha256"):
            found.append(f"manifest: {rel} sha256 differs from the manifest")
        if entry.get("url") not in pdf_urls:
            found.append(f"manifest: {rel} is stored but no snapshot lists {entry.get('url')} as on the site")
    for rel in sorted(on_disk - set(manifest)):
        found.append(f"orphan: {rel} is on disk but not in {store.MANIFEST}")

    by_hash = collections.defaultdict(list)
    for rel, entry in manifest.items():
        if entry.get("sha256"):
            by_hash[entry["sha256"]].append(entry["url"])

    csv_path = data / "meetings.csv"
    expected_csv = render_csv(snapshots.values(), manifest)
    if not csv_path.is_file() or csv_path.read_bytes().decode("utf-8-sig") != expected_csv:
        found.append("csv: data/meetings.csv is not what the snapshots and manifest produce; run scripts/export_meetings_csv.py")

    pending = sorted(url for url in pdf_urls if not store.is_stored(manifest.get(store.store_path(url))) and not (manifest.get(store.store_path(url)) or {}).get("omitted"))
    shared = sum(1 for urls in by_hash.values() if len(urls) > 1)
    return found, {"pdf_stored": len(on_disk), "pdf_pending_download": len(pending), "same_bytes_at_several_urls": shared}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument("--hash", action="store_true", help="re-hash every stored PDF")
    args = parser.parse_args(argv)
    found, stats = problems(args.repo, rehash=args.hash)
    for line in found:
        print(line)
    print(json.dumps({"problems": len(found), **stats}, ensure_ascii=False))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
