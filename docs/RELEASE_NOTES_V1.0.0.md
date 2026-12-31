# R.E.A.C.T. v1.0.0: release notes

A short list of changes is in [CHANGELOG.md](../CHANGELOG.md).

## What is in it

* The blind-play test bench: real ApolloLander in Chromium, a referee that decides outcomes outside the player's boundary, an OS-isolated player (Windows AppContainer, macOS Seatbelt; not Linux), an offline gateway with limits and a ledger, replay, report and film tools. [Overview](../README.md).
* 14 scripted baselines that never look at the screen, recorded 2026-12-18 ([summaries and hashes](../baseline-results/2026-12-18-ba902d95/README.md)).
* The one pre-registered study, and separate exploratory flights.
* The earlier controller-tuning track and its offline tools (a different question; not blind gameplay).

## Results

* **Study (Claude Haiku 5.5, pre-registered, 2026-12-30):** no flight was completed. Flight 1 stopped at 1,755 of 8,000 frames by a rule fixed beforehand, after 10 replies in a row without a tool call; flights 2 to 10 never started. Replay reproduced 103 of 103 screenshots. [Result](V1_STUDY_RESULT.md).
* **Exploratory (Claude Opus 5.6, not pre-registered):** 4 flights, all scored as landings by the referee: 3 different flights and one deliberate repeat, not independent. Looser limits and other settings than the study, so not comparable with it. [Details](V1_STUDY_RESULT.md#separate-from-the-study-exploratory-flights).
* No claim of learning, superiority, generalisation or a success rate.

## Limitations and known issues

* **Two milestone exceptions, accepted by the owner:** no study flight finished, so the check of outcomes against the screen could not be exercised (M6); and the clean install was tested in a new clone on an existing PC, not on another computer (M10). Details: [PROJECT.md](../PROJECT.md).
* The study's raw records had no off-machine copy on 2026-12-30.
* One model per result, one fixed start, one platform (the study ran on the owner's Windows PC); several settings differ between the study and the exploratory flights. All limitations: [RESULTS_AND_LIMITATIONS.md](RESULTS_AND_LIMITATIONS.md).
* The study's cost, $0.1885439 by the ledger, had not been compared with the provider Console on 2026-12-30. Exploratory costs are calculated from reported token counts, outside the study's ledger.
* The study's browser (Chromium 160.0.8195.19) differs from the baselines' (156.0.8078.4).
* Scripts that check a recorded session against the screen (`scripts/check_hud_agreement.py`) report NOT OK for the study, because no flight finished.
* `notebooks/run_m4_mock_benchmark.py` does not run on Windows, because it needs a Python module that exists only on macOS and Linux. Its 15 tests are skipped there.
* Playwright 1.66.1 (PR #82) is not included: it would change the recorded browser environment.
* There is no project-wide license; ApolloLander keeps its MIT license. This is an owner decision.

## Reproduce

Install, test and offline reproduction commands are in the [README](../README.md#install-test-and-reproduce-offline). The install and test counts of a clean clone are recorded in [INSTALL_VERIFICATION.md](INSTALL_VERIFICATION.md). No API key is needed; `LIVE_CALLS_PERMITTED` is `False`.

## Published and private data

* **Published:** baseline summaries, plan, run log and hashes (`baseline-results/`); the study's report with the sha256 of its session files ([REPORT.md](assets/v1-study/REPORT.md)); the exploratory landing image; the referee-record hashes of the two exploratory sessions.
* **Private (the owner keeps them):** raw session records and screenshots, the raw baseline runs, the study film. Hashes of these are published so a copy can be checked.

## Attribution

ApolloLander was created by Seb Lee-Delisle and is published under the MIT License. Upstream snapshot `0da09dccbadf0d6ee6efcce1f72e9ae206d341d2`; see `frontend/apollolander/upstream/LICENSE` and `frontend/apollolander/THIRD_PARTY.md`.
