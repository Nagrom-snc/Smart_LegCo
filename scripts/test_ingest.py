#!/usr/bin/env python3
"""Local checks for the daily ingest. No network."""

import contextlib
import io
import json
import sqlite3
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

import check_data
import fetch_day
import ingest
import store
from export_meetings_csv import load_snapshots, rows_from

HKT = fetch_day.HKT
LEGCO = "https://www.legco.gov.hk"
PAPER = f"{LEGCO}/yr2026/chinese/panels/ws/papers/ws20261109cb1-1387-1-c.pdf"
MINUTES = f"{LEGCO}/yr2026/chinese/panels/ws/minutes/ws20261109.pdf"
AGENDA = f"{LEGCO}/yr2026/chinese/panels/ws/agenda/ws20261109.htm"


def doc(url, role="agenda_paper", on_site=True, label="CB(1)1387/2026(01)", size=20):
    return {
        "url": url,
        "http_status": 200 if on_site else 404,
        "last_modified": "2026-11-08T02:00:00+00:00" if on_site else None,
        "bytes": size if on_site else None,
        "on_site_at_cutoff": on_site,
        "role": role,
        "paper_label": label,
        "title": label or "會議紀要",
        "item_key": "I" if role == "agenda_paper" else None,
    }


def meeting(meet_id, day, documents, agenda_url=AGENDA, motions=()):
    return {
        "meet_id": meet_id,
        "meeting_date": day,
        "start_time": f"{day}T09:00:00",
        "committee_name": "福利事務委員會會議",
        "agenda_url": agenda_url,
        "venue_name": "會議室1",
        "meeting_type": "開放",
        "follow_up_until": (date.fromisoformat(day) + timedelta(days=21)).isoformat(),
        "status": "complete" if any(d["role"] == "minutes" and d["on_site_at_cutoff"] for d in documents) else "open",
        "agenda_page": {"http_status": 200, "last_modified": None, "on_site_at_cutoff": True},
        "agenda_items": [{"item_key": "I", "title": "其他事項"}],
        "documents": list(documents),
        "motions": list(motions),
    }


class FakeLegCo:
    """Days map to meetings; refresh returns the next queued version of a meeting."""

    def __init__(self, days=None, refreshed=None, body=b"%PDF-1.4 test", fail_get=False):
        self.days = days or {}
        self.refreshed = refreshed or {}
        self.body = body
        self.fail_get = fail_get
        self.built, self.fetched = [], []

    def build_snapshot(self, day, now):
        self.built.append(day.isoformat())
        return {
            "as_of": fetch_day.cutoff_for(day).isoformat(),
            "observed_at": now.isoformat(),
            "meetings": json.loads(json.dumps(self.days.get(day.isoformat(), []))),
            "votes_after_cutoff": [],
        }

    def refresh(self, stored, cutoff):
        versions = self.refreshed.get(stored["meet_id"]) or [stored]
        return json.loads(json.dumps(versions.pop(0) if len(versions) > 1 else versions[0]))

    def get(self, url, method="GET"):
        self.fetched.append(url)
        if self.fail_get:
            raise OSError("network down")
        return 200, {}, self.body


def at(day, hour=15, minute=0):
    return datetime.fromisoformat(day).replace(hour=hour, minute=minute, tzinfo=HKT)


def quiet(fn, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*args, **kwargs)


class StorePathTest(unittest.TestCase):
    def test_path_comes_from_the_url_alone(self):
        self.assertEqual(store.store_path(PAPER), "data/pdf/yr2026/panels/ws/papers/ws20261109cb1-1387-1-c.pdf")
        self.assertEqual(
            store.store_path(f"{LEGCO}/general/chinese/sec/reports/c_2025.pdf"),
            "data/pdf/general/sec/reports/c_2025.pdf",
        )
        self.assertEqual(
            store.store_path("https://www.doj.gov.hk/en/hkiltta/pdf/booklet.pdf"),
            "data/pdf/external/www.doj.gov.hk/en/hkiltta/pdf/booklet.pdf",
        )

    def test_a_new_committee_needs_no_code_change(self):
        self.assertEqual(
            store.store_path(f"{LEGCO}/yr2026/chinese/bc/bc09/papers/hc20261113ls-61-c.pdf"),
            "data/pdf/yr2026/bc/bc09/papers/hc20261113ls-61-c.pdf",
        )

    def test_non_pdf_and_unsafe_urls_have_no_path(self):
        self.assertIsNone(store.store_path(AGENDA))
        self.assertIsNone(store.store_path(f"{LEGCO}/yr2026/chinese/%2e%2e/x.pdf"))
        self.assertIsNone(store.store_path(f"{LEGCO}/yr2026/chinese/a%2Fb.pdf"))
        self.assertIsNone(store.store_path("ftp://example.test/x.pdf"))
        self.assertIsNone(store.store_path(None))


class BoundaryTest(unittest.TestCase):
    def test_a_bills_committee_whose_time_note_names_the_council_is_not_a_council_meeting(self):
        self.assertFalse(fetch_day.is_council_meeting(f"{LEGCO}/yr2026/chinese/bc/bc107/agenda/bc10720261119.htm"))
        self.assertTrue(fetch_day.is_council_meeting(f"{LEGCO}/yr2026/chinese/counmtg/agenda/cm20261118.htm"))

    def test_minutes_follow_the_agenda_session_folder(self):
        self.assertEqual(
            fetch_day.minutes_url(f"{LEGCO}/yr2027/chinese/panels/ea/agenda/ea20271011.htm", date(2027, 10, 11)),
            f"{LEGCO}/yr2027/chinese/panels/ea/minutes/ea20271011.pdf",
        )
        self.assertEqual(
            fetch_day.minutes_url(f"{LEGCO}/yr2027/chinese/counmtg/agenda/cm20271013.htm", date(2027, 10, 13)),
            f"{LEGCO}/yr2027/chinese/counmtg/floor/cm20271013-confirm-ec.pdf",
        )


class NoAgendaYetTest(unittest.TestCase):
    """LegCo lists some meetings before their agenda page exists (30 Nov 2026)."""

    def setUp(self):
        self.calls = []
        self.real_get = fetch_day.get
        fetch_day.get = lambda url, method="GET": self.calls.append(url) or (404, {}, b"")

    def tearDown(self):
        fetch_day.get = self.real_get

    def test_a_meeting_with_no_agenda_url_is_kept_open_without_a_request(self):
        for empty in ("", None):
            row = {"meet_id": 9, "agenda_url_chi": empty, "subject_chi": "福利事務委員會會議",
                   "start_date_time": "2026-11-30T10:45:00", "venue_name_chi": "會議室1", "meeting_type_chi": "開放"}
            m = fetch_day.one_meeting(row, date(2026, 11, 30), fetch_day.cutoff_for(date(2026, 11, 30)), [])
            self.assertEqual((m["status"], m["documents"], m["agenda_url"]), ("open", [], ""))
        self.assertEqual(self.calls, [])

    def test_follow_up_looks_up_an_agenda_url_that_was_missing(self):
        real = (fetch_day.meetings_on, fetch_day.votes_on)
        fetch_day.meetings_on = lambda day: [{"meet_id": 1, "agenda_url_chi": AGENDA}]
        fetch_day.votes_on = lambda day, cutoff: ([], [])
        try:
            stored = dict(meeting(1, "2026-11-30", []), agenda_url="")
            fresh = ingest.LegCo().refresh(stored, fetch_day.cutoff_for(date(2026, 12, 1)))
        finally:
            fetch_day.meetings_on, fetch_day.votes_on = real
        self.assertEqual(fresh["agenda_url"], AGENDA)
        self.assertIn(AGENDA, self.calls)

    def test_a_later_reread_keeps_a_known_agenda_url(self):
        known = meeting(1, "2026-11-30", [])
        later = dict(known, agenda_url="")
        self.assertEqual(ingest.merge_meeting(known, later)["agenda_url"], AGENDA)


class MergeTest(unittest.TestCase):
    def test_two_documents_with_one_label_stay_two(self):
        first = doc(f"{LEGCO}/yr2026/chinese/counmtg/papers/q1.pdf", label="質詢")
        second = doc(f"{LEGCO}/yr2026/chinese/counmtg/papers/q2.pdf", label="質詢")
        self.assertEqual(len(ingest.merge_documents([first], [second])), 2)

    def test_one_pdf_listed_under_two_items_stays_two_rows(self):
        first = doc(MINUTES, label="2026年11月4日")
        first["item_key"] = "I"
        second = doc(MINUTES, label="會議紀要")
        second["item_key"] = "I"
        third = doc(MINUTES, label="會議紀要")
        third["item_key"] = "II"
        listed = [first, second, third]
        self.assertEqual(ingest.merge_documents(listed, []), listed)
        self.assertEqual(ingest.merge_documents(listed, [dict(d) for d in listed]), listed)

    def test_a_document_seen_on_the_site_is_not_lost_when_reread_later(self):
        seen = doc(PAPER)
        reuploaded = dict(seen, on_site_at_cutoff=False, last_modified="2026-11-30T09:00:00+00:00")
        self.assertEqual(ingest.merge_documents([seen], [reuploaded]), [seen])

    def test_complete_and_expired_are_final(self):
        done = meeting(1, "2026-11-09", [doc(MINUTES, role="minutes", label=None)])
        later = meeting(1, "2026-11-09", [doc(MINUTES, role="minutes", label=None, on_site=False)])
        merged = ingest.settle(ingest.merge_meeting(done, later), date(2026, 11, 20))
        self.assertEqual(merged["status"], "complete")


class RunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def snapshot(self, day):
        return json.loads((self.repo / "data" / "snapshots" / f"{day}.json").read_text(encoding="utf-8"))

    def test_before_cutoff_writes_nothing(self):
        source = FakeLegCo()
        code = quiet(ingest.main, ["--date", "2026-11-09", "--repo", str(self.repo)], now=at("2026-11-09", 14, 29), source=source)
        self.assertEqual(code, 0)
        self.assertEqual(source.built, [])
        self.assertFalse((self.repo / "data").exists())

    def test_run_stores_pdf_manifest_csv_and_passes_the_data_check(self):
        source = FakeLegCo({"2026-11-09": [meeting(1, "2026-11-09", [doc(PAPER), doc(AGENDA.replace(".htm", "-x.htm"))])]})
        result = ingest.run([date(2026, 11, 9)], at("2026-11-09"), self.repo, source=source)
        rel = store.store_path(PAPER)
        self.assertEqual(result["downloaded"], [rel])
        self.assertTrue((self.repo / rel).read_bytes().startswith(b"%PDF"))
        entry = store.load_manifest(self.repo)[rel]
        self.assertEqual(entry["sha256"], store.sha256_of(self.repo / rel))
        csv_text = (self.repo / "data" / "meetings.csv").read_text(encoding="utf-8-sig")
        self.assertIn(rel, csv_text)
        self.assertEqual(check_data.problems(self.repo, rehash=True)[0], [])
        with sqlite3.connect(self.repo / "data" / "legco.sqlite") as conn:
            self.assertEqual(conn.execute("SELECT local_path FROM document WHERE url = ?", (PAPER,)).fetchone()[0], rel)

    def test_a_second_run_downloads_nothing_and_changes_no_file(self):
        source = FakeLegCo({"2026-11-09": [meeting(1, "2026-11-09", [doc(PAPER)])]})
        ingest.run([date(2026, 11, 9)], at("2026-11-09"), self.repo, source=source)
        before = {p: p.read_bytes() for p in (self.repo / "data").rglob("*") if p.is_file() and p.suffix != ".sqlite"}
        again = ingest.run([], at("2026-11-10", 9), self.repo, source=source)
        after = {p: p.read_bytes() for p in (self.repo / "data").rglob("*") if p.is_file() and p.suffix != ".sqlite"}
        self.assertEqual(again["downloaded"], [])
        self.assertEqual(before, after)

    def test_a_run_that_crashes_while_downloading_is_redone(self):
        day = "2026-11-09"
        broken = FakeLegCo({day: [meeting(1, day, [doc(PAPER)])]}, fail_get=True)
        with self.assertRaises(OSError):
            quiet(ingest.main, ["--repo", str(self.repo)], now=at(day), source=broken)
        self.assertFalse((self.repo / "data" / "snapshots" / f"{day}.json").exists())
        retry = FakeLegCo({day: [meeting(1, day, [doc(PAPER)])]})
        self.assertEqual(quiet(ingest.main, ["--repo", str(self.repo)], now=at(day, 16), source=retry), 0)
        self.assertEqual(retry.built, [day])
        self.assertTrue((self.repo / store.store_path(PAPER)).is_file())

    def test_a_failed_download_exits_3_and_is_retried_next_run(self):
        day = "2026-11-09"
        bad = FakeLegCo({day: [meeting(1, day, [doc(PAPER)])]}, body=b"<html>busy</html>")
        self.assertEqual(quiet(ingest.main, ["--repo", str(self.repo)], now=at(day), source=bad), 3)
        self.assertTrue((self.repo / "data" / "snapshots" / f"{day}.json").exists())
        good = FakeLegCo()
        self.assertEqual(quiet(ingest.main, ["--repo", str(self.repo)], now=at(day, 18), source=good), 0)
        self.assertEqual(good.built, [])
        self.assertEqual(good.fetched, [PAPER])

    def test_missed_days_are_all_caught_up(self):
        source = FakeLegCo()
        ingest.run([date(2026, 11, 24)], at("2026-11-24"), self.repo, source=source)
        quiet(ingest.main, ["--repo", str(self.repo)], now=at("2026-11-27", 10), source=source)
        self.assertEqual(source.built, ["2026-11-24", "2026-11-25", "2026-11-26"])

    def test_follow_up_completes_a_meeting_and_a_replay_keeps_the_minutes(self):
        day = "2026-11-09"
        first = meeting(1, day, [doc(PAPER), doc(MINUTES, role="minutes", label=None, on_site=False)])
        with_minutes = meeting(1, day, [doc(PAPER), doc(MINUTES, role="minutes", label=None)])
        source = FakeLegCo({day: [first]}, refreshed={1: [with_minutes]})
        ingest.run([date(2026, 11, 9)], at(day), self.repo, source=source)
        self.assertEqual(self.snapshot(day)["meetings"][0]["status"], "open")
        ingest.run([date(2026, 11, 19)], at("2026-11-19"), self.repo, source=source)
        self.assertEqual(self.snapshot(day)["meetings"][0]["status"], "complete")
        self.assertTrue((self.repo / store.store_path(MINUTES)).is_file())
        ingest.run([date(2026, 11, 9)], at("2026-11-28"), self.repo, source=FakeLegCo({day: [first]}))
        replayed = self.snapshot(day)["meetings"][0]
        self.assertEqual(replayed["status"], "complete")
        self.assertTrue(any(d["url"] == MINUTES and d["on_site_at_cutoff"] for d in replayed["documents"]))
        self.assertEqual(check_data.problems(self.repo)[0], [])

    def test_window_expires_without_minutes(self):
        day = "2026-11-09"
        source = FakeLegCo({day: [meeting(1, day, [doc(MINUTES, role="minutes", label=None, on_site=False)])]})
        ingest.run([date(2026, 11, 9)], at(day), self.repo, source=source)
        ingest.run([date(2026, 11, 30)], at("2026-11-30"), self.repo, source=source)
        self.assertEqual(self.snapshot(day)["meetings"][0]["status"], "expired")

    def test_a_pdf_over_the_github_limit_is_recorded_once_and_not_fetched_again(self):
        day = "2026-11-09"
        source = FakeLegCo({day: [meeting(1, day, [doc(PAPER)])]}, body=b"%PDF" + b"0" * store.MAX_STORED_PDF)
        result = ingest.run([date(2026, 11, 9)], at(day), self.repo, source=source)
        rel = store.store_path(PAPER)
        self.assertEqual(result["omitted_large"], [rel])
        self.assertFalse((self.repo / rel).exists())
        ingest.run([], at("2026-11-10"), self.repo, source=source)
        self.assertEqual(source.fetched, [PAPER])
        row = rows_from(self.snapshot(day), store.load_manifest(self.repo))[0]
        self.assertEqual((row["網址"], row["本地路徑"]), (PAPER, ""))
        self.assertEqual(check_data.problems(self.repo)[0], [])

    def test_downloaded_at_does_not_depend_on_git_history(self):
        day = "2026-11-09"
        source = FakeLegCo({day: [meeting(1, day, [doc(PAPER)])]})
        ingest.run([date(2026, 11, 9)], at(day), self.repo, source=source)
        stamped = store.load_manifest(self.repo)[store.store_path(PAPER)]["downloaded_at"]
        ingest.run([date(2026, 11, 10)], at("2026-11-10"), self.repo, source=source)
        self.assertEqual(store.load_manifest(self.repo)[store.store_path(PAPER)]["downloaded_at"], stamped)
        self.assertEqual(stamped, "2026-11-09T07:00:00+00:00")

    def test_data_check_catches_a_misfiled_pdf_and_a_stale_csv(self):
        source = FakeLegCo({"2026-11-09": [meeting(1, "2026-11-09", [doc(PAPER)])]})
        ingest.run([date(2026, 11, 9)], at("2026-11-09"), self.repo, source=source)
        stray = self.repo / "data" / "事務委員會" / "福利事務委員會會議" / "2026-11-09" / "ws.pdf"
        stray.parent.mkdir(parents=True)
        stray.write_bytes(b"%PDF")
        (self.repo / "data" / "meetings.csv").write_text("stale", encoding="utf-8")
        found = check_data.problems(self.repo)[0]
        self.assertTrue(any(line.startswith("layout:") for line in found))
        self.assertTrue(any(line.startswith("csv:") for line in found))

    def test_a_rescheduled_meeting_moves_to_its_new_day(self):
        source = FakeLegCo({"2026-11-09": [meeting(1, "2026-11-09", [doc(PAPER)])],
                            "2026-11-12": [meeting(1, "2026-11-12", [doc(PAPER)])]})
        ingest.run([date(2026, 11, 9)], at("2026-11-09"), self.repo, source=source)
        ingest.run([date(2026, 11, 12)], at("2026-11-12"), self.repo, source=source)
        self.assertEqual(self.snapshot("2026-11-09")["meetings"], [])
        moved = self.snapshot("2026-11-12")["meetings"][0]
        self.assertEqual((moved["meeting_date"], moved["follow_up_until"]), ("2026-11-12", "2026-12-03"))
        self.assertEqual(check_data.problems(self.repo)[0], [])

    def test_an_open_meeting_past_its_window_expires_without_a_reread(self):
        day = "2026-11-09"
        source = FakeLegCo({day: [meeting(1, day, [doc(MINUTES, role="minutes", label=None, on_site=False)])]})
        ingest.run([date(2026, 11, 9)], at(day), self.repo, source=source)
        source.refresh = lambda *_: self.fail("a meeting past its window is not read again")
        ingest.run([date(2026, 12, 15)], at("2026-12-15"), self.repo, source=source)
        self.assertEqual(self.snapshot(day)["meetings"][0]["status"], "expired")

    def test_a_pdf_that_keeps_failing_is_given_up_after_the_cap(self):
        day = "2026-11-09"
        bad = FakeLegCo({day: [meeting(1, day, [doc(PAPER)])]}, body=b"Not Found")
        codes = [quiet(ingest.main, ["--repo", str(self.repo)], now=at(day) + timedelta(days=n), source=bad)
                 for n in range(store.MAX_FAILED_DOWNLOADS + 1)]
        self.assertEqual(codes[:-1], [3] * store.MAX_FAILED_DOWNLOADS)
        self.assertEqual(codes[-1], 0)
        self.assertEqual(len(bad.fetched), store.MAX_FAILED_DOWNLOADS)
        self.assertIn("omitted", store.load_manifest(self.repo)[store.store_path(PAPER)])
        row = rows_from(self.snapshot(day), store.load_manifest(self.repo))[0]
        self.assertEqual(row["本地路徑"], "")
        self.assertEqual(check_data.problems(self.repo)[0], [])

    def test_a_date_range_rereads_each_day_once_in_order(self):
        source = FakeLegCo()
        with self.assertRaises(SystemExit) as backwards, contextlib.redirect_stderr(io.StringIO()):
            ingest.main(["--date", "2026-11-25..2026-11-23", "--repo", str(self.repo)], now=at("2026-11-28"), source=source)
        self.assertEqual(backwards.exception.code, 2)
        self.assertEqual(source.built, [])
        code = quiet(ingest.main, ["--date", "2026-11-23..2026-11-26,2026-11-24", "--repo", str(self.repo)],
                     now=at("2026-11-28"), source=source)
        self.assertEqual(code, 0)
        self.assertEqual(source.built, ["2026-11-23", "2026-11-24", "2026-11-25", "2026-11-26"])

    def test_a_range_leaves_out_days_whose_cutoff_has_not_passed(self):
        source = FakeLegCo()
        quiet(ingest.main, ["--date", "2026-11-27..2026-11-28", "--repo", str(self.repo)], now=at("2026-11-28", 10), source=source)
        self.assertEqual(source.built, ["2026-11-27"])

    def test_loaded_snapshots_are_keyed_by_date(self):
        ingest.run([date(2026, 11, 9)], at("2026-11-09"), self.repo, source=FakeLegCo())
        self.assertEqual(list(load_snapshots(self.repo)), ["2026-11-09"])


if __name__ == "__main__":
    unittest.main()
