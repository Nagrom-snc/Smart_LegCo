#!/usr/bin/env python3
"""Read LegCo for one Hong Kong date as of its 14:30 cutoff.

This is the network boundary. It returns plain dicts and writes nothing.
A file counts as on the site only when its Last-Modified is at or before
the cutoff; a vote counts only when vote_time is at or before the cutoff.
"""

import email.utils
import json
import re
import ssl
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from html import unescape

HKT = timezone(timedelta(hours=8))
ROOT = "https://www.legco.gov.hk"
CTX = ssl._create_unverified_context()
UA = {"User-Agent": "SmartLegCo/fetch-day"}


def get(url, method="GET"):
    req = urllib.request.Request(url, method=method, headers=UA)
    delay = 2
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=60, context=CTX) as res:
                body = res.read() if method == "GET" else b""
                return res.status, res.headers, body
        except urllib.error.HTTPError as err:
            return err.code, err.headers, b""
        except urllib.error.URLError:
            if attempt == 3:
                raise
            time.sleep(delay)
            delay *= 2


def clean(html):
    text = re.sub(r"<[^>]+>", "", html)
    return re.sub(r"\s+", " ", unescape(text)).strip()


def absolute(href):
    if href.startswith("http"):
        return href
    return ROOT + href


def last_modified(headers):
    raw = headers.get("Last-Modified") if headers else None
    if not raw:
        return None
    return email.utils.parsedate_to_datetime(raw)


def meetings_on(day):
    filt = (
        f"year(start_date_time) eq {day.year} and "
        f"month(start_date_time) eq {day.month} and "
        f"day(start_date_time) eq {day.day}"
    )
    url = "https://app.legco.gov.hk/ScheduleDB/odata/Tmeeting?" + urllib.parse.urlencode(
        {"$format": "json", "$filter": filt, "$orderby": "start_date_time"}
    )
    _, _, body = get(url)
    return json.loads(body)["value"]


def votes_on(day, cutoff_local):
    filt = f"vote_date eq datetime'{day.isoformat()}T00:00:00'"
    grouped = {}
    skip = 0
    while True:
        url = "https://app.legco.gov.hk/vrdb/odata/vVotingResult?" + urllib.parse.urlencode(
            {
                "$format": "json",
                "$filter": filt,
                "$select": "type,vote_number,motion_ch,overall_result,vote_time",
                "$orderby": "vote_number",
                "$skip": str(skip),
                "$top": "400",
            }
        )
        _, _, body = get(url)
        rows = json.loads(body).get("value", [])
        if not rows:
            break
        for row in rows:
            key = (row.get("type"), row.get("vote_number"))
            grouped[key] = row
        skip += 400
    kept, later = [], []
    for (vote_type, number), row in sorted(grouped.items(), key=lambda item: item[0][1] or 0):
        stamp = datetime.fromisoformat(row["vote_time"]).replace(tzinfo=HKT)
        item = {
            "vote_type": vote_type,
            "vote_number": number,
            "motion_title": row.get("motion_ch"),
            "result": row.get("overall_result"),
            "vote_time": stamp.isoformat(),
        }
        (kept if stamp <= cutoff_local else later).append(item)
    return kept, later


def is_council_meeting(agenda_url):
    """Council sittings, continuations included, share a /counmtg/ agenda.

    The name is not used: a bills committee's time note can mention 立法會會議.
    """
    return "/counmtg/" in (agenda_url or "")


def session(agenda_url, day):
    """The /yrNNNN/ session folder the agenda lives in."""
    found = re.search(r"/(yr\d{4})/", agenda_url or "")
    return found.group(1) if found else f"yr{day.year}"


def probe(url, cutoff_utc):
    code, headers, _ = get(url, method="HEAD")
    modified = last_modified(headers)
    ready = code == 200 and modified is not None and modified <= cutoff_utc
    return {
        "url": url,
        "http_status": code,
        "last_modified": modified.isoformat() if modified else None,
        "bytes": int(headers.get("Content-Length") or 0) if code == 200 else None,
        "on_site_at_cutoff": ready,
    }


def parse_agenda(html, cutoff_utc):
    items = []
    documents = []
    parts = re.split(r'<div data-lang="chi" data-unit="', html)
    current = None
    for part in parts[1:]:
        unit = part.split('"', 1)[0]
        number = re.search(r'item[-_]num">(.*?)</div>', part)
        title = re.search(r'data-unit="text">(.*?)</div>', part[number.end():]) if number else None
        if not title:
            title = re.search(r'data-unit="title"><div>(.*?)</div>', part)
        if number and title and unit.startswith("section."):
            current = {"item_key": clean(number.group(1)).replace(".", ""), "title": clean(title.group(1))}
            items.append(current)
        if unit == "section.cm-present-paper" and not number:
            current = next((item for item in items if item["item_key"] == "I"), current)
        if unit == "question-details":
            question = clean(part.split(">", 1)[-1][:2500])
            key = f"II-{len([i for i in items if str(i['item_key']).startswith('II-')]) + 1:02d}"
            items.append({"item_key": key, "title": question[:80], "text": question})
        for href, label in re.findall(r'<a [^>]*href="([^"]+)"[^>]*>(.*?)</a>', part):
            if href.startswith("#") or href.endswith((".css", ".js", ".png", ".json")):
                continue
            info = probe(absolute(href), cutoff_utc)
            info.update(
                {
                    "role": "agenda_paper",
                    "paper_label": clean(label)[:80],
                    "title": clean(label),
                    "item_key": current["item_key"] if current else None,
                }
            )
            documents.append(info)
    return items, documents


def cutoff_for(day):
    return datetime(day.year, day.month, day.day, 14, 30, tzinfo=HKT)


def one_meeting(row, day, cutoff, kept_votes):
    cutoff_utc = cutoff.astimezone(timezone.utc)
    agenda_url = row.get("agenda_url_chi") or ""
    # LegCo can list a meeting before its agenda page exists. Keep it open;
    # follow-up looks the URL up again.
    code, headers, body = get(agenda_url) if agenda_url else (None, None, b"")
    page_modified = last_modified(headers)
    page_ready = code == 200 and page_modified is not None and page_modified <= cutoff_utc
    items, documents = ([], [])
    if page_ready:
        items, documents = parse_agenda(body.decode("utf-8", "replace"), cutoff_utc)
    minutes = probe(minutes_url(agenda_url, day), cutoff_utc) if minutes_url(agenda_url, day) else None
    if minutes:
        minutes.update({"role": "minutes", "paper_label": None, "title": "會議紀要", "item_key": None})
    voting_sheet = None
    council = is_council_meeting(agenda_url)
    if council:
        voting_sheet = probe(
            f"{ROOT}/{session(agenda_url, day)}/chinese/counmtg/voting/v{day.strftime('%Y%m%d')}.pdf",
            cutoff_utc,
        )
        voting_sheet.update({"role": "voting_sheet", "paper_label": None, "title": "表決結果", "item_key": None})
    motions = kept_votes if council else []
    stored_minutes = bool(minutes and minutes["on_site_at_cutoff"])
    committee = row["subject_chi"]
    docs = documents + [d for d in (minutes, voting_sheet) if d]
    return {
        "meet_id": row["meet_id"],
        "meeting_date": day.isoformat(),
        "start_time": row["start_date_time"],
        "committee_name": committee,
        "agenda_url": agenda_url,
        "venue_name": row.get("venue_name_chi"),
        "meeting_type": row.get("meeting_type_chi"),
        "follow_up_until": (day + timedelta(days=21)).isoformat(),
        "status": "complete" if stored_minutes else "open",
        "agenda_page": {
            "http_status": code,
            "last_modified": page_modified.isoformat() if page_modified else None,
            "on_site_at_cutoff": page_ready,
        },
        "agenda_items": items,
        "documents": docs,
        "motions": motions,
    }


def build_snapshot(day, now=None):
    cutoff = cutoff_for(day)
    rows = meetings_on(day)
    kept_votes, later_votes = votes_on(day, cutoff)
    observed = now.astimezone(timezone.utc) if now else datetime.now(timezone.utc)
    return {
        "as_of": cutoff.isoformat(),
        "observed_at": observed.isoformat(),
        "meetings": [one_meeting(row, day, cutoff, kept_votes) for row in rows],
        "votes_after_cutoff": later_votes,
    }


def minutes_url(agenda_url, day):
    stamp = day.strftime("%Y%m%d")
    year = session(agenda_url, day)
    if is_council_meeting(agenda_url):
        return f"{ROOT}/{year}/chinese/counmtg/floor/cm{stamp}-confirm-ec.pdf"
    match = re.search(r"/chinese/(.+)/agenda/([a-z0-9]+)\d{8}\.htm", agenda_url)
    if not match:
        return None
    folder, code = match.group(1), match.group(2)
    return f"{ROOT}/{year}/chinese/{folder}/minutes/{code}{stamp}.pdf"
