# Changelog

## Unreleased

* Security: the CI job has read-only access; the replay page loads flight files only from its own server; the macOS player image is private to its user; `SECURITY.md` added.
* Removed unused imports. No change to the game, the referee, the records or any result.

## 1.0.0

The first version with a tag. Its date is on the [releases page](https://github.com/ManpreetS2/R.E.A.C.T/releases).

* Blind-play test bench: the authentic ApolloLander game in Chromium, a privileged referee, an isolated player runtime (Windows AppContainer, macOS Seatbelt), an offline model gateway with a spend ledger, and deterministic replay.
* 14 official scripted baselines (2026-12-18), published as summaries and hashes in `baseline-results/`.
* One pre-registered study, Claude Haiku 5.5, run once on 2026-12-30: no flight was completed. See `docs/V1_STUDY_RESULT.md`.
* Four exploratory Claude Opus 5.6 flights (3 different, not independent) that the referee scored as landings. Not part of the study, not comparable with it.
* Report, wording-check and film tools; fixes to the film tool (every frame of a flight that ends; a refused film no longer loses the report).
* Docs: README restructured for newcomers, `docs/RELEASE_NOTES_V1.0.0.md`, results and limitations, release integration plan with the approved disposition for every open pull request.
* Package version set to 1.0.0. Apart from the film and report fixes above, no code behaviour changed. `LIVE_CALLS_PERMITTED` stays `False`; Playwright stays pinned at 1.66.0.

Details and known issues: [docs/RELEASE_NOTES_V1.0.0.md](docs/RELEASE_NOTES_V1.0.0.md).
