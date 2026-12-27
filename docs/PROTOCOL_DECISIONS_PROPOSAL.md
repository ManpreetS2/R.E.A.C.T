# Proposal: decisions about protocol sections 6 and 10 before the study

> **Proposal only.** The accepted text (`docs/BLIND_PLAY_PROTOCOL_V1_CANDIDATE.md`) is unchanged. Nothing here counts until the owner writes it, dated, in `PROJECT.md`.

The code used for M1 is stricter about money than the accepted text, and the study would use the same code. Two passages of the text are therefore out
of date, and a few cases have no rule at all.

## 1. Section 6, Money

Now: the text says that each call reserves the *estimated* input, about 2 characters per token. The code reserves more. Proposed wording:

> On YYYY-MM-DD, I accept this correction to protocol section 6 (Money) for P1 v1: with real money, each call reserves an upper bound instead of the
> estimate. It is one input token per byte sent, 1,600 per screenshot and 1,024 for the provider's additions, all at twice the input price, plus 2,048
> output tokens. The higher price for long prompts applies when this bound passes 100,000 tokens. The estimate of about 2 characters per token still
> decides the 90,000-token limit. The caps stay the same. This can stop a session earlier, never later.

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
| 4 | The study is started but breaks before the first call | It is not the study session, because no answer of the model can exist. It is recorded in the ledger, must be reported, and needs a new approval file. See the wording below |
| 5 | The browser differs from the baselines' (they used Chromium 156; `main` pins Playwright 1.66.0 with Chromium 160) | The pre-registration stays unfinished until the owner decides; the report states the difference |

For case 4, proposed wording for protocol section 10:

> On YYYY-MM-DD, I accept this addition to protocol section 10 for P1 v1. Rule 20: the study is used up when the ledger durably reserves its first model
> call, before that call is sent. From then on there is no second study and no further smoke test, whatever happens, also if that call is rejected (401 or
> 429). A start that ends before any reservation, for example because the sandbox or the game does not start, does not use the study up. It may be started
> again only if the hash-checked ledger proves that no study session has a reservation, and only with a new approval file. Every such start is recorded in
> the ledger and reported with the study.

The study decision proposed in `docs/LIVE_TRANSPORT_PREPARATION.md` says the same in short. The code checks that exact wording, so both are needed only if the
owner wants the rule in the protocol's words as well.

For case 5 the choices are those of `docs/PREREGISTRATION_DRAFT.md` section 3: go back to the baselines' browser, record the baselines again, or keep the browser and disclose
the difference. **Recommended: keep and disclose**, because M1 ran at a commit that pins 1.66.0, so the study then uses the browser that M1 tested. Its weak point: nobody
has checked whether the baselines come out the same in Chromium 160.
