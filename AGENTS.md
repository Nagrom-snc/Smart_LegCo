# Working in this repo

## data/ has one writer

Only the Daily ingest workflow (`.github/workflows/daily-ingest.yml`) writes
`data/`. Do not run the ingest and commit its output from a code branch, and do
not open a branch per day by hand. Two writers produced two different
versions of 26 and 27 Nov 2026 that could not both merge.

To fill a missed or wrong day, run the workflow from the Actions tab with
`date` set. With `date` empty it catches up every missed day on its own.

A code branch may change `data/` only through a committed script that a
reviewer can rerun, like `scripts/migrate_layout.py`.

## Layout

```
data/snapshots/YYYY-MM-DD.json   what LegCo showed at 14:30 HKT that day, plus follow-up
data/pdf/<URL path>              each PDF once, at the path its URL gives (scripts/store.py)
data/pdf/manifest.json           bytes, sha256 and download time of each stored PDF
data/meetings.csv                generated from the two above; never edit by hand
```

The full tree, who calls whom, and the day, meeting and PDF state charts are in
`docs/repo-structure.md` and `docs/daily-meeting-ingest-plan.md`.

A PDF's path comes from its URL alone. Do not add committee or date folders,
and do not add a table of committees: a new committee must need no code change.

## Before you push

```bash
python3 -m unittest discover -s scripts -p "test_*.py"
```

```bash
python3 scripts/check_data.py
```

Both run in CI on every pull request and before every ingest commit.
