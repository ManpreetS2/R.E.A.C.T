# R.E.A.C.T. ERP: research roadmap (draft)

**ERP (Expanded Research Program) is a plan. Nothing in it has started, and this page approves nothing:** no paid call, no run, no protocol. Each stage needs
its own protocol, budget and dated approval by the owner in `PROJECT.md`. v1 is frozen at `v1.0.0`; its study is not repeated, extended or re-analysed here.

## What v1 leaves open

* The one pre-registered study (Claude Haiku 5.5) completed no flight, so it says nothing about whether that configuration could land ([result](V1_STUDY_RESULT.md)).
* In exploratory flights, Claude Opus 5.6 landed in 3 different flights and one deliberate repeat. Model, effort, thinking, screenshot history, limits and
  isolation all differed from the study at once. Nobody can say which of them mattered.
* There is one start position, so a player can repeat a flight that worked, and did.

## Questions, in order

| Stage | Question | Why in this place |
| --- | --- | --- |
| 1 | Does a configuration that landed in exploratory flights also land under rules fixed beforehand, with full isolation? | Everything later needs a player that finishes flights |
| 2 | Does it still land from starts it has not seen? | Separates flying from repeating one known path |
| 3 | Which difference matters: model, thinking, screenshot history or limits? | Changes one thing at a time |
| 4 | Do later flights in a session go better than first flights, compared with sessions that keep no memory of earlier flights? | The original learning question. It is only answerable after 1 and 2 |

Other games and Minecraft are not part of these stages.

## What must be built first, offline and without cost

1. **Different starts.** Vary the start without changing the game's own files or physics, record the start with every flight, and keep a reserved set nobody plays before the final run.
2. **A gateway for the longer sessions.** v1 allows 8 tool calls and 2,048 output tokens per reply, a 90,000-token context and four screenshots. The exploratory
   flights went past the first three limits and kept all screenshots. New limits must be fixed and tested before a registration.
3. **Cost accounting for cached and thinking tokens**, checked against the provider's own figures.
4. **New scripted baselines** on the new starts and the same browser as the AI sessions. v1's baselines used an older one.
5. **A stopping rule that fits.** Decide beforehand how an AI that stops using the controls is counted, and how many sessions are needed when that happens.

## Rules for every stage

* The number of sessions is chosen from a written calculation, not from what is left of a budget. Flights in one session share a conversation, so the session is the
  unit that is counted.
* Pre-register the question, the settings, the outcome, the stopping rules and the analysis. Report every session, also the failed ones.
* Exploratory flights stay separate and never enter a study's count.
* The model may know this kind of game from its training. New starts reduce that problem; they do not remove it.
* Raw records get an off-machine copy before a result is published.

## Cost: only for orientation

The exploratory flights cost $0.54 for one flight and $2.34 for a session of three, at the prices of 2026-12-30. Longer sessions cost more per flight, because the
whole history is sent again. No budget is proposed here. Each protocol states its own limit.

## Decisions for the owner before stage 1

1. Which question comes first: the order above, or another one?
2. Which model or models, and a money limit for stage 1.
3. Same repository or a new one. Recommendation: a new one that uses `v1.0.0`, so v1 stays frozen.
