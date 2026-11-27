#!/usr/bin/env python3
"""Write data/meetings.csv from every data/snapshots/*.json.

Two row kinds share one file. 紀錄種類 tells them apart.

- 議程文件: one document listed on an agenda (role agenda_paper).
- 表決結果: one motion kept at the 14:30 cutoff, with 通過 or 否決.

Per-member votes are not stored or exported. Minutes and voting-sheet PDFs
are not agenda listings, so they are left out. Votes stored under
votes_after_cutoff are left out too.
"""

import csv
import io
import json
import sys
from pathlib import Path

import store

COLUMNS = (
    "紀錄種類",
    "日期",
    "時間",
    "地點",
    "委員會名稱",
    "議程項目",
    "文件名稱",
    "網址",
    "本地路徑",
    "表決編號",
    "議案",
    "整體結果",
    "表決時間",
    "下載時間",
    "SHA256",
)

RESULT_LABEL = {"Passed": "通過", "Negatived": "否決"}


def agenda_subject(meeting, item_key):
    if not item_key:
        return ""
    for item in meeting.get("agenda_items") or []:
        if item.get("item_key") == item_key:
            title = (item.get("title") or "").strip()
            return f"{item_key} {title}".strip()
    return str(item_key)


def blank():
    return {column: "" for column in COLUMNS}


def meeting_base(meeting, clock):
    row = blank()
    row["日期"] = meeting.get("meeting_date") or ""
    row["時間"] = clock
    row["地點"] = meeting.get("venue_name") or ""
    row["委員會名稱"] = meeting.get("committee_name") or ""
    return row


def vote_clock(value):
    if not value or "T" not in value:
        return ""
    return value.split("T", 1)[-1][:8]


def label(table, value):
    if value is None:
        return ""
    return table.get(value, str(value))


def rows_from(snapshot, manifest):
    rows = []
    for meeting in snapshot.get("meetings", []):
        start = meeting.get("start_time") or ""
        clock = start.split("T", 1)[-1][:5] if "T" in start else ""
        for doc in meeting.get("documents", []):
            if doc.get("role") != "agenda_paper":
                continue
            row = meeting_base(meeting, clock)
            row["紀錄種類"] = "議程文件"
            row["議程項目"] = agenda_subject(meeting, doc.get("item_key"))
            row["文件名稱"] = doc.get("title") or doc.get("paper_label") or ""
            row["網址"] = doc.get("url") or ""
            rel = store.store_path(doc.get("url"))
            entry = manifest.get(rel) if rel and doc.get("on_site_at_cutoff") else None
            if entry and not entry.get("omitted"):
                row["本地路徑"] = rel
                row["下載時間"] = entry.get("downloaded_at") or ""
                row["SHA256"] = entry.get("sha256") or ""
            rows.append(row)
        for motion in meeting.get("motions") or []:
            decision = meeting_base(meeting, clock)
            decision["紀錄種類"] = "表決結果"
            decision["表決編號"] = "" if motion.get("vote_number") is None else str(motion.get("vote_number"))
            decision["議案"] = motion.get("motion_title") or ""
            decision["整體結果"] = label(RESULT_LABEL, motion.get("result"))
            decision["表決時間"] = vote_clock(motion.get("vote_time") or "")
            rows.append(decision)
    return rows


def render_csv(snapshots, manifest):
    """CSV text, without the BOM, for snapshots given in date order."""
    handle = io.StringIO(newline="")
    writer = csv.DictWriter(handle, fieldnames=COLUMNS)
    writer.writeheader()
    for snapshot in snapshots:
        writer.writerows(rows_from(snapshot, manifest))
    return handle.getvalue()


def load_snapshots(repo):
    return {
        path.stem: json.loads(path.read_text(encoding="utf-8"))
        for path in sorted((Path(repo) / "data" / "snapshots").glob("*.json"))
    }


def write_meetings_csv(repo, snapshots=None, manifest=None):
    repo = Path(repo)
    snapshots = load_snapshots(repo) if snapshots is None else snapshots
    manifest = store.load_manifest(repo) if manifest is None else manifest
    text = render_csv((snapshots[day] for day in sorted(snapshots)), manifest)
    out = repo / "data" / "meetings.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(("\ufeff" + text).encode("utf-8"))
    return out, text.count("\r\n") - 1


def main():
    path, count = write_meetings_csv(Path(__file__).resolve().parents[1])
    print(f"{path} {count}")


if __name__ == "__main__":
    sys.exit(main())
