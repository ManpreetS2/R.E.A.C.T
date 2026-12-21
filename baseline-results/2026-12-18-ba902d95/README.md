# M3 baseline results (2026-12-18, run `ba902d95`)

Published summaries, inventory and hashes for the one-time official 14-run non-AI scripted baselines. Raw run data (`runs/`) is **not** in
this repository; it stays in the owner's private evidence storage.

| File | What it is |
|---|---|
| `summaries/*.json` | one summary per run (7 `matched-1000`, 7 `diagnostic-20000`), **published copies** (see below) |
| `baseline-inventory-2026-12-18-ba902d95.json` | inventory of all 4,613 raw evidence files under `runs/` (path, bytes, SHA-256); unchanged original |
| `baseline_plan.json`, `baseline_run_log.json` | the plan and run log, byte-identical to the originals (they contain no local paths); their SHA-256 values are in the hashes file below |
| `baseline-hashes-2026-12-18-ba902d95.txt` | SHA-256 of the **original, unscrubbed** summaries as generated on Windows (CRLF line endings), plus the plan, run log and inventory |
| `published-summary-hashes-2026-12-18-ba902d95.txt` | SHA-256 of the **published copies** in `summaries/` exactly as stored in Git |

## Privacy cleanup (PR #45)

In every summary two fields held the owner's local clone path (`session_dir` and `referee.original`). Only that path prefix was changed:

    <the owner's local clone path with a trailing separator>   ->   <run-clone>
Nothing else in any summary changed except that Git stores the files with LF instead of CRLF. 28 replacements in 14 files; no raw evidence, plan, run log
or inventory was modified.

## How to verify the published copies from the originals

For each original summary: read the bytes, replace every CRLF with LF, replace the local clone path prefix (as written inside the JSON string) with
`<run-clone>` followed by the same separator, and compute SHA-256. The result equals the line for that file in
`published-summary-hashes-2026-12-18-ba902d95.txt`. The original (unscrubbed) file's own SHA-256 equals its line in `baseline-hashes-2026-12-18-ba902d95.txt`.
This was checked on 2026-12-18 against the private copy of the originals: 14 of 14 files reproduce exactly.
