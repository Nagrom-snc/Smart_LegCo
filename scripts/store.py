"""Where a PDF lives on disk, and the record of what has been downloaded.

A PDF's path is a pure function of its URL. LegCo's URL path is already a
unique, stable name for the file, so the store mirrors it:

    https://www.legco.gov.hk/yr2026/chinese/panels/ea/papers/ea20261124cb1-1479-1-c.pdf
    -> data/pdf/yr2026/panels/ea/papers/ea20261124cb1-1479-1-c.pdf

Files from other hosts go under data/pdf/external/<host>/. No meeting,
committee name or ingest order takes part, so the same URL always lands on
the same path and a new committee needs no code change.

data/pdf/manifest.json records each stored file once, keyed by path:
url, bytes, sha256 and the time it was downloaded. Snapshots record what
was on the site; the manifest records what is on disk.
"""

import hashlib
import json
import urllib.parse
from pathlib import Path

LEGCO_HOST = "www.legco.gov.hk"
MAX_STORED_PDF = 100_000_000
MAX_FAILED_DOWNLOADS = 7
MANIFEST = "data/pdf/manifest.json"


def store_path(url):
    """Repo-relative path for a PDF URL, or None when the URL is not a PDF."""
    parsed = urllib.parse.urlparse(url or "")
    if parsed.scheme not in ("http", "https") or not parsed.path.lower().endswith(".pdf"):
        return None
    segments = [urllib.parse.unquote(part) for part in parsed.path.split("/") if part]
    if any(part in (".", "..") or "/" in part or "\\" in part for part in segments):
        return None
    host = parsed.netloc.lower()
    if host == LEGCO_HOST:
        if len(segments) > 2 and segments[1] == "chinese":
            segments = [segments[0]] + segments[2:]
        return "data/pdf/" + "/".join(segments)
    return "data/pdf/external/" + host + "/" + "/".join(segments)


def sha256_of(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_manifest(repo):
    path = Path(repo) / MANIFEST
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def dump_json(payload):
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def save_manifest(repo, manifest):
    path = Path(repo) / MANIFEST
    path.parent.mkdir(parents=True, exist_ok=True)
    write_if_changed(path, dump_json(manifest))


def write_if_changed(path, text):
    """Write text atomically. Returns False when the file already holds it."""
    path = Path(path)
    if path.is_file() and path.read_text(encoding="utf-8") == text:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)
    return True


def is_stored(entry):
    """A manifest entry describes a file on disk only once it has a sha256."""
    return bool(entry and entry.get("sha256") and not entry.get("omitted"))


def stored(manifest, repo, rel):
    entry = manifest.get(rel)
    if not is_stored(entry):
        return False
    target = Path(repo) / rel
    return target.is_file() and target.stat().st_size == entry.get("bytes")


def download_missing(urls, repo, manifest, get, now):
    """Fetch every PDF URL whose file is not stored yet. Mutates manifest.

    Returns (saved, failed, omitted) as lists of repo-relative paths;
    failed holds (path, http_status) pairs. A URL is retried on later runs
    until it has failed MAX_FAILED_DOWNLOADS times, then marked omitted.
    """
    saved, failed, omitted = [], [], []
    for url in sorted(set(urls)):
        rel = store_path(url)
        if rel is None or stored(manifest, repo, rel) or (manifest.get(rel) or {}).get("omitted"):
            continue
        code, _headers, body = get(url)
        if code != 200 or not body.startswith(b"%PDF"):
            entry = manifest.setdefault(rel, {"url": url})
            entry["failed_downloads"] = entry.get("failed_downloads", 0) + 1
            if entry["failed_downloads"] >= MAX_FAILED_DOWNLOADS:
                entry["omitted"] = f"download failed {entry['failed_downloads']} times, last HTTP {code}"
            failed.append((rel, code))
            continue
        if len(body) > MAX_STORED_PDF:
            manifest[rel] = {"url": url, "bytes": len(body), "omitted": "larger than GitHub's 100 MB limit"}
            omitted.append(rel)
            continue
        target = Path(repo) / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_bytes(body)
        tmp.replace(target)
        manifest[rel] = {
            "url": url,
            "bytes": len(body),
            "sha256": hashlib.sha256(body).hexdigest(),
            "downloaded_at": now.isoformat(),
        }
        saved.append(rel)
    return saved, failed, omitted
