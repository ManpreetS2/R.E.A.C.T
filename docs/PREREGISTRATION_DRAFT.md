> **Status note, 2026-12-30:** historical draft. The real pre-registration was recorded in `PROJECT.md` on 2026-12-28 (#99), and the study ran once on 2026-12-30 (`docs/V1_STUDY_RESULT.md`). The text below is not updated.

# Pre-registration record for blind-play protocol P1 v1 (DRAFT)

> **DRAFT. THIS AUTHORIZES NOTHING AND PRE-REGISTERS NOTHING.** It approves no smoke test, study, spending, credential,
> live flag or merge. `LIVE_CALLS_PERMITTED` stays `False`. Milestone M4 stays open and unscored.
> The real record is written by the owner in `PROJECT.md`, after the smoke test (protocol §14 and §15).

Prepared 2026-12-22 from `main` at `36bcb1b`, so that the fields already known are filled in before M1. The list of fields is
the one in `docs/BLIND_PLAY_PROTOCOL_V1_CANDIDATE.md` §14. That file is the accepted text
(`PROJECT.md` §0.3, commit `c6506406d5686d1cabf090d4f353a038eb19d504`). Its header still says acceptance is outstanding because
it was not edited after the acceptance.

## 1. Fields already fixed by recorded evidence or owner settings

| Field | Value | Source |
| --- | --- | --- |
| Protocol text | `c6506406d5686d1cabf090d4f353a038eb19d504`; rule 18, accepted 2026-12-25, at `996ac672aa0b329230f98a8eeb0725e7251261e0` | `PROJECT.md` §0.3 |
| Baseline `plan_sha256` | `bb527a18a5ad88e82769ee800d97b2bfe8c9de73d856be688024e0286d6922dd` | `baseline-results/2026-12-18-ba902d95/baseline_plan.json` |
| Baseline run commit | `ba902d95041d4b6fc0021fda12da030b14977e80` | `PROJECT.md`, "2026-12-18 baseline result" |
| Run locations | published: `baseline-results/2026-12-18-ba902d95/`; raw runs: the owner's private storage | that folder's `README.md` |
| Baseline summary hashes | the 14 lines of `published-summary-hashes-2026-12-18-ba902d95.txt` (published copies). The originals are in `baseline-hashes-2026-12-18-ba902d95.txt` | same folder |
| `baseline_plan.json`, `baseline_run_log.json` hashes | their lines in `baseline-hashes-2026-12-18-ba902d95.txt` | same folder |
| Model ID | `claude-haiku-5-5` (D5) | `PROJECT.md` §0.3 |
| Effort, thinking | `low`, `disabled` (D3, D4) | same |
| Keyset | `keyset.v2` (D2) | same |
| `tools_sha256` (at `36bcb1b`) | `5b8cc302404ebc02a11ea01c80aa64ad774f503911c4e08c256223dcafe8c960` | computed offline, see §4 |
| Transport | Python standard library `http.client` (D14). Python version: blank below | protocol §5 |
| Session count | 1 study session, 10 episodes, at most 150 model calls, 8,000 frames per episode (D9) | `PROJECT.md` §0.3 |
| Caps | smoke test $0.50; cumulative $1.00 including $0.106019 already spent; study session cap = remaining reconciled balance at launch (D10) | same |
| Platform | Windows, the verified PC (D6) | same |

## 2. Blank until recorded at pre-registration

| Field | Value | Where it comes from |
| --- | --- | --- |
| Pre-registration commit | | the commit that adds the record |
| `config_sha256` (study) | | `GatewayConfig.sha256()` of the study configuration. It includes the session cap, which is only known after the smoke test is reconciled |
| Runtime-image digest | | the Windows PC |
| OS build | | the Windows PC |
| Chromium build | | the Windows PC (the baselines used `156.0.8078.4`; see choice 1) |
| Container SID; Python, Playwright, browser versions | | the Windows PC (protocol §3) |
| Price-check date | | the provider pricing page. The 2026-11-05 check has expired (§11 requires one within 7 days) |
| Smoke-test `config_sha256` and commit | | M1 |
| Diff from the smoke-test commit, one reason per change | | protocol §8 |

## 3. Choices only the owner can make

None is chosen here.

1. **Browser version.** The baselines ran with Playwright 1.64.1 (`ba902d95`). `main` now pins 1.66.0, which ships a
   different Chromium. The protocol names keyset, platform and frame limits as reasons to record the baselines again (§8),
   and does not say whether a browser change is one. Options: (a) run the smoke test and study with 1.64.1, matching the
   baselines; (b) keep 1.66.0 and authorize recording the baselines again (the earlier authorization allowed one recording);
   (c) keep 1.66.0 with the existing baselines and disclose the difference.
2. **Code added since the baselines.** `src/rewardbench/blindplay/` and `pyproject.toml` changed after `ba902d95` (mostly the
   parked Track B work, plus changes to `model_gateway.py` and `spend_ledger.py`). Whether the study runs on current `main`
   or on an earlier commit. `git diff ba902d95 <commit> -- src/rewardbench/blindplay pyproject.toml` shows the changes.
3. **Money and credentials** (needed for M1 before M4 is possible): whether and when to buy credit, set Console limits, create
   the key, make the reviewed live-flag commit and confirm at the terminal.
4. **After the smoke test:** whether it passed, whether a second attempt is allowed (at most two, each approved), and the
   study session cap figure.
5. **Signing:** the dated `PROJECT.md` entry that makes this the record. After that, no edits.

## 4. Re-checking the computed values (free, offline)

```bash
python -c "import hashlib,json; from rewardbench.blindplay import contract; \
print(hashlib.sha256(json.dumps([dict(t) for t in contract.V2.tools], sort_keys=True).encode()).hexdigest())"
python scripts/verify_baseline_results.py baseline-results/2026-12-18-ba902d95
```
