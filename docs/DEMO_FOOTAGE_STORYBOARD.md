# Demo footage storyboard and shot list (text only)

This is a plan. Nothing here has been recorded, rendered, or run against a model. It turns the steps in [DEMO.md](DEMO.md) into a shot list for the 15-minute technical demo.

## Ground rules for every shot

- Everything on screen comes from an offline command, a scripted mock, or a stored replay. No model or provider is called.
- The scripted mock is **not** an LLM. Say "scripted model" out loud whenever its output is on screen.
- No shot may claim that an LLM learned, improved, or succeeded. The honest empty slots are real multi-provider results and independently validated rankings.
- Held-out runs in this demo use already-exposed engineering seeds `1000000-1000007`. The reserved research cohort is never shown or used.
- Live-model runs need explicit owner spend approval and are out of scope here.

## Shot list

Times match the timing guide in DEMO.md (15 minutes total, with about 1 minute of slack).

| # | Min | On screen | Offline source | May claim | May NOT claim | Spoken line |
| --- | ---: | --- | --- | --- | --- | --- |
| 1 | 0-2 | README diagram, then `docs/INTERFACES.md` | `README.md`, `docs/INTERFACES.md` (just open the files) | R.E.A.C.T. compares in-context controller revisions with numerical rewards against a matched no-feedback arm. Physics scores the flight. | That the comparison has produced a result. | "This project asks one question: do numerical rewards change how a controller gets revised, compared with a matched arm that gets no feedback? The simulator, not a model, scores each flight." |
| 2 | 2-3 | ApolloLander experiment page in a browser (optional) | `cd frontend/apollolander && python3 -m http.server 8766` | This is the same physics the Python adapter drives. | That a model is playing. | "This is the lander physics. The Python harness drives this same code, so what you see is what gets scored." |
| 3 | 3-5 | Terminal: two runs finish, CLI summaries | the two `python -m rewardbench.run ... --mode mock` commands in DEMO.md step 3 | Both arms ran with identical settings and produced revisions, episodes, mean reward, and a SQLite file. | That the mock is a model, or that rewards here show learning. | "Both arms run offline with a scripted stand-in model, not an LLM. We are checking the plumbing and the bookkeeping." |
| 4 | 5-7 | Terminal: two `sqlite3` tables (attempts, episodes), then the no-feedback database | the `sqlite3` queries in DEMO.md step 4 | Every revision and every episode reward is stored. In the no-feedback arm, rewards are stored for analysis but withheld from the model's history. | That the reward differences between arms mean anything. | "Every attempt and every score is on disk. In the no-feedback arm the scores are recorded but never shown to the controller, which is the whole point of the matched comparison." |
| 5 | 7-10 | Terminal: held-out output with `freeze_id`, `controller_hash`, seed list, `success_count` | `python -m rewardbench.heldout ...` from DEMO.md step 5, for both databases | The final controller is frozen, then evaluated on sealed starts. No model calls happen. Both arms get the same starts. A repeat run exits with code 2. | That these seeds are fresh research seeds, or that success counts show model skill. | "The controller is frozen and hashed, then flown on starts it has never seen. No model is called here. These are previously exposed engineering seeds, not the reserved research set." |
| 6 | 10-12 | `report.md`, then the PNG figures (or the tracked samples) | `python -m rewardbench.analysis report ...`, or `docs/assets/v1-evidence/figures/*.png` | The report builds from the logs and draws true recorded flight paths. | That the curves are evidence of learning. Label them "scripted mock". | "These plots come straight from the logs. The data is from the scripted mock, so read them as a check that reporting works." |
| 7 | 10-12 | Terminal: replay check prints `True` | the Python snippet in DEMO.md step 7 (`verify_flight_record` on the tracked flight file) | A recorded flight replays and matches the original. | That replay shows model quality. | "A saved flight can be replayed and compared to the original, so results can be checked by anyone." |
| 8 | 12-14 | Baseline report page | `examples/apollolander/research_development_baseline/DEVELOPMENT_BASELINE_REPORT.md` | Random, coast, and hover score 0/16 landings. Hand-specified guidance scores 16/16. Held-out was unused while tuning. | That any LLM reaches the hand-specified result. | "The task is hard for naive play and easy for a hand-written controller. That tells us the difficulty, not whether anything learns." |
| 9 | 14-15 | Plain slide or the DEMO.md "Close with honesty" list | DEMO.md step 9 | What is proven (offline plumbing, isolation, replay) and what is empty (live LLM results, validated rankings). | Any LLM success. | "What is proven is the measuring instrument. What is not yet there are real model results. That needs owner-approved spend." |

Shots 6 and 7 are consecutive and share the 10-12 minute slot, as in the DEMO.md timing guide.

## Capture path (for later owner use)

The existing offline tool `src/rewardbench/blindplay/footage.py` can turn a recorded blind-play session into a video by deterministic replay. Nothing is synthesised, and it refuses to render unless the replay reproduces the recorded screenshots exactly.

```bash
python -m rewardbench.blindplay.footage <session_dir> --out <new_dir> [--every N] [--episode K] [--fps 30]
```

Notes for the owner:

- It reads a recorded blind-play session directory (the session folder or its `referee` folder) and writes to a **new** output directory. It never overwrites.
- It is **not run as part of this storyboard.** It needs the blind-play extras (`pip install -e ".[dev,blindplay]"` and `python -m playwright install chromium`).
- Each frame carries a "REPLAY OF RECORDED SESSION" label. Keep that label in any published clip. A session played by the mock provider is also labelled "MOCK MODEL - NOT AI, NOT A RESULT", and such a clip is a rehearsal, never M8 evidence. Without the host record beside it, a recording is labelled "PLAYER TYPE UNKNOWN"; do not publish such a clip.
- Only use sessions the owner has approved for sharing. Do not publish raw or private data.
- Terminal shots (3 to 5, 7) are ordinary screen captures of the commands above. The footage tool applies only to blind-play sessions.

## Status

Storyboard only. No footage exists yet, and no milestone or study status changes with this file.
