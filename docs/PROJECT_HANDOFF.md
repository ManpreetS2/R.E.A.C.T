# R.E.A.C.T. project handoff (current state)

Last updated: 2026-12-30. `PROJECT.md` §0 is the canonical plan; `docs/HANDOFF.md` is an older, historical handoff.

Repository: `ManpreetS2/R.E.A.C.T`.

## Where things stand

* **Main goal (blind visual ApolloLander):** environment, isolated player runtime, offline model gateway and a closed, gated
  live transport are built. The 14 non-AI scripted baselines were recorded once (`baseline-results/`). **One AI technical test flight** (M1,
  2026-12-26): 30 calls, 1,165 frames, ended by the call limit, no landing and no crash. It is not a study result
  (`docs/M1_SMOKE_TEST_RESULT.md`). The study ran once on 2026-12-30. No flight was completed: flight 1 was
  cut short and flights 2 to 10 never started (`docs/V1_STUDY_RESULT.md`). It is used up. `LIVE_CALLS_PERMITTED` is `False`.
* **Milestones:** `docs/COMPLETION_MILESTONES.json`. The owner accepted the results and approved the release on 2026-12-30, with two
  documented exceptions (`PROJECT.md`, "v1.0.0: the owner's acceptance"). [v1.0.0](https://github.com/ManpreetS2/R.E.A.C.T/releases/tag/v1.0.0)
  is published and v1 is frozen. What may come next is only planned: `docs/ERP_ROADMAP.md`.
* **Controller-tuning track (historical):** two small pilots with `openai:gpt-5.4-mini`, total recorded spend **$0.106019**;
  neither found feedback-driven improvement (`docs/assets/study-v2-pilot/RESULTS.md`, `docs/assets/study-v3/PILOT_RESULTS.md`).
* **Track B (local model):** offline preparation only; parked by the owner.
* **Exploratory flights (not study data):** after the study, Claude Opus 5.6 flew 4 flights that landed (3 different flights and one deliberate repeat, not independent),
  with other settings and looser limits than the study, so they are not comparable with it (`docs/V1_STUDY_RESULT.md`).
* **Branches and PRs:** the research line is on `main`. PRs #3 to #11 stay open as an archive; do not merge them.
  To replay a recorded v1 session, check out the tag `v1.0.0`: it pins the browser the records were made with (Playwright 1.66.0, Chromium 160). `main` may use a newer one (#82). The study results now exist;
  the approved disposition of every open pull request is in `docs/V1_RELEASE_INTEGRATION_PLAN.md`.

## Checking the repository (free, offline)

Follow "Quick start" in `README.md`. No agent may run a live mode, authorize paid calls, use a reserved final seed, or merge
without the owner's explicit approval.

## Missions

| Mission | What | Status |
| --- | --- | --- |
| 001-005 | Offline v1, operator, replay viewer, study launch package | Done (PRs #12-#15) |
| 006 | First paid call (prompt v2). Model echoed the schema. | Done; failed as evidence. $0.00258375 |
| 006b | Spend ceiling + billing guide; Windows CI fix (unclosed SQLite handles in tests) | Done (PR #16) |
| 007 | Prompt v3: schema vs instance, example, error messages, prompt version in hash, live guard | Done, offline (PR #17); 399 tests passed at `82ae009` |
| 008 | Paid call with prompt v3: valid but copied the prompt's example; 8/8 timeouts. $0.00093225 | Done; failed as evidence |
| 009 | v2 protocol, prompt v4 (guidance-only, mechanics taught, no copyable controller), `autopilot`, scripted baselines, v2 configs | Done (PR #18, CI green on 3 OSes) |
| 010 | v2 pilot: 12 paid calls via `autopilot`, 3 arms x 4 revisions. 12/12 valid; no feedback-driven improvement. $0.039129 | Done (`docs/assets/study-v2-pilot/RESULTS.md`); study tier not run |
| 011 | v3 design: shared fixed failing starts, matched random-search references, edit alignment, `--require-whole-run-fit` | Done, offline (PR #21, CI green on 3 OSes) |
| 012 | PR #20 merged into the v3 branch; v3 pilot: 18 paid calls, 2 blocks x 3 arms x 3 revisions, 17/18 valid. G1 pass, G2 fail: no evidence of feedback use. $0.063374 | Done (`docs/assets/study-v3/PILOT_RESULTS.md`); study tier not run |

Missions 013 onward are the blind-visual track; see `PROJECT.md` §0.

## Controller-tuning track: known limits and caveats

* **Exploratory, post-hoc:** v2 was designed after two failures. Missions 006/008 are excluded from analysis.
* **Ceiling effect (largest risk):** scripted guidance at bound midpoints scores +25.90, and one fact (`descent_low`)
  takes it to +81.43 versus the hand-tuned +82.96. If the model saturates at revision 0 there is nothing to
  improve and the study tier must not run (the pilot go/no-go headroom rule: revision-0 mean below +70).
* v2 measures in-context tuning of a hand-designed control law, not controller design.
* `reward_only` can partly decode outcomes from reward size. One model, one task, no temperature control.
* The aggregate spend ledger is a software estimate. OpenAI prepaid credit and project limits are not instant
  cutoffs. The cross-process lock only covers live runs started through `rewardbench.operate`/`autopilot`.
* Cost reservations are byte-based and over-reserve several-fold; a matched v4 round reserves about $0.0311.
* Prompt-version guard only applies to configs that record `metadata.prompt_template` (the study configs do).
* `docs/assets/first-llm-study-rehearsal/` prompt samples still show old wording.

## Experiment evidence (see `docs/assets/research-results/`)

`RESULTS.md` (summary, backup options) and `MANIFEST.json` (experiment ids, costs, outcomes, per-file SHA-256).
Raw artifacts live only under gitignored `runs/` on the owner's Windows PC: `runs/first-llm-study/pilot/` (Mission 006) and
`runs/first-llm-study/pilot-p3/` (Mission 008, includes 8 flight recordings) and `runs/first-llm-study/pilot-p4/`
(Mission 010, 3 databases, 96 flight recordings). **They are not backed up online.**
Never modify, delete or resume them.
