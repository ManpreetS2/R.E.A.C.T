# Study results, blind-play protocol P1 v1

**Feasibility case study of one configuration on one fixed start.**

## Every flight, in order

| Episode | Result | Frames |
| --- | --- | --- |
| 1 | MISSING: cut short after 1755 frames | – |
| 2 | MISSING: not started | – |
| 3 | MISSING: not started | – |
| 4 | MISSING: not started | – |
| 5 | MISSING: not started | – |
| 6 | MISSING: not started | – |
| 7 | MISSING: not started | – |
| 8 | MISSING: not started | – |
| 9 | MISSING: not started | – |
| 10 | MISSING: not started | – |

* Landings / finished flights: **0 / 0**, of 10 planned.
* First landing: none among the finished flights (missing, so not known: 1, 2, 3, 4, 5, 6, 7, 8, 9, 10).
* Why the session ended: `consecutive_invalid_replies`.
* Not complete: only 0 of 10 planned episodes recorded
* Not complete: gateway stop reason: consecutive_invalid_replies
* Not complete: episode 1 was started but not finished: 1755 frames played, no outcome

## Beside the scripted baselines

Each run stands alone. Runs and flights are not added up: they are not independent samples, and a missing flight counts as neither a landing nor a failure.

Same limit of 1,000 game requests (`matched-1000`):

| Run | Landings / finished | Planned | Missing flights | Game requests used | Request limit |
| --- | --- | --- | --- | --- | --- |
| **the AI session** | 0 / 0 | 10 | 1, 2, 3, 4, 5, 6, 7, 8, 9, 10 | 104 | not_censored |
| matched-1000_01_idle | 0 / 10 | 10 | none | 112 | not_censored |
| matched-1000_02_key-sweep | 0 / 10 | 10 | none | 859 | not_censored |
| matched-1000_03_seeded-random_seed0 | 0 / 10 | 10 | none | 242 | not_censored |
| matched-1000_04_seeded-random_seed1 | 0 / 10 | 10 | none | 240 | not_censored |
| matched-1000_05_seeded-random_seed2 | 0 / 10 | 10 | none | 227 | not_censored |
| matched-1000_06_seeded-random_seed3 | 0 / 10 | 10 | none | 232 | not_censored |
| matched-1000_07_seeded-random_seed4 | 0 / 10 | 10 | none | 260 | not_censored |

For information only (`diagnostic-20000`: 20,000 requests, not a fair comparison, and the same play as above, not new samples):

| Run | Landings / finished | Planned | Missing flights | Game requests used | Request limit |
| --- | --- | --- | --- | --- | --- |
| diagnostic-20000_01_idle | 0 / 10 | 10 | none | 112 | not_censored |
| diagnostic-20000_02_key-sweep | 0 / 10 | 10 | none | 859 | not_censored |
| diagnostic-20000_03_seeded-random_seed0 | 0 / 10 | 10 | none | 242 | not_censored |
| diagnostic-20000_04_seeded-random_seed1 | 0 / 10 | 10 | none | 240 | not_censored |
| diagnostic-20000_05_seeded-random_seed2 | 0 / 10 | 10 | none | 227 | not_censored |
| diagnostic-20000_06_seeded-random_seed3 | 0 / 10 | 10 | none | 232 | not_censored |
| diagnostic-20000_07_seeded-random_seed4 | 0 / 10 | 10 | none | 260 | not_censored |

## Cost and activity

* Cost: $0.188543900 by the session's own records. An estimate until it is reconciled with the provider Console.
* Model calls: 84; input tokens 1799724, output tokens 17143.
* Observe requests: 53
* Act requests: 50
* Acts per key: {"(no key)": 8, "ArrowLeft": 10, "ArrowRight": 9, "ArrowUp": 28}
* Thinking tokens: 0
* Model replies: 84
* Refusals: 0
* Failed calls: {}
* Gateway counts: {"budget_refusals": 0, "game_requests_refused": 0, "invalid_replies": 32, "model_calls": 84, "provider_errors": 0, "screenshots_received": 103, "tool_calls_executed": 102, "tool_calls_rejected": 0, "tool_calls_requested": 102}
* Wall time in seconds: 201

## Verification

* All checks: passed.
* Played again in a fresh browser: reproduced = True, screenshots identical 103 of 103.
* sha256 of `host_session.json`: `5e89aee961d2f3ea9bf2d5edb39ad54928846b946a95cc1e6864a14cd4a41dc4`
* sha256 of `gateway_transcript.jsonl`: `f7f9cf1b559938ced8fd1ad7e1db0ed20e79bc79ddeeb64317a544b2f6e181d7`
* sha256 of `referee/session.json`: `de9401563205e9f7c5c3e98cabb7464b7a1ffe41ea529338cbe6aa3710eaacab`
* sha256 of `referee/episodes.jsonl`: `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`
* sha256 of `referee/referee.jsonl`: `6126ed3c00241e70e4d1df376b3e8a28ba5aac290dbdaee3cdbf8c07fc0bbfc1`

## Limitations

* One session, one fixed start, one configuration. No claim about other models, other starts or the effect of feedback.
* Results describe claude-haiku-5-5 at low effort with thinking disabled under this harness, not the model's full capability.
* Differences between flights are described only. They cannot be separated from the growing text history and the window of the last four screenshots.
* No claim that the model reads the screen's numbers, unless its own visible text shows it.
* Outcomes come from the game's referee. A statement by the model never counts.
* 10 of 10 flights are missing. The counts above are for the finished ones only and are not extrapolated.
* Different browser: this session used 160.0.8195.19, the baselines 156.0.8078.4.
