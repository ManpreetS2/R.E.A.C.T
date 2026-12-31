# The blind-play study P1 v1: result

**The AI did not land. None of the ten planned flights finished.** The session is a feasibility case study of one configuration on one fixed start.
It was pre-registered in `PROJECT.md` (#99) before its first model call, ran once on 2026-12-30, and is used up. It is not repeated.

| Fact | Value |
| --- | --- |
| Session | `study-1`, 2026-12-30, 15:51 to 15:55 Pacific time, Windows |
| Commit | `0f1da37` (the pre-registered code plus the record and the one-line live flag; never merged) |
| Model settings | `claude-haiku-5-5`, effort `low`, thinking `disabled`, `keyset.v2` |
| Flight 1 | **Unfinished**: 1,755 of 8,000 frames. Neither a landing nor a crash |
| Flights 2 to 10 | Not started |
| Ended by | `consecutive_invalid_replies`: 10 replies in a row without a tool call, a rule fixed beforehand |
| Model calls | 84 of 150; 32 replies without a valid tool call |
| Cost | $0.1885439 by the ledger, $0.3310211 counted in total of $1.00. Not yet compared with the Console |
| Replay in a fresh browser | Reproduced; 103 of 103 screenshots identical |
| Screen against referee | Nothing to compare, because no flight finished |

The unchanged report of the project's tool, with every flight, the baselines and the file hashes, is in [`assets/v1-study/REPORT.md`](assets/v1-study/REPORT.md)
(sha256 of the original `acd59ae65ed8c25525bed430fb5e15524c54e40eb8badc2e7431fdc6c89b424d`).

**Film:** made from the replayed record of this session, every frame, 1,846 pictures. sha256
`b450fefba06bea5cbd5ca285862fa0fa8a73e9ca408e9bb8081f2c2448fdaea4`. The owner keeps it with the raw records; neither is in this repository.

In flight 1 the model wrote that it would make no more tool calls and asked for manual control or the physics of the game. It got only the fixed reminder.

**What this supports:** this configuration did not finish a flight under these rules. **What it does not support:** any statement about whether it would have
landed if it had kept playing, about other models, or about learning. All limitations are in [`RESULTS_AND_LIMITATIONS.md`](RESULTS_AND_LIMITATIONS.md).

**Two faults in the tools, outside the session:** the film tool refused to film every single frame of a flight that ends, and a refused film lost the written
report. Both are fixed in the pull request that adds this page. The records were not affected. The study's report was made with a patched copy of the tool, identical to this fix except for
line endings in the checksum file.

## Separate from the study: exploratory flights

> **Exploratory. Not pre-registered, not study data, not comparable with the study.** The model, effort, thinking and the kept screenshot history all differ.

After the study, paid flights with another model were flown; `PROJECT.md` records the owner's words. The first Claude Opus 5.6 flight landed; three more were flown in one second session.
All Opus 5.6 flights that were made are listed here.

| Session | Flight | Result by the referee | Frames | Points in the game |
| --- | --- | --- | --- | --- |
| 1 | 1 | Perfect landing | 2,020 | 200 |
| 2 | 1 | Perfect landing | 3,207 | 100 |
| 2 | 2 | Perfect landing | 2,761 | 400 |
| 2 | 3 | Perfect landing, **the same key presses as flight 2 on purpose** | 2,761 | 400 |

So there are 4 landings but only 3 different flights, and they are not independent: session 2 was one conversation, and its flight 2 began with the same
18 actions (1,200 frames) as its flight 1.

![The game's screen after the first landing: YOU DID IT! PERFECT LANDING 200 POINTS](assets/v1-study/exploratory-landing.png)

* **Same as in the study:** the instructions, the reminder "Use a tool to continue.", the tools, the keys, the start, the 8,000-frame limit and the unchanged referee.
* **Different:** `claude-opus-5-6`, effort `high`, adaptive thinking, all screenshots kept instead of the last four, 1 and 3 flights instead of 10, and no
  AppContainer around the player. The model had only the two game tools and no access to files, but this is weaker isolation than the study's.
* **Looser limits:** no cap on tool calls per reply (study: 8; Opus sent up to 25), 8,000 output tokens per reply (study: 2,048; Opus used up to 2,130), no
  context limit (study: 90,000 tokens; Opus used up to 237,628) and 20,000 game requests (study: 1,000; Opus used 46 and 181). Prompt caching was on, and the
  API library could retry failed calls. **Session 2 could not have run in this form under the study's limits.**
* **Checks:** both sessions replayed in a fresh browser with all screenshots identical (45 of 45 and 180 of 180); the screen agrees with the referee in all 4 flights.
* **Cost:** $0.541860 and $2.336992, together $2.878852, calculated from the token counts the provider reported. Outside the study's ledger.
* **Before that:** local open models (`gemma4:12b`, `qwen3-vl:8b`, `qwen3.5:9b`) flew exploratory flights on the owner's PC, most of them with the
  game explained to them. None landed.
* **What this does not show:** learning, a success rate, or why Opus landed where Haiku did not. Several settings changed at once, and the model may know this kind
  of game from its training. A claim needs a new protocol and a new pre-registration.
* sha256 of `referee.jsonl`: session 1 `8c9a10c43973313b1b1c2dfead32cf7ed5a1ca7618cec2d9141b954d0fb6630a`,
  session 2 `6f5ed76ea4e08e2dda0ac7deb86db21c050a2176597f3be10ba8186518a6ebf5`.
