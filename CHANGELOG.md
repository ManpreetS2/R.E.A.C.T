# Changelog

## 1.0.0 (unreleased)

Date: unreleased. No tag or release exists yet; both are the owner's decision (milestones M9 and M10).

* Blind-play test bench: the authentic ApolloLander game in Chromium, a privileged referee, an isolated player runtime (Windows AppContainer, macOS Seatbelt), an offline model gateway with a spend ledger, and deterministic replay.
* 14 official scripted baselines (2026-12-18), published as summaries and hashes in `baseline-results/`.
* One pre-registered study, Claude Haiku 5.5, run once on 2026-12-30: no flight was completed. See `docs/V1_STUDY_RESULT.md`.
* Four exploratory Claude Opus 5.6 flights (3 different, not independent) that the referee scored as landings. Not part of the study, not comparable with it.
* Report, wording-check and film tools; fixes to the film tool (every frame of a flight that ends; a refused film no longer loses the report).
* Docs: README restructured for newcomers, `docs/RELEASE_NOTES_V1.0.0.md`, results and limitations, release integration plan with a proposed (not decided) disposition of the open pull requests.
* Package version set to 1.0.0. No code behaviour changed. `LIVE_CALLS_PERMITTED` stays `False`; Playwright stays pinned at 1.66.0.

Details and known issues: [docs/RELEASE_NOTES_V1.0.0.md](docs/RELEASE_NOTES_V1.0.0.md).
