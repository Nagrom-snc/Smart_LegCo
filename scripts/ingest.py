#!/usr/bin/env python3
"""Daily LegCo ingest. GitHub Actions and a local run share one command.

    python3 scripts/ingest.py                  # catch up every missed day
    python3 scripts/ingest.py --date 2026-11-20
    python3 scripts/ingest.py --date 2026-11-23..2026-11-26

With no date, every Hong Kong day from the day after the latest snapshot up
to the latest day whose 14:30 cutoff has passed is ingested, at most
CATCH_UP_DAYS of them. When none is missing the run still retries failed
downloads and rewrites the CSV, so a rerun converges instead of skipping.

--date reads those days again, each at its own cutoff, and merges the result into
the stored snapshot. What an earlier run stored is kept: a document seen on
the site stays, and complete or expired meetings stay that way. Before
14:30 on a chosen date that date is left out; when none is due the run
reads nothing and writes nothing.

Open meetings from earlier days are read again on each run day until their
minutes are on the site or follow_up_until has passed.

Write order is PDFs, manifest, earlier snapshots, then the ingested day's
snapshot. That snapshot is the marker of a finished day, so a run that
stops early leaves the day missing and the next run does it again.

Exit status 0 is success, 3 means some PDFs failed to download and will be
retried, anything else is a crash.
"""

import argparse
import json
import sqlite3
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import fetch_day
import store
from export_meetings_csv import load_snapshots, write_meetings_csv

HKT = fetch_day.HKT
CATCH_UP_DAYS = 14
EXIT_DOWNLOAD_FAILED = 3
TERMINAL = ("complete", "expired")
MAX_DATE_RANGE = 31


class LegCo:
    """The real site. Tests pass an object with the same three methods."""

    def __init__(self):
        self._votes = {}

    get = staticmethod(fetch_day.get)

    def build_snapshot(self, day, now):
        return fetch_day.build_snapshot(day, now=now)

    def refresh(self, meeting, cutoff):
        day = date.fromisoformat(meeting["meeting_date"])
        if (day, cutoff) not in self._votes:
            self._votes[(day, cutoff)] = fetch_day.votes_on(day, cutoff)[0]
        agenda_url = meeting.get("agenda_url") or ""
        if not agenda_url:
            listed = [r for r in fetch_day.meetings_on(day) if r.get("meet_id") == meeting["meet_id"]]
            agenda_url = (listed[0].get("agenda_url_chi") or "") if listed else ""
        row = {
            "meet_id": meeting["meet_id"],
            "agenda_url_chi": agenda_url,
            "subject_chi": meeting["committee_name"],
            "start_date_time": meeting["start_time"],
            "venue_name_chi": meeting["venue_name"],
            "meeting_type_chi": meeting["meeting_type"],
        }
        return fetch_day.one_meeting(row, day, cutoff, self._votes[(day, cutoff)])


def doc_key(doc):
    """One listing on an agenda. The same PDF linked under two items, or by two
    link texts, is two listings and two CSV rows, as the agenda shows it."""
    return (
        doc.get("role") or "",
        doc.get("item_key") or "",
        (doc.get("paper_label") or "").strip(),
        (doc.get("title") or "").strip(),
        (doc.get("url") or "").strip(),
    )


def merge_by(old, new, key):
    merged = {key(item): item for item in old or []}
    for item in new or []:
        merged[key(item)] = item
    return list(merged.values())


def merge_documents(old, new):
    """The first on-site observation of a document wins and is never dropped."""
    merged = {doc_key(doc): doc for doc in old or []}
    for doc in new or []:
        previous = merged.get(doc_key(doc))
        if previous is None or (doc.get("on_site_at_cutoff") and not previous.get("on_site_at_cutoff")):
            merged[doc_key(doc)] = doc
    return list(merged.values())


def merge_meeting(old, new):
    if old is None:
        return new
    merged = dict(old)
    for field in ("start_time", "committee_name", "agenda_url", "venue_name", "meeting_type"):
        if new.get(field) not in (None, ""):
            merged[field] = new[field]
    if (new.get("agenda_page") or {}).get("on_site_at_cutoff") or not (old.get("agenda_page") or {}).get("on_site_at_cutoff"):
        merged["agenda_page"] = new.get("agenda_page")
    merged["agenda_items"] = merge_by(old.get("agenda_items"), new.get("agenda_items"), lambda item: item["item_key"])
    merged["documents"] = merge_documents(old.get("documents"), new.get("documents"))
    merged["motions"] = merge_by(
        old.get("motions"), new.get("motions"), lambda motion: (motion.get("vote_type"), motion.get("vote_number"))
    )
    return merged


def minutes_on_site(meeting):
    return any(doc.get("role") == "minutes" and doc.get("on_site_at_cutoff") for doc in meeting.get("documents") or [])


def settle(meeting, run_day):
    if meeting.get("status") in TERMINAL:
        return meeting
    if minutes_on_site(meeting):
        meeting["status"] = "complete"
    elif run_day.isoformat() >= meeting["follow_up_until"]:
        meeting["status"] = "expired"
    else:
        meeting["status"] = "open"
    return meeting


def merge_snapshot(stored, fresh, day):
    payload = dict(stored) if stored else {"meetings": []}
    payload["as_of"] = fresh["as_of"]
    payload["observed_at"] = fresh["observed_at"]
    payload["votes_after_cutoff"] = fresh.get("votes_after_cutoff") or []
    by_id = {meeting["meet_id"]: meeting for meeting in payload["meetings"]}
    for meeting in fresh["meetings"]:
        by_id[meeting["meet_id"]] = settle(merge_meeting(by_id.get(meeting["meet_id"]), meeting), day)
    payload["meetings"] = list(by_id.values())
    return payload


def take_moved(snapshots, fresh, day):
    """Remove meetings that LegCo now lists on day from the other days they were stored on."""
    wanted = {meeting["meet_id"] for meeting in fresh["meetings"]}
    moved = []
    for other, payload in snapshots.items():
        if other == day.isoformat():
            continue
        keep = []
        for meeting in payload.get("meetings") or []:
            if meeting["meet_id"] in wanted:
                moved.append(dict(meeting, meeting_date=day.isoformat(), follow_up_until=(day + timedelta(days=21)).isoformat(),
                                  status="open" if meeting.get("status") == "expired" else meeting.get("status")))
            else:
                keep.append(meeting)
        payload["meetings"] = keep
    return moved


def follow_up(snapshots, run_day, source):
    cutoff = fetch_day.cutoff_for(run_day)
    followed = []
    for day in sorted(snapshots):
        if day >= run_day.isoformat():
            continue
        meetings = snapshots[day]["meetings"]
        for index, meeting in enumerate(meetings):
            if meeting.get("status") != "open":
                continue
            if meeting["follow_up_until"] < run_day.isoformat():
                settle(meeting, run_day)
                continue
            meetings[index] = settle(merge_meeting(meeting, source.refresh(meeting, cutoff)), run_day)
            followed.append(meeting["meet_id"])
    return followed


def pdf_urls(snapshots):
    return [
        doc["url"]
        for payload in snapshots.values()
        for meeting in payload.get("meetings") or []
        for doc in meeting.get("documents") or []
        if doc.get("on_site_at_cutoff") and store.store_path(doc.get("url"))
    ]


def due_day(now):
    """Latest Hong Kong date whose 14:30 cutoff has already passed."""
    today = now.astimezone(HKT).date()
    if now >= fetch_day.cutoff_for(today):
        return today
    return today - timedelta(days=1)


def missing_days(now, snapshots):
    due = due_day(now)
    if not snapshots:
        return [due]
    start = max(due - timedelta(days=CATCH_UP_DAYS - 1), date.fromisoformat(max(snapshots)) + timedelta(days=1))
    return [start + timedelta(days=offset) for offset in range((due - start).days + 1)]


def parse_days(text):
    """YYYY-MM-DD, a range A..B, or a comma list of either, as sorted dates."""
    days = set()
    for part in text.replace(" ", "").split(","):
        if not part:
            continue
        first, _, last = part.partition("..")
        start = date.fromisoformat(first)
        end = date.fromisoformat(last) if last else start
        if end < start:
            raise ValueError(f"{part}: the range ends before it starts")
        days.update(start + timedelta(days=offset) for offset in range((end - start).days + 1))
    if not days:
        raise ValueError("no date given")
    if len(days) > MAX_DATE_RANGE:
        raise ValueError(f"{len(days)} days asked for; at most {MAX_DATE_RANGE} per run")
    return sorted(days)


def snapshot_text(payload):
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def run(days, now, repo, source=None, follow=True):
    repo = Path(repo)
    source = source or LegCo()
    snapshots = load_snapshots(repo)
    followed = []
    for day in days:
        fresh = source.build_snapshot(day, now)
        stored = snapshots.get(day.isoformat()) or {"meetings": []}
        stored = dict(stored, meetings=stored["meetings"] + take_moved(snapshots, fresh, day))
        snapshots[day.isoformat()] = merge_snapshot(stored, fresh, day)
        if follow:
            followed += follow_up(snapshots, day, source)

    manifest = store.load_manifest(repo)
    saved, failed, omitted = store.download_missing(
        pdf_urls(snapshots), repo, manifest, source.get, now.astimezone(timezone.utc)
    )
    store.save_manifest(repo, manifest)
    ingested = {day.isoformat() for day in days}
    for day in sorted(snapshots, key=lambda day: (day in ingested, day)):
        store.write_if_changed(repo / "data" / "snapshots" / f"{day}.json", snapshot_text(snapshots[day]))
    _csv, rows = write_meetings_csv(repo, snapshots, manifest)
    export_sqlite(repo / "data" / "legco.sqlite", snapshots, manifest)
    return {
        "days": sorted(ingested),
        "followed": followed,
        "downloaded": saved,
        "download_failures": failed,
        "omitted_large": omitted,
        "csv_rows": rows,
    }


SCHEMA = """
CREATE TABLE meeting (
    meet_id INTEGER PRIMARY KEY, meeting_date TEXT NOT NULL, start_time TEXT,
    committee_name TEXT NOT NULL, agenda_url TEXT, venue_name TEXT, meeting_type TEXT,
    follow_up_until TEXT NOT NULL, status TEXT NOT NULL
);
CREATE TABLE agenda_item (meet_id INTEGER NOT NULL, item_key TEXT NOT NULL, title TEXT, PRIMARY KEY (meet_id, item_key));
CREATE TABLE document (
    meet_id INTEGER NOT NULL, role TEXT NOT NULL, doc_key TEXT NOT NULL, paper_label TEXT, title TEXT,
    url TEXT, local_path TEXT, item_key TEXT, on_site_at_cutoff INTEGER, sha256 TEXT, downloaded_at TEXT,
    PRIMARY KEY (meet_id, role, doc_key)
);
CREATE TABLE motion (
    meet_id INTEGER NOT NULL, vote_type TEXT NOT NULL, vote_number INTEGER NOT NULL,
    motion_title TEXT, result TEXT, vote_time TEXT, PRIMARY KEY (meet_id, vote_type, vote_number)
);
"""


def export_sqlite(path, snapshots, manifest):
    """Rebuild the four-table database from the snapshots. It is a view, not a source."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.unlink(missing_ok=True)
    conn = sqlite3.connect(tmp)
    try:
        conn.executescript(SCHEMA)
        for day in sorted(snapshots):
            for m in snapshots[day].get("meetings") or []:
                conn.execute(
                    "INSERT OR REPLACE INTO meeting VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (m["meet_id"], m["meeting_date"], m.get("start_time"), m["committee_name"], m.get("agenda_url"),
                     m.get("venue_name"), m.get("meeting_type"), m["follow_up_until"], m["status"]),
                )
                for item in m.get("agenda_items") or []:
                    conn.execute("INSERT OR REPLACE INTO agenda_item VALUES (?, ?, ?)", (m["meet_id"], item["item_key"], item.get("title")))
                for doc in m.get("documents") or []:
                    rel = store.store_path(doc.get("url"))
                    entry = manifest.get(rel) if rel and doc.get("on_site_at_cutoff") else None
                    entry = entry if store.is_stored(entry) else {}
                    key = doc_key(doc)
                    conn.execute(
                        "INSERT OR REPLACE INTO document VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (m["meet_id"], doc.get("role"), "|".join(key), doc.get("paper_label"),
                         doc.get("title"), doc.get("url"), rel if entry else None, doc.get("item_key"),
                         1 if doc.get("on_site_at_cutoff") else 0, entry.get("sha256"), entry.get("downloaded_at")),
                    )
                for v in m.get("motions") or []:
                    conn.execute(
                        "INSERT OR REPLACE INTO motion VALUES (?, ?, ?, ?, ?, ?)",
                        (m["meet_id"], v.get("vote_type") or "", v.get("vote_number") or 0, v.get("motion_title"),
                         v.get("result"), v.get("vote_time")),
                    )
        conn.commit()
    finally:
        conn.close()
    tmp.replace(path)


def main(argv=None, now=None, source=None):
    parser = argparse.ArgumentParser(description="Run the 14:30 HKT LegCo ingest.")
    parser.add_argument(
        "--date",
        help="Read these Hong Kong dates again: YYYY-MM-DD, A..B or a comma list. Omit to catch up missed days.",
    )
    parser.add_argument("--repo", default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument("--no-follow-up", action="store_true", help="Do not re-read earlier open meetings.")
    args = parser.parse_args(argv)
    now = now or datetime.now(HKT)
    if args.date:
        try:
            asked = parse_days(args.date)
        except ValueError as err:
            parser.error(f"--date {args.date}: {err}")
        days = [day for day in asked if now >= fetch_day.cutoff_for(day)]
        if not days:
            cutoff = fetch_day.cutoff_for(asked[0])
            print(json.dumps({"skipped": True, "reason": "before 14:30 HKT", "cutoff": cutoff.isoformat(), "date": asked[-1].isoformat()}))
            return 0
    else:
        days = missing_days(now, load_snapshots(args.repo))
    result = run(days, now, args.repo, source=source, follow=not args.no_follow_up)
    result["date"] = max(result["days"]) if result["days"] else due_day(now).isoformat()
    print(json.dumps(result, ensure_ascii=False))
    return EXIT_DOWNLOAD_FAILED if result["download_failures"] else 0


if __name__ == "__main__":
    sys.exit(main())
