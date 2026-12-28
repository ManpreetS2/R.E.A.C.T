# R.E.A.C.T. results and limitations (DRAFT)

> **DRAFT, PENDING THE FORMAL STUDY. This is not the final M7 document.**
> An AI has made one technical test flight in the blind-visual game (30 calls, 1,165 frames, no landing and no crash). It is not a study result, so **no AI study result exists** and this file makes no claim about AI performance or learning. It only collects what the repository already proves, so the owner can review it early. Milestone M7 (`docs/COMPLETION_MILESTONES.json`) stays open and unscored; research acceptance is the owner's. Nothing here changes any milestone points or status.

Every number below names the file it comes from. Nothing is estimated. If a number is not in a cited file, it is not in this document. Paths starting `baseline-results/` mean `baseline-results/2026-12-18-ba902d95/`.

## 1. What was measured

The project's main goal (`PROJECT.md` section 0.1) is to test whether an AI told only "Land the rocket" can learn to play the original ApolloLander game from screenshots and bounded keyboard actions, with no hidden game variables and no hand-written flight controller.

The only blind-visual comparison data that exists so far is the set of **14 official non-AI scripted baselines**, recorded once on 2026-12-18 on the owner's Windows PC (`PROJECT.md`, section "2026-12-18 baseline result"; `baseline-results/README.md`):

- Run commit `ba902d95041d4b6fc0021fda12da030b14977e80`; accepted protocol commit `c6506406d5686d1cabf090d4f353a038eb19d504`; plan hash `bb527a18a5ad88e82769ee800d97b2bfe8c9de73d856be688024e0286d6922dd` (`PROJECT.md`, same section). The summary headers match: `keyset.v2`, game seed 0, 10 planned episodes per run (`baseline-results/summaries/*.json`, field `header` and `completeness.planned_episodes`).
- Three scripted players that look at no screenshot (protocol P1 v1, `docs/BLIND_PLAY_PROTOCOL_V1_CANDIDATE.md` section 9): `idle` (presses nothing), `key-sweep` (each allowed key in turn, then a pause), `seeded-random` (random keys, script seeds 0 to 4). That is 7 runs per condition.
- Two conditions of 7 runs each: `matched-1000` (request limit 1,000, the budget-matched control) and `diagnostic-20000` (limit 20,000, an extended diagnostic that is **not** budget-matched) (protocol section 9; summary field `header.condition_role`).
- The game outcome is decided by the referee, not by the player. Cost: no model gateway, 0 model calls, `charged_usd` "0" in all 14 summaries (field `cost`).

Earlier work on a different, historical track (hand-designed 18-parameter guidance controller tuned by a language model, 12 and 18 paid calls) is summarised in section 6. It is not a blind-gameplay result.

## 2. What the non-AI baselines scored

Source for every row: `baseline-results/summaries/<condition>_<run>.json`, fields `outcome_counts`, `episodes[].frames`, `completeness.censoring.requests_used`, `integrity`. Per run, never pooled across runs or episodes, as the protocol requires (protocol section 13).

| Run name (same for both conditions) | Landings / finished episodes | Outcomes | Requests used | Frames at end of episode (min to max) | Distinct frame counts in 10 episodes |
|---|---|---|---|---|---|
| `01_idle` | 0 / 10 | crashed 10 | 112 | 1,293 to 1,293 | 1 |
| `02_key-sweep` | 0 / 10 | crashed 10 | 859 | 1,645 to 1,762 | 9 |
| `03_seeded-random_seed0` | 0 / 10 | crashed 10 | 242 | 1,283 to 1,742 | 10 |
| `04_seeded-random_seed1` | 0 / 10 | crashed 10 | 240 | 1,300 to 1,465 | 9 |
| `05_seeded-random_seed2` | 0 / 10 | crashed 10 | 227 | 1,303 to 1,691 | 10 |
| `06_seeded-random_seed3` | 0 / 10 | crashed 10 | 232 | 1,290 to 1,665 | 10 |
| `07_seeded-random_seed4` | 0 / 10 | crashed 10 | 260 | 1,322 to 1,968 | 10 |

Facts that hold for all 14 summaries (checked by reading each file):

- Every one of the 140 recorded episodes ended `crashed`. No landing, no timeout (`timed_out` false everywhere), `native_score` 0 everywhere. This is a per-run tally of 0 landings in each of 14 runs, not a pooled sample size.
- Every run is `complete` and `not_censored`: 10 of 10 planned episodes finished, 0 requests rejected over the limit (`completeness`). Even the largest run (`key-sweep`, 859 requests) stayed under the 1,000-request limit, so the request limit never cut a run short. `PROJECT.md` ("Censored by request limit: none") says the same.
- Integrity checks all passed in every summary: `integrity.ok` true and `integrity.replay_receipt.reproduced` true (screenshots and responses identical on replay).
- The `matched-1000` and `diagnostic-20000` summaries of each script have identical episode records (frames, outcome, score, message, terminal fuel and altitude; only timestamps differ, compared by reading both files). The two conditions are therefore the same play, not two independent samples. The protocol predicted this (section 9: a `matched-1000` run is a deterministic prefix of its `diagnostic-20000` run).
- The `idle` run is the same crash ten times: frames 1,293, terminal fuel 674, terminal altitude -0.679..., message "LUNAR MODULE DESTROYED" in every episode (`matched-1000_01_idle.json`, `episodes`).
- The crash messages differ between episodes of the other runs ("LUNAR MODULE DESTROYED", "LOSS OF SIGNAL", "CRAFT LOSS DUE TO HUMAN ERROR"). The cited files give no further meaning for them, so none is claimed here. The terminal fuel and a "FUEL PENALTY" figure also vary: in `seeded-random_seed0`, terminal fuel from 504.2 to 741.8 and penalty from -201 to -392 (`matched-1000_03_seeded-random_seed0.json`). Read these as record fields, not as a quality score.

Identity and tamper checks: the 14 published summary hashes are in `baseline-results/published-summary-hashes-2026-12-18-ba902d95.txt`, the originals' hashes in `baseline-results/baseline-hashes-2026-12-18-ba902d95.txt`, and the inventory of 4,613 raw evidence files in `baseline-results/baseline-inventory-2026-12-18-ba902d95.json` (count from `baseline-results/README.md`). Raw run data is not in the repository (`baseline-results/README.md`). The published summaries differ from the originals only by the removal of the owner's local folder path and LF line endings (same README, "Privacy cleanup").

## 3. What the study can and cannot claim

What the baselines support, and only this: scripted input that ignores the screen, in these three styles, did not land the rocket in any of the recorded episodes under `keyset.v2`, game seed 0. They are the reference against which any later AI landing count has to be shown (protocol section 2, rule 4: "Every landing count is reported next to the scripted baselines").

What the planned study (P1 v1) can claim once it is run (protocol section 2 and section 13):

- It is a "feasibility case study of one configuration on one fixed start": one session, 10 episodes, at most 150 model calls, 8,000 frames per episode (protocol section 2 rule 1; owner decision D9 in `PROJECT.md` section 0.3).
- Primary outcomes are descriptive: whether any landing occurs, episodes to first landing, landings per episode, shown beside the per-run baselines. No inferential statistics and no causal wording.
- Failures are reported as results (protocol section 2, rule 5).

What it cannot claim, by the protocol's own rules (protocol section 2):

- Not that the model "learns", "improves because of" anything, "can play", or is better than another model.
- Nothing about model families, generalisation or feedback effects (n = 1 session).
- Nothing about the model's full capability: results describe one model with thinking disabled, under this harness.
- Nothing from the smoke test, which is excluded from study analyses (protocol section 2, rule 7).
- No claim that the model reads the game screen unless its own visible text shows it (protocol section 2, rule 4).

The only AI session so far is the excluded smoke test, so this section describes limits on a future claim. It does not report one.

## 4. Threats to validity

From the documents, not new analysis.

1. **No AI study data.** The one technical test flight is excluded from the study by the protocol. The comparison the project exists for has one side missing (section 5).
2. **Weak control.** The baselines do not look at the screen and tune nothing; they show "what blind input produces" and "are not controllers" (protocol section 9). That all of them crash shows only that blind input is not enough. It does not show how hard the task is for an AI.
3. **Baselines are not independent samples.** Script state carries across episodes within a run, `idle` is one identical episode repeated, and the two conditions share the same play (protocol section 9; section 2 above). No run or episode count may be treated as n = 70 or n = 140.
4. **One fixed start.** Game seed 0 and a fixed start in every episode (protocol section 9). Nothing here generalises to other starts.
5. **One platform.** Screenshot bytes differ between operating systems (`PROJECT.md` section 0.3, "Mission 014 macOS status"), so the platform is fixed to the verified Windows PC (decision D6). Cross-platform claims may cite only the committed summaries (`docs/V1_RELEASE_INTEGRATION_PLAN.md` section 7, item 3).
6. **Request limit and censoring.** The 1,000-request control was not binding in the recorded runs (section 2). An AI session is ended by the gateway at the same limit with stop reason `game_request_limit` (protocol section 9), so an AI run could be censored where these were not. Any such result must be shown with planned versus finished episodes, never extrapolated (protocol section 9).
7. **Timing measurement seen before authorisation.** One disposable key-sweep episode was run before the baselines and shown in the protocol; the frozen plan hash predates it and no setting changed (protocol section 9, "Timing measurement disclosure"). The scratch data was not kept.
8. **Evidence storage.** Raw runs are private; the repository holds summaries and hashes only (`baseline-results/README.md`). An independent reader cannot re-verify the raw files without the owner's copy. `docs/V1_RELEASE_INTEGRATION_PLAN.md` section 7, item 4 recorded that no off-machine backup existed at the time of writing; `PROJECT.md` ("2026-12-18 baseline result") records a verified private backup copy since.
9. **Cost figures are estimates** until reconciled with the provider console (protocol section 2, rule 6).
10. **Lessons from the older track** (section 6): small samples, very different starting points between arms, and tasks the model solves with a default edit.
11. **General limits of the analysis tooling** are in `docs/LIMITATIONS.md` (for example: no result is a default, and a higher curve is not a fair comparison unless the task was identical). That page was written for the LunarLander controller-tuning track and is cited here only as general background.

## 5. What is NOT yet done

- **M3 baselines: done.** The owner marked M3 as earned on 2026-12-21 (issue #65); see `docs/COMPLETION_MILESTONES.json`. The raw run files stay private and were not re-hashed for that decision.
- **M1, real-provider smoke test: done** on 2026-12-26 and marked by the owner on 2026-12-27. One AI flight, 30 calls, 1,165 frames, ended by the call limit with no landing and no crash. It shows that the connection works and nothing about how well an AI plays (`docs/M1_SMOKE_TEST_RESULT.md`). `LIVE_CALLS_PERMITTED` is False.
- **M4, pre-registration: not done** (`docs/COMPLETION_MILESTONES.json`, M4 "Not started"; protocol section 14, "Not done, and not authorized by anything so far").
- **M5, the formal 10-episode blind study: not run** and not authorised; cumulative cap $1.00, of which the ledger counts $0.1424772 (`docs/COMPLETION_MILESTONES.json`, M5).
- **M6, replay verification of study episodes, and M8, footage from the study: blocked by M5** (same file).
- **No AI study result exists.** Only the M1 technical test flight has run, and it is not a study result (`PROJECT.md` section 0.2, "Blind screenshot-and-keyboard original-game player").
- **Final M7 text:** chronological study results with hashes and the final limitations section can only be written after M5 and M6 (`docs/COMPLETION_MILESTONES.json`, M7 criterion), and needs owner review.
- **No release.** No v1 tag or release until study results exist (owner, issue #65, 2026-12-21).

## 6. Documented negative and null results from the earlier experiment PRs

These concern the separate historical track: a language model editing the parameters of a hand-designed guidance controller, scored on simulated landings. `PROJECT.md` section 0 and `AGENTS.md` say not to treat them as evidence of blind gameplay or reward-driven learning. They are listed because they are why the blind-visual study uses cautious wording. All figures are from `PROJECT.md` section 0.2 and 0.3 unless another file is named, and are estimates from local ledgers, not provider invoices.

- **Mission 010 pilot** (3 arms, 4 revisions, 12 paid calls, PR #19; `docs/assets/study-v2-pilot/RESULTS.md`): "no demonstrated improvement caused by reward feedback". The no-feedback arm moved from -39.47 to +79.39; reward-only stayed near -51 with 8/8 timeouts; detailed numerical feedback went from +80.72 to +76.16. One session per arm with very different starting controllers, so no cause or ranking can be inferred.
- **Mission 012 pilot** (18 paid calls, 17 of 18 valid, $0.063374; `docs/assets/study-v3/PILOT_RESULTS.md`): the predeclared check G1 passed and G2 failed, giving "no evidence of feedback use; study tier not run". On the crash start every arm, including no feedback, went from 8/8 crashes to 8/8 gentle landings in one edit. On the timeout start the feedback arms gained +12.6 to +13.2 against +1.7 for no feedback, with no landings, and about the same as blind random search (+10.4). One block per start type supports no causal claim.
- **Spending recorded**: Mission 010 $0.039129, Mission 012 $0.063374, cumulative $0.106019 across Missions 006, 008, 010 and 012 (`PROJECT.md` section 0.2; `docs/assets/research-results/RESULTS.md`).
- **Side branches #3 to #11** (RL pilot and curricula): their "documented outcomes are mostly negative or retracted claims" (`docs/V1_RELEASE_INTEGRATION_PLAN.md` section 1). This draft did not open those branches and quotes nothing from them.

## 7. Before this draft can become the M7 document

1. Done 2026-12-21: the owner marked M3 as earned in `docs/COMPLETION_MILESTONES.json`.
2. M1 is done. The pre-registration and the formal study (M4, M5) are authorised and run by the owner, then replay-verified (M6).
3. Add a chronological results section with file hashes, a table of AI landings beside the per-run baselines in section 2, and the final limitations; remove the DRAFT banner only on the owner's review.
