# Proposal: decisions about protocol sections 6 and 10 before the study

> **Accepted by the owner on 2026-12-27.** The dated decisions are in `PROJECT.md`, section 0.3. The rest of this page is the proposal as it was written.
>
> **Proposal only.** The accepted text (`docs/BLIND_PLAY_PROTOCOL_V1_CANDIDATE.md`) is unchanged. Nothing here counts until the owner writes it, dated, in `PROJECT.md`.

The code used for M1 is stricter about money than the accepted text, and the study would use the same code. Two passages of the text are therefore out
of date, and a few cases have no rule at all.

## 1. Section 6, Money

Now: the text says that each call reserves the *estimated* input, about 2 characters per token. The code reserves more. Proposed wording:

> On YYYY-MM-DD, I accept this correction to protocol section 6 (Money) for P1 v1: with real money, each call reserves an upper bound instead of the
> estimate. It is one input token per byte sent, not counting the pictures' own bytes, 1,600 per screenshot and 1,024 for the provider's additions, all at
> twice the input price, plus 2,048 output tokens. The higher price for long prompts applies when this bound passes 100,000 tokens. The estimate of about 2
> characters per token still decides the 90,000-token limit. The caps stay the same. This can stop a session earlier, never later.

## 2. Section 10, stopping rules

Now: rule 9 ends the session when another model answers, but does not say what is booked. A cost above the reservation has no rule. Proposed wording:

> On YYYY-MM-DD, I accept these additions to protocol section 10 for P1 v1. Rule 9: if another model answers, the whole reservation stays booked, or the
> reported cost if that is higher. Rule 19: the session ends, with stop reason `charge_above_reservation`, when the provider reports more input tokens or a
> higher cost than was reserved. If a reply says that it ran in the US only, which costs more than the list price, the whole reservation stays booked, or the
> reported cost if that is higher, and the session goes on unless rule 19 applies.

## 3. Cases without a rule

The tools do the cautious thing today. Each needs a yes or another answer.

| # | Case | What the tools do now |
| --- | --- | --- |
| 1 | A flight ended according to the referee's log, but its receipt is lost | Listed as missing. Not counted, not even if the log says it landed. The report says NOT VERIFIED |
| 2 | The replay does not reproduce the session | The report says NOT VERIFIED at the top, still lists every flight, and no film is made. Whether such outcomes may be published is open |
| 3 | A flight is missing before the first landing | "First landing: episode N", with the note that an earlier one is not excluded |
| 4 | The study is started but breaks before the first call | It is not the study session, because no answer of the model can exist. It is recorded in the ledger and must be reported (the report tool does not add it: a person copies it from `reconcile --ledger`), and it needs a new approval file. See the wording below |
| 5 | The browser differs from the baselines' (they used Chromium 156; `main` pins Playwright 1.66.0 with Chromium 160) | The pre-registration stays unfinished until the owner decides; the report states the difference. `run` prints the browser version but does not refuse another one: a person compares it with the record |

For case 4, proposed wording for protocol section 10:

> On YYYY-MM-DD, I accept this addition to protocol section 10 for P1 v1. Rule 20: the study is used up when the ledger durably reserves its first model
> call, before that call is sent. From then on there is no second study and no further smoke test, whatever happens, also if that call is rejected (401 or
> 429). A start that ends before any reservation, for example because the sandbox or the game does not start, does not use the study up. It may be started
> again only if the hash-checked ledger proves that no study session has a reservation, and only with a new approval file. Every such start is recorded in
> the ledger and reported with the study: a person copies it from `reconcile --ledger` into the report, because the report tool does not add it.

The study decision proposed in `docs/LIVE_TRANSPORT_PREPARATION.md` says the same in short. The code checks that exact wording, so both are needed only if the
owner wants the rule in the protocol's words as well.

For case 5 the choices are those of `docs/PREREGISTRATION_DRAFT.md` section 3: go back to the baselines' browser, record the baselines again, or keep the browser and disclose
the difference. **Recommended: keep and disclose**, because M1 ran at a commit that pins 1.66.0, so the study then uses the browser that M1 tested.

**A free check of 2026-12-27, not a baseline and not evidence for the study.** The seven `matched-1000` scripts were played again on a Linux computer in Chromium
158.0.8127.88, without the sandbox, and the records were deleted afterwards. All 70 flights gave exactly the published outcome, frames, score, message, last fuel
and last altitude. Chromium 160 could not be downloaded there. What is known for 160.0.8195.19: the Windows tests of this repository run with it and pin the `idle` flight, and
its 1,293 frames, first picture and last picture are the same as in the baselines, byte for byte. **Not checked:** the other six scripts in Chromium 160, on the owner's PC.

## 4. Ready to paste into `PROJECT.md`

**The owner accepted all nine on 2026-12-27, and they are in `PROJECT.md`, which decides.** This is the wording they were asked about; the study itself is not approved. How it was meant to be used: each decision is separate, pasted only if the owner agrees, each as its own paragraph, with the real date instead of `YYYY-MM-DD`. The pre-registration
tool reads decisions 2 to 8 by their first words, so keep "On ..., I accept". All of them must be in `PROJECT.md` before the pre-registration record or together with it.

**Decision 1, M1 is done.** Two edits. In section 0.2, row "Blind screenshot-and-keyboard original-game player", replace

```text
**no AI player has run**. Before one may: the owner decisions in `docs/LIVE_TRANSPORT_PREPARATION.md`, API billing set up by the owner, and enabling the gate in a reviewed commit.
```

with

```text
**one AI technical test flight has run** (M1, 2026-12-26: 30 calls, 1,165 frames, no landing and no crash; not a study result, see `docs/M1_SMOKE_TEST_RESULT.md`). The study has not run. Before it may: the pre-registration, the owner's dated study decision, and enabling the gate in a reviewed commit.
```

and in section 0.3, after "The smoke test runs on the verified Windows PC (D6). ...", add

```text
**Result, 2026-12-27:** M1 ran once on 2026-12-26 (Pacific time) at commit `b866c66d94e572ab46e681154e08094dcd9e6fff`: 30 calls, 1,165 frames, ended by the call limit, no landing and no crash, $0.0364582 by the ledger. On 2026-12-27 the owner read "About 4 cents" in the Console for the `react-smoke` key and, asked whether to mark the first test flight step as complete, answered "Mark it complete". This marks the M1 milestone only. It approves no further run, no spending and nothing about the study. Report: `docs/M1_SMOKE_TEST_RESULT.md`.
```

**Decisions 2 to 9.** The heading may be pasted too, if this happens before the record:

```text
#### Rules for the P1 v1 study: owner decisions

> On YYYY-MM-DD, I accept this correction to protocol section 6 (Money) for P1 v1: with real money, each call reserves an upper bound instead of the estimate. It is one input token per byte sent, not counting the pictures' own bytes, 1,600 per screenshot and 1,024 for the provider's additions, all at twice the input price, plus 2,048 output tokens. The higher price for long prompts applies when this bound passes 100,000 tokens. The estimate of about 2 characters per token still decides the 90,000-token limit. The caps stay the same. This can stop a session earlier, never later.

> On YYYY-MM-DD, I accept these additions to protocol section 10 for P1 v1. Rule 9: if another model answers, the whole reservation stays booked, or the reported cost if that is higher. Rule 19: the session ends, with stop reason `charge_above_reservation`, when the provider reports more input tokens or a higher cost than was reserved. If a reply says that it ran in the US only, which costs more than the list price, the whole reservation stays booked, or the reported cost if that is higher, and the session goes on unless rule 19 applies.

> On YYYY-MM-DD, I accept this addition to protocol section 10 for P1 v1. Rule 20: the study is used up when the ledger durably reserves its first model call, before that call is sent. From then on there is no second study and no further smoke test, whatever happens, also if that call is rejected (401 or 429). A start that ends before any reservation, for example because the sandbox or the game does not start, does not use the study up. It may be started again only if the hash-checked ledger proves that no study session has a reservation, and only with a new approval file. Every such start is recorded in the ledger and reported with the study: a person copies it from `reconcile --ledger` into the report, because the report tool does not add it.

> On YYYY-MM-DD, I accept this addition to protocol section 13 for P1 v1, for a flight whose receipt is lost: if the referee's log says that a flight ended but the flight's receipt is missing, the flight counts as missing. It is never counted as finished or as a landing, even if the log says that it landed. The report says so and is marked NOT VERIFIED.

> On YYYY-MM-DD, I accept this addition to protocol section 13 for P1 v1, for a replay that does not match: if the replay does not reproduce the recorded session, its outcomes may be published only in a report marked NOT VERIFIED at the top, which lists every flight and says that the replay did not match. No such outcome is presented as confirmed, and no film is made from that session.

> On YYYY-MM-DD, I accept this addition to protocol section 13 for P1 v1, for a flight missing before the first landing: the report names the first recorded landing by its episode number, lists the missing flights before it, and says that an earlier landing is not excluded.

> On YYYY-MM-DD, I accept this addition to protocol section 9 for P1 v1, for the browser: the study runs in Chromium 160.0.8195.19 (Playwright 1.66.0), the version the M1 smoke test's code uses, although the baselines were recorded in Chromium 156.0.8078.4 (Playwright 1.64.1). The baselines are not recorded again. The pre-registration and every report that shows the study beside the baselines name both versions and state this difference as a limitation. Before the start, a person compares the browser version that `run` prints with the one in the pre-registration, because the gate does not refuse another one.

> On YYYY-MM-DD, for the commit that sets `LIVE_CALLS_PERMITTED = True` for the study (M5), I accept red CI on these conditions: its parent is a `main` commit with green CI on Ubuntu, Windows and macOS; the commit changes only that one line; every failing test is listed in `scripts/live_flag_failures.json`; a reviewer has approved that exact commit; and its branch is never merged.
```

In this order: 2 money, 3 rules 9 and 19, 4 rule 20, 5 lost receipt, 6 replay does not match, 7 missing flight before a landing, 8 browser, 9 red CI for the flag commit.
