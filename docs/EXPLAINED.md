# R.E.A.C.T. in plain English

## The question

Can an AI learn to land a rocket just by trying, watching what happens, and trying again?

The game is ApolloLander, a simple moon-landing game by Seb Lee-Delisle. The player steers a small ship with a keyboard.
Come down gently on flat ground and you land. Come down too fast, or on a slope, and you crash.

## See it for yourself

This makes one web page with two simulated flights to watch. It is free, needs no account or key, and uses no internet
once the project is installed. You need Python 3.11 or newer and Node.js.

```bash
python -m pip install -e ".[environments]"
python examples/plain_english_demo.py --out runs/plain-demo
```

Then open `runs/plain-demo/index.html` in a web browser. **There is no AI in it.** A person wrote the rules that fly both
ships. The page shows how the test works, not a result.

## Two different experiments

They are easy to mix up, and they answer different questions.

1. **The main one: playing by sight.** The AI sees only pictures of the screen and can only press keys. It is told
   "Land the rocket" and nothing else: not which key does what, and not how the game works.
2. **The earlier one: adjusting an autopilot.** A person wrote an autopilot with a set of numbers in it. The AI could change
   those numbers between flights. It never saw the screen or pressed a key.

## How the test is kept fair

- **The AI cannot mark its own work.** A separate referee program reads the game itself and decides whether the ship
  landed.
- **The AI cannot peek.** In the main experiment it runs in a locked-down space with no access to the game's code.
- **Everything is recorded.** Each session can be replayed and must give the same pictures again.
- **There is something to compare with.** Fixed scripts that ignore the screen were run first. If the AI lands, we can see
  whether pressing keys without looking would have done as well.
- **The rules are written down first.** The number of tries and the way of counting are fixed before the AI plays, and every
  try is reported, including the bad ones.

## What has happened so far

- **Main experiment:** the game, the referee and the safety limits are built, and the fixed scripts have been run.
  **An AI has made one short test flight**, only to check that the equipment works. It could make 30 decisions, and they ran out
  while the ship was still in the air: no landing and no crash.
  ([Test flight report](M1_SMOKE_TEST_RESULT.md))
- **The real test** ran once, on 2026-12-30, with a small, cheap AI (Claude Haiku 5.5). **It did not land.** During the first of
  ten flights it kept writing messages instead of pressing keys, and a rule fixed beforehand ended the test.
- **Extra flights outside the test:** a different AI (Claude Opus 5.6), with the same instructions but more thinking and looser limits, landed 4 times out of 4, once by repeating its own key presses. These flights
  were tries, not a planned test, so they show that it can be done but not how often or why.
  ([Both results](V1_STUDY_RESULT.md))
- **Earlier experiment:** two small paid trials were run with one AI model, after two single test calls (Missions 006
  and 008). **Neither trial showed that feedback helped it improve.** The details are in the
  [first](assets/study-v2-pilot/RESULTS.md) and [second](assets/study-v3/PILOT_RESULTS.md) trial reports.

Even a good result would be limited. One AI, one game and a few tries cannot show that AI in general learns this way. The AI
may also already know about rocket games from its training.

## Words you will meet in this repository

| Word | Meaning |
| --- | --- |
| Episode | One flight, from start to landing, crash or time limit |
| Controller | The autopilot, with its numbers |
| Revision | One changed version of those numbers |
| Reward | The simulator's score for a flight |
| Baseline | A simple comparison player that is not an AI |
| Mock | A scripted stand-in used to test the equipment for free |
| Seed | A number that picks the starting position, so a start can be repeated |
| Held-out | Starting positions set aside, not used until the final check |

## Where to go next

[PROJECT_HANDOFF.md](PROJECT_HANDOFF.md) is the current state on one page. [DEMO.md](DEMO.md) is the longer technical demo.
[RESULTS_AND_LIMITATIONS.md](RESULTS_AND_LIMITATIONS.md) has the recorded numbers and their limits.
