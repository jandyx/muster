# Spec: stats ledger

Status: approved for implementation · 2026-11-30

## Problem

`muster.py stats` (and `stats --json`, which `/muster-stats` draws) rebuilds every record from task folders under
`runsDir` on each call (`stats_records` in `skills/muster/muster.py`). Nothing else keeps them. When the user deletes
runs, for example by the `rm -rf` lines that `muster.py clean` prints, that history leaves every statistic: the
heatmap, first-pass rates, costs, tokens.

The data stats needs is small (about 13 MB of `meta`, `status`, `usage` and `review.md` on a machine with 5 GB of
runs). The bulk is worker logs and build output.

## Goal

Settled pieces of work stay in the statistics after their run folders are deleted. Nothing the user sees changes
while the folders exist.

## Non-goals

- No change to how a record is computed, to the pane, or to `stats_view.py`.
- No sync to a server, no export.
- `clean` still deletes nothing.
- No recompute of deleted runs: a ledger row keeps the numbers as they were when last written (prices, rules).

## Design

### Storage

One SQLite file opened with the standard library `sqlite3` module (the runner stays dependency-free).

- Path: config key `ledger` (a path string, `~` expanded), default `~/.muster/ledger.db`. It must not sit inside
  `runsDir`; if it does, `doctor` reports a problem.
- Create the parent directory and the table on first use. Journal mode WAL, busy timeout 5 s.
- One table:

```sql
CREATE TABLE IF NOT EXISTS pieces (
  key     TEXT PRIMARY KEY,  -- the piece's work key from stats_records: "<run>/<base task id>"
  run     TEXT NOT NULL,     -- the run folder name, for --days
  started TEXT,              -- first attempt's start, "%Y-%m-%d %H:%M:%S", for --since/--until
  schema  INTEGER NOT NULL,  -- LEDGER_SCHEMA when written
  data    TEXT NOT NULL,     -- the record as JSON (see below)
  updated TEXT NOT NULL      -- when this row was last written, local time
)
```

- `LEDGER_SCHEMA = 1`. Bump it when a record field is added, removed or changes meaning.

### What a row holds

`data` is exactly the dict `stats_records` appends to `records` for that piece, JSON-encoded, with `started` as the
string above (or null). Legacy pieces (the ones `stats_records` counts in `legacy` and skips) are stored too, as
`{"legacy": true}`, so the legacy count survives deletion.

Only settled pieces and legacy pieces are written. Open pieces are never written: they are still changing and live
in their folders.

### Writing

`stats_records` writes after it has built the records, only when it was called with `resolve_repos=True` (a call
without repo resolution has `repo` unset and must not overwrite a stored repo).

- Upsert every settled or legacy piece it computed: `INSERT … ON CONFLICT(key) DO UPDATE`. A later review that
  changes a verdict, or a new price, updates the row next time stats runs.
- Write in one transaction.
- The write covers what this call scanned. Filters (`days`, `since`, `until`) only narrow what is written; they never
  delete rows.
- Nothing ever deletes a row.

`clean` calls `stats_records(cfg)` (no filters) before it lists anything, so every run it offers to delete is in the
ledger first. If that write fails, `clean` says so on its first output line and still lists.

A ledger that cannot be opened or written (read-only disk, corrupt file, locked past the timeout) never fails
`stats` or `stats --json`: print one line to stderr, `muster: ledger <path>: <error>`, and return the live records.

### Reading

`stats_records` merges after scanning:

1. Live pieces (from folders) always win. A key present in the scan is never read from the ledger.
2. For every ledger row whose key was not seen live (no attempt of that piece found in `runsDir`, filters aside),
   apply the same filters the live scan applies: `days` against the date in `run` (same `YYYYMMDD` prefix rule as run
   folders), `since`/`until` against `started`. Rows that pass are added: a legacy row adds 1 to `legacy`, any other
   row is decoded into a record (`started` back to `datetime`).
3. Rows with `schema` other than `LEDGER_SCHEMA`: decode, then fill any field the current record shape has and the
   row lacks with its zero value (`0`, `False`, `None`, `[]` as the field's type implies), and drop unknown fields.

"Seen live" must use the unfiltered key set: a piece whose folder exists but falls outside `--days` must not be
pulled back in from the ledger. Collect every work key in `runsDir` cheaply (run and task folder names, plus the
`-rN` / `retry_of` joining already in `stats_records`) before applying filters, or apply the filters after joining.
Pick whichever keeps the code smallest; say which in the commit message.

The returned `(records, legacy)` keeps its shape, so `stats`, `stats_view.view` and the pane need no change.

### Docs

- README: `stats` no longer "reads only". Say it keeps settled work in the ledger at `~/.muster/ledger.db` (config
  `ledger`) so stats outlive deleted runs, that `clean` writes the ledger before listing, and that deleting the
  ledger file forgets runs already deleted. Update the usage text at the top of `muster.py` the same way.
- README Safety section: state the new file the runner writes.
- AGENTS.md: add the ledger to the list of what the runner writes (it is not part of the runner↔pane file contract).
- `muster-setup` / config docs: document the `ledger` key if config keys are listed there.

## Tests (`tests/test_muster.py`)

Tests must never touch the real `~/.muster`: give every test config a `ledger` path in a temp dir, or set `HOME` to a
temp dir for the whole test class. Add a guard so a test that forgets fails instead of writing to the real home.

1. A settled piece survives deleting its run folder: same row in `stats` text, same record in `stats_view.view`.
2. An open piece is not written; deleting its folder removes it from stats.
3. A legacy piece still counts in the legacy note after its folder is deleted.
4. Live wins: change a piece's `review.md` verdict after a first `stats` call; the next call shows the new verdict
   and updates the row.
5. Filters: a ledger-only row is included or excluded by `--days`, `--since`, `--until` exactly as its folder would
   have been; a live piece outside `--days` is not pulled back from the ledger.
6. `resolve_repos=False` does not overwrite a stored `repo`.
7. An unwritable or corrupt ledger: `stats` still exits 0 with live records and prints the stderr line.
8. A row with an older `schema` and a missing field decodes with the zero value.
9. `clean` writes the ledger before listing (a run listed by `clean`, then deleted, still shows in `stats`).
10. `doctor` reports a `ledger` path inside `runsDir`, and a non-string `ledger`.

## Checks

The three in AGENTS.md: `python3 -W error::ResourceWarning -m unittest discover -s tests`, `claude plugin test .`,
`claude plugin validate .`. Close every sqlite3 connection (the ResourceWarning flag turns a leak into a failure).
