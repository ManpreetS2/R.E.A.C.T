> **Superseded in parts (Mission 019, 2026-11-05).** Current sources: `docs/BLIND_PLAY_PROTOCOL_V1_CANDIDATE.md` (the consolidated text), `PROJECT.md` §0.3 ("P1 v1 owner decisions — 2026-11-05") and `docs/MISSION_018_OWNER_AMENDMENTS.md`. The body below is kept as the historical record of that mission (apart from the Mission 018 credential-check updates and the baselines note before "Remaining limitations").
>
> Outdated in the body below: the status line "approves nothing" and every "Proposed" cell in the provisional-candidate table (model, effort, thinking `disabled`, platform, 1 episode / 30 calls, caps $0.50 / $1.00 are now owner-approved research settings with no execution authority); the closing "Owner decisions" list and the section "Owner decisions" (thinking, effort, smoke test versus pre-registered session, keyset, provider and caps, transport are decided as research settings; billing, the flag and the off-machine backup remain open owner-only actions, D15); Incompatibility 3's "would need that ordering amended" (decided: an excluded smoke test after any approved baselines, before pre-registration); the test counts (890/881); and the references to draft protocol sections as the governing text (the governing text is the candidate protocol). The credential-file row and limitation were already updated in Mission 018. Still true: `LIVE_CALLS_PERMITTED = False`. Since 2026-12-26 the real endpoint has been used once, for the M1 technical test flight (`docs/M1_SMOKE_TEST_RESULT.md`), so the status line below is history.

# Live transport preparation (Mission 015B)

**Status (2026-10-30): the live transport is built and verified against a local mock HTTP server only. The gate is closed
(`LIVE_CALLS_PERMITTED = False`). No real request, test request or token-counting request was made; nothing authenticated to any API
and nothing was charged. No model has played. Nothing is pre-registered. The candidate below is provisional and approves nothing.**

Builds on `docs/OFFLINE_AI_GATEWAY.md`. Research protocol: `docs/BLIND_PLAY_PROTOCOL_V1_DRAFT.md` §14. Chronology:
`docs/assets/live-transport-preparation/DEVLOG.md`.

## Provisional candidate

| Setting | Value | Status |
| --- | --- | --- |
| Provider, model | Anthropic Claude API, `claude-haiku-5-5` | Proposed |
| Effort | `low` | Proposed |
| Thinking | `disabled` | **Proposed by this mission; see Incompatibility 1** |
| Platform | Windows | Proposed |
| Pilot | 1 episode, up to 30 model calls | Proposed |
| Caps | $0.50 session, $1.00 cumulative including $0.106019 already recorded | Proposed |

## Verified against official documentation (read 2026-10-30, no API used)

| Fact | Finding | Source |
| --- | --- | --- |
| Model ID | `claude-haiku-5-5`, a pinned snapshot despite having no date. Retirement not before 2027-10-07 | [Models overview](https://platform.claude.com/docs/en/about-claude/models/overview) |
| Price, prompt ≤ 100,000 tokens | $0.10 input, $0.50 output per MTok | [Pricing](https://platform.claude.com/docs/en/about-claude/pricing) |
| Price, prompt > 100,000 tokens | $0.50 input, $2.50 output, for that whole request, counting cache reads and writes | Pricing |
| Tool overhead | 286 tokens with `tool_choice: auto`, plus the tool definitions | Pricing |
| Context, output | 1M tokens, 128K output. Our limits (90,000 estimated, 2,048) sit far below both | Models overview |
| Image cost | ⌈w/28⌉ × ⌈h/28⌉, so 1280×720 = **1,196** tokens. Protocol §10 assumed 1,229; the gateway's 1,600 bound holds | [Vision](https://platform.claude.com/docs/en/build-with-claude/vision) |
| Image size | High-resolution tier (2,576 px, 4,784 tokens), so 1280×720 is **not resized**. PNG supported, 10 MB base64 limit | Vision |
| Images in tool results | Allowed. Up to 600 per request; a stricter dimension limit applies above 20, which we never reach | Vision |
| Authentication | `Authorization: Bearer <key>`; `x-api-key` is called legacy; `anthropic-version: 2023-06-01` | [Authentication](https://platform.claude.com/docs/en/manage-claude/authentication) |
| Workspace | A key scoped to one workspace needs no workspace header. An unscoped key gets a 400 without it | Authentication |
| Thinking | On by default. `disabled` is accepted at effort `high` or below | [Troubleshooting thinking](https://platform.claude.com/docs/en/build-with-claude/thinking-troubleshooting) |
| `max_tokens` | Hard cap on thinking plus text together | [Steering thinking](https://platform.claude.com/docs/en/build-with-claude/thinking-steering-and-cost) |
| Forced tool use, fallbacks | Accepted on this model but skips thinking; no server-side fallback exists for it. We use neither | Bundled API reference |
| Errors | 400 includes your own spend limit; 429 includes the tier spend cap (`enforced_spend_limit_reached`, no `retry-after`); 402 billing; 529 overloaded | [Errors](https://platform.claude.com/docs/en/api/errors), [Rate limits](https://platform.claude.com/docs/en/api/rate-limits) |
| Rate limits | Start tier: 1,000 RPM, 2M input and 400K output tokens per minute. New organizations may start lower, in an Evaluation tier | Rate limits |

**Not stated in the documentation read, so only a real call or the Console can settle them:** whether a reply's `model` field echoes exactly
`claude-haiku-5-5` (the gateway stops on any difference, after one charged call); whether 5xx and 529 failures are billed (the
ledger assumes worst case); the minimum credit purchase.

**Estimated cost of the pilot** (an estimate, not a measurement): each call has about 4,800 tokens of images, 500 of tools and overhead,
and up to about 4,000 of history, with thinking off and short replies. That is about $0.001 per call, so **about $0.03 for 30 calls**. The
gateway's own reservations are higher, about $0.002 per call at that size, so about $0.06 is what it would plan for. Its absolute ceiling
per call at the context limit is about $0.01. The $0.50 cap should not bind. (Since 2026-12-26 the smoke test reserves a stricter bound, about
$0.15 at most for 30 calls with short replies; see "What each paid call reserves".)

## Incompatibilities with the protocol

None of these was resolved silently. Each needs the owner's decision; §14 of the protocol lists them.

### 1. Thinking cannot work the way Mission 015A built it (blocker)

Three documented rules collide on this model:

* During tool use, thinking blocks must be passed back, and "rebuilding the message or filtering out `redacted_thinking` blocks triggers a
  400 error."
* A replayed block is rejected if anything before it changed. New accounts (created on or after 2026-08-31) are enforced by default, and a new
  API account for this project would be one.
* P1's last-four-screenshots policy changes earlier turns on every call.

So Mission 015A's approach of omitting `thinking`, which means adaptive thinking on this model, and then dropping the blocks is **not safe**: the
documentation is unclear on whether it gets a 400 at call 2. Protocol §5 also says thinking "cannot be turned off", which is **wrong for this model**. That is corrected in §14.

| Option | What the model gets | Protocol effect | Status |
| --- | --- | --- | --- |
| **A. `thinking: disabled`** (recommended) | No hidden reasoning. Reasons only in visible text, which it keeps | **Matches P1 §5 as written**: "Hidden reasoning is not requested". Cheaper and more predictable | **Built. The only mode the gate accepts** |
| B. Adaptive, replay blocks, `drop_block` beta | Thinks each call; loses replayed reasoning once history is edited | Stores opaque reasoning blocks, contrary to P1 §5; needs a beta header on every request | Not built |
| C. Adaptive, append-only history | Keeps all reasoning and every screenshot | **Abandons the last-four policy**; input cost grows through the session | Not built |
| D. Adaptive, provider-side context editing | Provider clears old tool results | Provider-specific; clears the counters too, changing P1's text memory; beta | Not built |

**The trade-off in A, stated plainly:** Anthropic recommends lowering effort rather than disabling thinking, and this choice may make the model
play worse. For the study that means results describe "Haiku 5.5 at low effort without thinking", never the model at full ability. On a different
model (Claude Opus 5.5), disabling is impossible, so this choice does not carry over to cross-model comparisons.

### 2. Effort is a new study parameter

P1 does not mention effort. `low` is cheapest but, per Anthropic, makes the model more likely to stop early in agentic loops. A model that stops calling
tools receives the fixed `Use a tool to continue.` and hits stopping rule 6 after 10 replies. That would be a real result about this configuration, not a
bug. The gate records effort in the configuration hash.

### 3. The pilot is smaller than P1

1 episode and 30 calls versus 10 and 150. P1 §11 already names a "smoke test", so this fits. But 30 calls may end before the episode does (`model_call_limit`), which is
reported as a session cut short. **The owner must decide whether the pilot is a technical smoke test, excluded from study results, or a pre-registered study
session.** P1 §7 and §11 order baselines and pre-registration before "any model session". A smoke test before those would need that ordering amended.

### 4. Cumulative cap across providers

The $0.106019 already recorded was OpenAI spending. "Cumulative including historical" is supported by opening the live ledger with that balance, leaving about
$0.894. This is a project accounting cap; Anthropic's Console will show none of the earlier spend.

### 5. Corrections to earlier assumptions

* Image tokens are 1,196, not 1,229 (§10's table barely moves).
* The tokenizer yields about 2.5 characters per token, so §10's history assumption may be slightly low. The gateway's estimate of 2 characters per token still overestimates.
* An earlier code comment said 529 was documented as not billed. It is not, so 529 now stays charged at worst case until reconciled.
* `docs/OFFLINE_AI_GATEWAY.md` advised using the provider's SDK for a live transport. This mission used the standard library instead; see below.

### 6. Unknowns only a real call can settle

Whether the model visibly reads the HUD; how often it writes a tool call as plain text with thinking off (documented for Opus 5, unknown here), which would count as an
invalid reply; whether safety classifiers misfire on this task (`general_harms`, `frontier_llm`), which would end the session as a refusal per P1.

## The gate

`src/rewardbench/blindplay/live_transport.py`, checked in this order. Each failure refuses without side effects.

| # | Requirement | Refused when |
| --- | --- | --- |
| 1 | `LIVE_CALLS_PERMITTED` True, in a reviewed commit | **Now.** Nothing else is even read |
| 2 | No `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_BASE_URL` in the environment | Any is set |
| 3 | Authorization file | Missing fields, extra fields, wrong types, unfilled `OWNER_` placeholders |
| 4 | Authorization content | Not the anthropic adapter, unsupported thinking, wrong configuration hash, any model but `claude-haiku-5-5` or any effort but `low`, any price below the list ([source](https://platform.claude.com/docs/en/about-claude/pricing), read 2026-12-26; both pinned in the code, so a recomputed hash does not help), not yet valid, expired, lasting over 7 days, prices checked over 7 days ago, caps above $0.50 / $1.00, more than 1 episode or 30 model calls (also with a recomputed hash), opening balance below $0.106019, checkout dirty or not at the authorized commit |
| 5 | Windows | Any other system. A Mac passes only with the owner's exact, dated decision ([wording](#the-same-steps-on-a-mac)) in `PROJECT.md` at the authorized commit, and only for one episode and at most 30 calls |
| 5b | Study only | See [the study](#the-one-study-session-m5). A smoke-test file never needs or gets this |
| 6 | Credential file | Missing, a link, inside the repository, wrong format, or (Windows, **fail-closed allowlist since Mission 018**) owned by anyone but your account, SYSTEM or Administrators; or its access list names anyone other than your own SID, SYSTEM, Administrators and OWNER RIGHTS; or the ACL or your SID cannot be read. Its content is never echoed |
| 7 | Live ledger | A mock ledger, missing the authorized opening balance, or not the newest state of the ledger used before |
| 8 | A person at a real terminal (`live_session.py`), or the owner's password | Input is not a terminal, a higher Console total is not counted, or the exact sentence is not typed; with the password: it is wrong or not set, or the Console shows more than the ledger |

**Then the key is checked for free.** One request to `/v1/messages/count_tokens` goes out after the sentence and before the approval is used. It
generates nothing, and the [documentation](https://platform.claude.com/docs/en/build-with-claude/token-counting) calls it "free to use" (read on
2026-12-26; it does not say that about listing models). It is sent once and logged in the ledger, without the key. If the key is refused or there
is no clear answer within 30 seconds in all and 64 KB, nothing starts and the approval can still be used. It cannot show whether there is credit on the account. A key file older
than a day only gets a warning with its age.

**What each paid call reserves.** One token per byte sent, not counting the pictures' own bytes, 1,600 per picture (1,196 documented) and
1,024 for what the provider adds (286 documented), all at the dearest input price (a one-hour cache write, twice the normal price), plus the full 2,048 output tokens. If that would
pass $0.50 or $1.00, the call is not made. If the provider still reports more, the run stops at once (`charge_above_reservation`). If
another model answers, it stops too (`model_mismatch`) and the whole reservation stays booked. It also stays booked, without a stop, when the
reply says that it ran in the US only, which costs 1.1 times the list price and can be a [workspace's default](https://platform.claude.com/docs/en/manage-claude/data-residency). A normal
episode keeps all 30 calls: with 300 characters of text per move the reservations grow from $0.0018 to $0.0076 a call, $0.15 for all 30 together,
even if every call cost all of it. The protocol (section 6, Money) still describes the looser estimate, which now only decides the context limit
and offline runs. **This needs a decision before the study.**

After that, the gateway requires the transport to be bound to the exact configuration hash and to a live ledger. The transport re-checks the flag on every send and refuses unexpected request
fields, any other model, and calls beyond the authorized number.

**The human step means no script or agent can start spending on its own**, including Claude Code. Flipping the flag and writing the authorization are not enough.

**The owner's password** is a second way to give that yes, for an owner who is on their phone. They choose it once in a private input box:
`python -m rewardbench.blindplay.owner_password --password-file <file> --store "$env:USERPROFILE\.react-secrets\owner-password.json"`. Only a
salted hash is stored. For each paid session the box asks for it again, shows the model and the most it can spend, and asks for the Console
total. An agent then adds `--owner-password-file <file> --console-total <USD>` to the `run` command. Every other check stays. The ledger notes
`confirmed_with: password`. If the Console shows more than the ledger, only a terminal will do.

*Its limit:* it is weaker than the terminal against a program on this computer. One that runs as your user can read the password while the file
exists, or replace the hash. So an agent must ask for a new answer each time, never keep or reuse one, and never write it in a chat or a log.

### Why the standard library

A provider SDK is the usual choice. This mission asked for the smallest possible transport, and `http.client` is it, matching the repository's existing `providers/http.py`. It needs no new
dependency, reads no ambient credentials, ignores proxy settings, makes one attempt per call (so the gateway counts and pays for every attempt) and does not follow redirects, which could carry the key to
another host. The cost is that we own the request format, so an API change would surface as an error at call 1. An owner preferring the SDK can swap this one class; the gateway does not change.

## How it was tested

All of it locally, with a mock server on loopback and a fake key. A fixture fails any test that tries to reach anything else. On the Windows PC: **890 tests collected, 881 passed, 9 skipped (POSIX or macOS only), 0 failed**, with the sandbox and browser required, and
115 of them new. **50 of 50 deliberately broken safety rules were caught** (`docs/assets/offline-ai-gateway/verify/mutation_check.py`), including every gate check. CI results are in the devlog.

* **Wire format:** exact headers and fields, no beta or workspace headers, thinking off, effort low, screenshot bytes identical inside image blocks. Conversation rules hold across awkward replies:
  starts and ends with user, alternates, tool results first, every call answered, no empty text, at most 4 images.
* **Usage:** exact accounting, thinking tokens recorded, worst-case bound, the 100,000-token price threshold.
* **Thinking and output:** returned thinking blocks are never replayed; a reply cut off at 2,048 tokens, spent entirely on thinking, or stopped for an unknown reason is never executed.
* **Authentication and billing failures:** 400, 401, 402, 403, 404, 413 stop at once with no charge or retry; your own spend limit; the tier spend cap is not retried; a key quoted in an error body is redacted.
* **Other failures:** 429 with `retry-after`, 500/504/529 charged at worst case, redirects not followed, malformed and oversized replies, a real socket timeout, connection refused.
* **Budget:** exhaustion stops before any HTTP request; historical spending counts; a session never overspends.
* **The complete path:** real sandbox, real game, real screenshots, real HTTP, mock API. The last four real screenshots reached the request byte for byte, and the fake key appeared in no record.
* **The sandbox** cannot read the credential, the authorization, or the transport's source.

**Never tested:** anything at the real endpoint. TLS to `api.anthropic.com`, the real auth header, real replies and real billing are unverified until an authorized smoke test.

## Configuring API billing without exposing credentials

For the owner, when ready. **Do this yourself in a browser and your own terminal. Do not paste the key into any chat, including Claude Code.**

### 1. Keep Claude Code on your subscription

**Never** set `ANTHROPIC_API_KEY` or `ANTHROPIC_AUTH_TOKEN` as an environment variable, with `setx`, in a profile, or in a `.env`. [They outrank a subscription login](https://code.claude.com/docs/en/authentication), so Claude Code would start
billing your API account. On Windows, `setx` also stores them where the sandbox can read them. The project's gate and host both refuse to run if they find such variables. Check any time with `claude auth status`: `authMethod` should say `claude.ai`.

### 2. In the Console ([platform.claude.com](https://platform.claude.com))

1. **Create or sign in to a Console account.** API billing is separate: the [billing article](https://support.claude.com/en/articles/8977456-how-do-i-pay-for-my-claude-api-usage) lists monthly API credits only for Max, Ultra and Team plans, not Pro.
2. **Buy the smallest credit amount offered**: Billing → Buy credits. Purchases are non-refundable and expire after one year. The minimum is not documented, so check the page.
3. **Leave auto-reload off.** If it is on: Billing → Manage auto-reload → Turn off, then confirm.
4. **Set an organization spend limit:** Billing → Spend limits → Set limit. `$1` is suggested.
5. **Create a workspace:** Settings → Workspaces → Create workspace, for example `react-smoke`. The Default Workspace cannot have a spend limit.
6. **Set the workspace's limit:** select it → Spend limits → `$1`.
7. **Create a key:** Settings → API keys → Create key. Name it `react-smoke-1`, set Linked account to yourself, **scope it to `react-smoke`**, and pick a short expiry, such as 1 day or 7 days. It is shown once. Do not save it elsewhere.

### 3. Store the key (run in your own PowerShell window)

These exact steps were run on this PC with a fake key, and the gate accepted the result. `Read-Host -AsSecureString` hides the key and keeps it out of your command history.

```powershell
$dir = "$env:USERPROFILE\.react-secrets"
New-Item -ItemType Directory -Force $dir | Out-Null
icacls $dir /inheritance:r /grant:r "${env:USERNAME}:(OI)(CI)F" | Out-Null
$secure = Read-Host "Paste the key" -AsSecureString
$plain = [Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure))
[IO.File]::WriteAllText("$dir\anthropic-smoke.key", $plain, [Text.UTF8Encoding]::new($false))
Remove-Variable plain, secure
icacls "$dir\anthropic-smoke.key"
```

The last line should list only your own account (plus SYSTEM or Administrators if your PC adds them). **Mission 018 (owner-approved amendment): the gate now allowlists** instead of only rejecting broad groups. Create the key file as the same Windows account that will run the session; the file's owner must be that account (or SYSTEM/Administrators), and its access list may name only your own account's SID, SYSTEM, Administrators and OWNER RIGHTS. Any other user, group, service account, AppContainer, Everyone, Users or Authenticated Users with an allow entry, an unreadable ACL, a NULL ACL, or an account SID that cannot be determined is refused. SYSTEM and Administrators are tolerated because they can read or take ownership of any file anyway. SDDL prints the machine's built-in Administrator (RID 500) and Guest (RID 501) accounts as the aliases `LA` and `LG`; the check accepts such an alias only when it is **your own** account (the current SID is that RID), never another account's. (This was found by GitHub's Windows runner, which runs as the built-in Administrator, and fixed in Mission 018.) The check is tested on real files granted to another specific user's SID, but it has never run against a real key. Never put this file inside the repository or `runs/`; the gate refuses it there. Agents on your machine run as your user, so the sandbox protects this file from the player, not from other tools you run. Do not ask an agent to read it.

### 4. Afterwards

Check Console → Usage against the local ledger, and record any difference with the `reconcile` command (below). **Delete the key** when the smoke test is done: API keys → menu next to the key → Delete. If you ever suspect a leak, delete it at once.

## What happens at the separately authorized smoke test

Not to be done until authorized. In order:

1. Owner records decisions in `PROJECT.md`, and in a reviewed commit sets `LIVE_CALLS_PERMITTED = True`.
2. Owner re-checks prices, then fills in the output of `python -m rewardbench.blindplay.live_session template`, adding that commit, and stores it outside the repository.
3. CI is green on that commit, and the checkout is clean.
4. In their own terminal, the owner runs the command below and types the Console total and then the confirmation sentence:

```powershell
.\.venv\Scripts\python.exe -m rewardbench.blindplay.live_session run --authorization <file> --credential "$env:USERPROFILE\.react-secrets\anthropic-smoke.key" --ledger <ledger-file-outside-repo> --out runs\blind-visual\<new-id>
```

5. Whatever happens is reported. Then set the flag back to False in a new commit unless further sessions are authorized.

The authorization file must name the commit that sets the flag, so a commit message or file cannot pre-approve itself.

### Notes from the offline rehearsal (2026-12-24, mock server only; nothing here authorizes a call)

* **One ledger for every attempt.** The first run creates the ledger file. A second attempt and the study must name the *same* file: a
  new one would start again at $0.106019 and forget what the first attempt spent. The gate remembers the ledger and its newest entry in two
  notes, `react-live-ledger.json` beside the credential file and `.react-live-ledger.json` in your home folder. It refuses another ledger, a
  missing one, an older copy, and a ledger with earlier charges when both notes are gone. Keep the ledger and both notes when you delete the key.
* **What local files cannot detect.** If the ledger and both notes are all deleted, or all put back to the same older state, or if you use
  another computer or user account, the gate sees a first run and the earlier spending is forgotten. Only Anthropic's own records show it.
  So before every session the command asks for this project's total from the Console. A higher total is only accepted once you agree to count the
  difference. It relies on the number you type; see "Which Console figure to type".
* **The limits are now checked.** The gate refuses a session cap above $0.50, a cumulative cap above $1.00 and an opening balance below $0.106019.
  **This needs a decision before the study:** the protocol (D10) sets the study session's cap to the remaining balance, not $0.50, so the study
  needs its own reviewed change here. The protocol was not changed.
* **After a crash,** `ledger_matches_transcript` is False while the ledger has any open charge or the transcript has an unreadable line. Compare
  with the Console and `reconcile` the open charge before the next session.
* **Step 3 cannot be met as written.** With the flag True, tests that pin it to False fail by design, and most of
  `test_ollama_adapter.py` fails with them because the parked Track B adapter refuses to run while the flag is open. They are listed in
  `scripts/live_flag_failures.json`. See the proposal below.
* **Credit.** The pricing page now states a minimum purchase of $5. The $1 organization and workspace limits still apply.
* **Region.** A workspace set to US-only inference is billed at 1.1 times the listed price, which the ledger does not know about. Leave the
  workspace on global routing, or reconcile the difference.
* **Prices** for `claude-haiku-5-5` were unchanged on the pricing page on 2026-12-24. The owner's own check within 7 days is still required.

### Proposal for the owner: M1 step by step on Windows

**A proposal only. It is not decided and approves nothing. M1 is still deferred (issue #42) until the owner gives a fresh approval.** Once
approved, these steps replace the numbered ones above. Do them in this order. Money can only be spent in step 8.

**Who does what.** The owner does every step. The *reviewer* is someone other than whoever made the change: a second person, or a separate agent
session that did not write it. The reviewer comments "approved" with the full commit number on the draft PR. The owner still decides.

**1. Record the decision.** Add this to `PROJECT.md`, in a normal reviewed PR, and merge it to `main`. It changes the rule that CI must be
green on the commit with the live flag:

> On YYYY-MM-DD, I authorize one M1 smoke test (1 episode, at most 30 calls, at most $0.50, $1.00 in total including earlier spending). For the
> commit that sets `LIVE_CALLS_PERMITTED = True`, I accept red CI on these conditions: its parent is a `main` commit with green CI on Ubuntu,
> Windows and macOS; the commit changes only that one line; every failing test is listed in `scripts/live_flag_failures.json`; a reviewer has
> approved that exact commit; and its branch is never merged.

A second, separate decision is also needed before any live run. It may go in the same PR; accepting one does not accept the other:

> On YYYY-MM-DD, I accept rule 18 (stop calling the AI when the game itself breaks) in `docs/BLIND_PLAY_PROTOCOL_V1_CANDIDATE.md` at commit
> `<merged main commit>`. Nothing else changes; this authorizes no run or spending.

**2. Get a clean copy** (PowerShell; stay in this window for all steps). Check on GitHub that the newest `main` commit has three green checks.

```powershell
cd $env:USERPROFILE
git clone https://github.com/ManpreetS2/R.E.A.C.T react-m1
cd react-m1
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev,analysis,blindplay]"
.\.venv\Scripts\python.exe -m playwright install chromium
```

**3. Check the failure list on this PC, before any key exists.** This opens the flag in memory only, blocks the internet for the tests, and takes
10 to 30 minutes:

```powershell
.\.venv\Scripts\python.exe scripts\check_live_flag_tests.py
```

The list was measured this way on 2026-12-24 on GitHub's Ubuntu, Windows and macOS machines: 32 tests fail on every system, one more on
Windows and macOS, and one more on Windows only, so **34 on this PC**. The last line must start with `OK`. If it says `STOP`, do not go on: the list needs a reviewed correction on `main` first, then start again at 2.

**4. Make the one-line commit.** The branch is never merged; `main` always stays at `False`.

```powershell
git switch -c live/smoke-1
.\.venv\Scripts\python.exe -c "from pathlib import Path; p = Path('src/rewardbench/blindplay/model_gateway.py'); b = p.read_bytes(); assert b.count(b'\nLIVE_CALLS_PERMITTED = False') == 1; p.write_bytes(b.replace(b'\nLIVE_CALLS_PERMITTED = False', b'\nLIVE_CALLS_PERMITTED = True'))"
git --no-pager diff
git commit -am "Open the live flag for the M1 smoke test (never merge)"
git push -u origin live/smoke-1
git rev-parse HEAD
```

The diff must show one line removed and one added. Open a **draft** PR titled "NEVER MERGE". The last command prints the commit number.

**5. Review.** The reviewer checks that the PR changes only that line, that the parent is the green `main` commit, and that every test CI reports
as failing is in `scripts/live_flag_failures.json`. **One failing test that is not in that file, on any system, stops the attempt.** CI skips
its later steps after a failure; they were green on the parent.

**6. Set up billing and the key** as in "Configuring API billing" above: workspace `react-smoke`, used by this project only.

**7. Write the authorization,** outside the repository:

```powershell
.\.venv\Scripts\python.exe -m rewardbench.blindplay.live_session template | Out-File -Encoding ascii "$env:USERPROFILE\.react-secrets\authorization.json"
notepad "$env:USERPROFILE\.react-secrets\authorization.json"
(Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
```

Replace the five `OWNER_` values: your name; the time now (the last command prints it); an expiry at most 7 days later; the time you checked the
[prices](https://platform.claude.com/docs/en/about-claude/pricing); and the commit number the reviewer approved. Change nothing else: the opening
balance stays `0.106019`.

**8. Run the session.** `git rev-parse HEAD` must print the approved commit number, and `git status --short` must print nothing.

```powershell
git switch live/smoke-1
git rev-parse HEAD
git status --short
.\.venv\Scripts\python.exe -m rewardbench.blindplay.live_session run --authorization "$env:USERPROFILE\.react-secrets\authorization.json" --credential "$env:USERPROFILE\.react-secrets\anthropic-smoke.key" --ledger "$env:USERPROFILE\.react-secrets\live-ledger.jsonl" --out runs\blind-visual\smoke-1
```

First it checks, before any question and for free, that the player's sandbox and the game's browser start, that Python can recognise Anthropic's server, that `--out` is unused, that no other key is visible to the
player's sandbox, and that this authorization was not used before. Then it asks for the Console total (next section), then for the exact sentence it
shows. After that sentence one free request checks the key. A key that does not work ends in `REFUSED` and uses nothing up. Then the approval is used up, before the first paid call: the ledger records it, and so does a small file in your home folder,
`.react-live-approval-<time>.used`. Keep that file. If either cannot be written, nothing starts. To stop halfway, press Ctrl+C once.

How it ends (rehearsed on 2026-12-26 with a fake AI on the same computer, no money):

| What you see | What it means |
| --- | --- |
| `REFUSED: ...` | It did not start and called nothing. Correct what the line says and run step 8 again |
| `"stop_reason": "session_over"` or `"model_call_limit"` | A complete attempt |
| `"provider_rejected_401"` | Anthropic refused the key after the free check had passed. Check it in the Console |
| `"charge_above_reservation"` | Anthropic reported more than the program had calculated as the most possible. Report it before any other run |
| `"model_mismatch"` | Another model answered. The most that call could have cost at Haiku 5.5 prices is booked. Check the real cost in the Console before anything else |
| `"provider_rejected_402"` | No credit left on the account |
| `"consecutive_provider_errors"` | Three failures in a row: a rate limit, an overload, or broken or missing answers |
| `"budget_exhausted_session"` or `"budget_exhausted_cumulative"` | The next call could have passed $0.50, or $1.00 in total, so it was not made |
| `"game_failure"` | The game broke, not the AI (rule 18) |
| Any other `stop_reason` | A safety limit or check ended it. Report it as it is |
| `STOPPED: ...` | The session broke off, for example by Ctrl+C. It says how much counts. A charge that is still `OPEN` counts at its worst case. The approval is used, even if it says nothing was spent |

**Starting again.** Everything except `REFUSED` used up this attempt. The protocol (section 8) allows at most two smoke attempts. The second
needs a recorded technical defect, a reviewed fix and its own approval. So do step 9 and report what happened. For a second attempt do steps 1 to 8
again with `smoke-2` instead of `smoke-1` and a new authorization file, but **the same ledger file**. The command refuses a used authorization or output
name.

**9. Close down, whatever happened.** Delete the key in the Console, then:

```powershell
Remove-Item "$env:USERPROFILE\.react-secrets\anthropic-smoke.key"
git switch main
```

Close the draft PR without merging. Keep the ledger, both notes and `runs\`. A day later, compare the Console with the ledger and correct any
difference with `reconcile`. Report the result, good or bad.

### The same steps on a Mac

**Not decided. The protocol fixes Windows for the smoke test, the baselines and the study (section 3, D6). These steps may only be used after the
owner has made this decision, dated, in `PROJECT.md`.** Until exactly this text, with a real date, is committed there and the live branch is
made from that commit, `run` refuses on a Mac before any question and without using the approval. Proposed wording:

> On YYYY-MM-DD, I change the platform for the M1 smoke test only: it may run on my Mac instead of the Windows PC (D6, protocol section 3). It
> counts as one of the at most two attempts, and its cost counts toward the same $1.00. It stays excluded from all study results. The baselines
> and the study stay on the Windows PC, and this change does not require recording the baselines again. If the Mac attempt passes, I may still
> approve the second attempt on the Windows PC to check the Windows path, although no defect was fixed first (section 8). Everything else in my
> M1 authorization stays the same.

**What a Mac run shows:** the real API accepts our requests and key, the answers are understood, the game moves, and the ledger agrees with the
Console. That code is the same on both systems. **What it does not show:** the Windows sandbox, key-file check, certificates and pictures with a
real call. Screenshots differ slightly between the systems, so token counts and play are not comparable with Windows. Without the
sentence about a second attempt, a passed Mac run would leave no allowed way to try Windows before the study.

Do steps 1 to 9 above, in the same order and with the same rules, with these commands in Terminal. Keep the Mac plugged in and the lid open.

**2. Get a clean copy.** `python3.11 --version` must answer. If not, install Python 3.11 from [python.org](https://www.python.org/downloads/macos/)
and double-click `Install Certificates.command` in the folder `Python 3.11` in Applications. Python from uv or pyenv may not work in the sandbox.

```bash
cd ~
git clone https://github.com/ManpreetS2/R.E.A.C.T react-m1
cd react-m1
python3.11 -m venv .venv
.venv/bin/python -m pip install -e ".[dev,analysis,blindplay]"
.venv/bin/python -m playwright install chromium
```

**3. Check the failure list.** `caffeinate -i` keeps the Mac awake. The last line must start with `OK`; on a Mac **33** tests are listed.

```bash
caffeinate -i .venv/bin/python scripts/check_live_flag_tests.py
```

**4. Make the one-line commit.**

```bash
git switch -c live/smoke-1
.venv/bin/python -c "from pathlib import Path; p = Path('src/rewardbench/blindplay/model_gateway.py'); b = p.read_bytes(); assert b.count(b'\nLIVE_CALLS_PERMITTED = False') == 1; p.write_bytes(b.replace(b'\nLIVE_CALLS_PERMITTED = False', b'\nLIVE_CALLS_PERMITTED = True'))"
git --no-pager diff
git commit -am "Open the live flag for the M1 smoke test (never merge)"
git push -u origin live/smoke-1
git rev-parse HEAD
```

**6. Store the key.** Billing and the workspace are the same as on Windows. The key stays invisible while you paste it; then press Enter.

<!-- mac-key-steps -->
```bash
(umask 077; mkdir -p ~/.react-secrets; chmod 700 ~/.react-secrets)
(umask 077; printf 'Paste the key, then press Enter: '; read -rs key; printf '%s' "$key" > ~/.react-secrets/anthropic-smoke.key; chmod 600 ~/.react-secrets/anthropic-smoke.key; printf '\n'; ls -l ~/.react-secrets/anthropic-smoke.key)
```

The last line must start with `-rw-------`. If the key file is already there, run only `chmod 700 ~/.react-secrets` and
`chmod 600 ~/.react-secrets/anthropic-smoke.key`.

**7. Write the authorization.** Use `nano`, not TextEdit, which changes the quotation marks. Save with Ctrl+O and Enter, leave with Ctrl+X.

```bash
.venv/bin/python -m rewardbench.blindplay.live_session template > ~/.react-secrets/authorization.json
date -u +%Y-%m-%dT%H:%M:%SZ
nano ~/.react-secrets/authorization.json
```

**8. Run the session.**

```bash
git switch live/smoke-1
git rev-parse HEAD
git status --short
caffeinate -i .venv/bin/python -m rewardbench.blindplay.live_session run --authorization ~/.react-secrets/authorization.json --credential ~/.react-secrets/anthropic-smoke.key --ledger ~/.react-secrets/live-ledger.jsonl --out runs/blind-visual/smoke-1
```

**9. Close down.** Delete the key in the Console, then:

```bash
rm ~/.react-secrets/anthropic-smoke.key
git switch main
```

**One ledger, two computers.** The Mac's ledger and used-approval files are not on the Windows PC, so the PC cannot know what the Mac spent. A new
ledger there starts at `$0.106019`. At its Console question type the real total and count the difference. The Console page can lag by a day, so
wait a day after the Mac run, and compare with the Mac's ledger. Never use one approval on both computers.

### Which Console figure to type

On first use the command shows `$0.106019` counted (the earlier OpenAI spending) and `$0.893981` left of `$1.00`, the same figure as issue #42.
Then it asks for what this project has spent at Anthropic:

1. Open the Console's [Cost page](https://platform.claude.com/spending/cost).
2. Choose the workspace **`react-smoke`**, not "All workspaces". The same Console account may pay for other projects; leave those out.
3. Look at every month since the workspace was made, and add the totals up. A new workspace is `0`.
4. If this project ever used another workspace, add only this project's part of it.

The page can lag, by a day for costs, so after a recent session it may show too little. That is safe: the ledger's own figure keeps counting.

| You type | What happens |
| --- | --- |
| The ledger's figure, less, or under a cent more | It goes on. Nothing is added |
| A cent or more above it | It shows the difference and asks you to type `COUNT $...`. Then the difference counts toward the $1.00 and the session can start |
| An amount that would pass $1.00 in total | Refused. Nothing is recorded |
| **Another project's amount, by mistake** | Press Enter at the `COUNT` question: nothing is recorded, start again. If you already counted it, this project only has less left; take it back with `reconcile`, amount `0` |

### Correcting a charge: `reconcile`

It sends nothing and needs no key. It works with the flag `False`. List the charges first:

```powershell
.\.venv\Scripts\python.exe -m rewardbench.blindplay.live_session reconcile --ledger "$env:USERPROFILE\.react-secrets\live-ledger.jsonl"
```

```text
Counted in total: $0.119719, of which $0.106019 is the opening balance.
3f9c0a71be5d42e86a10c7d4  OPEN     $0.0105 (worst case)  session smoke-1, call 7
b81e6d20f4a94c7795d3e02c  settled  $0.0032  session smoke-1, call 6
```

`OPEN` means the session stopped before the real cost was known, so the worst case counts. Example: the Console shows $0.0044 for the workspace.
The settled charge is $0.0032, so the open one really cost $0.0012:

```powershell
.\.venv\Scripts\python.exe -m rewardbench.blindplay.live_session reconcile --ledger "$env:USERPROFILE\.react-secrets\live-ledger.jsonl" --charge 3f9c0a71be5d42e86a10c7d4 --amount 0.0012 --note "Console Cost page, react-smoke"
```

It asks you to type `SET 3f9c0a71be5d42e86a10c7d4 TO $0.0012`. The old entry stays in the ledger's history. If the Console shows only whole cents,
round up.

## The one study session (M5)

**Closed. Nothing here approves the study.** A smoke-test file keeps its limits (1 episode, 30 calls, $0.50). The study has its own file format
and also needs all of this, or `run` refuses before it reads the key:

* The file names the study and has exactly 10 episodes and 150 calls.
* Windows. The Mac decision does not count here.
* `PROJECT.md` at the authorized commit holds the decision below with a real date, and the pre-registration names the study's configuration hash
  and the smoke test's configuration hash and commit.
* The pre-registration also names the study's code, in the line `| Code of the study (git commit) | ... |` that the pre-registration tool prints. Copy
  that commit into `preregistered_commit`. Between it and the authorized commit only `PROJECT.md` and the one line `LIVE_CALLS_PERMITTED = False`
  may differ. If git cannot compare them, `run` refuses.
* The authorized commit is the flag commit of step 4 above: its one parent is a commit of `main`, it changes only that line, and nothing is merged into its
  branch. The pre-registered commit must be an earlier commit of `main`. `run` reads the history from `origin/main` as this computer last fetched it, so
  the normal, complete `git clone` of step 2 is needed. A clone made with `--depth`, one with a changed history, or one without `origin/main` is refused.
* After the commit of `main` that added the pre-registration, `PROJECT.md` may only gain the dated study decision below, up to the newest `main` this
  computer knows. Any other change, also a withdrawal or a second record, makes `run` refuse. So write every other decision, such as the one about the flag commit's red CI, before the record or together with
  it. If something has to change later, pre-register again from the new commit.
* If the decision is added after the record, paste **only its paragraph**, with an empty line before and after it: no heading and no other words. Even a
  heading counts as a change.
* Before the first question, `run` prints this computer's runtime image, OS build and browser, under the record's own names. Compare them with the
  record and stop with Ctrl+C if one differs. The code does not compare them for you and does not refuse another browser.
* `--smoke-session` points to the smoke test's own records. They must be intact, from the real provider and from the commit named in the file, and
  a tool call must have moved the game. The configuration is compared field by field: only episodes, calls and the session cap may differ.
  These checks protect against mistakes, such as the wrong folder. They cannot detect someone who edits the records on purpose and makes the hashes
  right again. Whether the smoke test *passed*, which includes comparing its cost with the Console, is something the code cannot check: your dated
  decision below states it.
* The same ledger holds that smoke test and has no open charge. The session cap is exactly what is left of the $1.00. If you count more money at
  the Console question, the cap is wrong and `run` stops, unused: pre-register and authorize the new figure.

**There is one study, and its first model call uses it up.** Before that call is sent, the ledger reserves its worst cost on disk. From that entry
on, every later start is refused for good, also after a crash, a rejected first call (401, 429) or with a new approval, and so is a new smoke
test. There is no resume. A file in your home folder (`.react-live-study.used`) repeats this, so an older copy of the ledger cannot forget it.

**A start that breaks before its first call does not use the study up,** because no answer of the model can exist yet. Examples: the sandbox or the
game does not start, you press Ctrl+C, or a file cannot be written. The ledger, whose entries are chained by hashes, must prove that no call was reserved.

| When it stops | Study | Approval file |
| --- | --- | --- |
| Before "this approval is used" is recorded, for example a refused key or a wrong sentence | unused | can still be used |
| After that, before the first reserved call | unused, and the start is recorded in the ledger | **spent: write a new one**, and give `--out` a new name |
| After the first reserved call | **used for good** | spent |

Every start is listed by `reconcile --ledger FILE`, with the reason if one could be recorded, and belongs in the study's report. The report tool does
not add it: a person copies it from there. Only one start can run at a time. If the message says that the ledger cannot be read, nothing can start
until it can.

Proposed wording for `PROJECT.md`:

> On YYYY-MM-DD, I approve the one study session of blind-play protocol P1 v1 (M5): one session on the Windows PC, 10 episodes, at most 150
> model calls, and a session cap equal to what is left of the $1.00 cumulative cap. The smoke test passed, including my check of its cost in
> the Console, and the pre-registration record of section 14 is in this file. The study is used up when its first model call is reserved in
> the ledger. If it ends early after that, it is reported as it is, and it is not repeated or resumed. A start that breaks before that has
> seen no answer of the model. It is reported too, and may be started again with a new approval file.

**Steps 2 to 5 for the study** are the same, with three differences. In step 2, make a new clone (`react-study`) after the record and the decision are on
`main`; do not use `--depth`. In step 4, name the branch `live/study-1`. In step 5, the reviewer also confirms on GitHub that the commit that added the
record is on `main`, names it in the approval, and reads what `PROJECT.md` gained after it. The code finds that commit by itself but cannot know whether this
computer's `origin/main` is really GitHub's. Until the study is over, `main` changes only through pull requests, never by
a direct push. Right before `run`, fetch the newest `main`, so that a withdrawal made in the meantime is seen:

```powershell
git fetch origin
```

This prints the file to review and fill in, with the hashes and the exact cap. It sends nothing:

```powershell
.\.venv\Scripts\python.exe -m rewardbench.blindplay.live_session template --study --smoke-session SMOKE_FOLDER --ledger "$env:USERPROFILE\.react-secrets\live-ledger.jsonl"
```

`run` is the smoke test's command plus `--smoke-session SMOKE_FOLDER`. Its sentence is `START THE ONLY STUDY SESSION AND SPEND UP TO … USD ON claude-haiku-5-5`.

### Will 150 calls fit?

Simulated on 2026-12-27 with a mock server, the real gateway and the strict reservation. The smoke test is assumed to have cost $0.03, so the cap is $0.863981.
"Likely" assumes about 3 bytes per token and 1,196 tokens per picture. "Pessimistic" bills the protocol's estimate and the full 2,048 output tokens every time.
"Every call at its reservation" bills the strict upper bound each time, which should not happen; its
stops below 80 calls come from the 90,000-token check on what the provider reports.

| Each reply | Likely | Pessimistic | Every call at its reservation |
| --- | --- | --- | --- |
| 1 action, no text | 150 calls, $0.29 | 150 calls, $0.46 | money ends it at call 103 |
| 1 action, 300 characters | 150 calls, $0.42 | 150 calls, $0.62 | money ends it at call 85 |
| 1 action, 1,000 characters | context limit after 123 calls, $0.49 | money ends it at call 118, $0.67 | 53 calls |
| 2 actions, 300 characters | 150 calls, $0.60 | money ends it at call 135, $0.68 | 61 calls |
| 4 actions, 300 characters | context limit after 103 calls, $0.48 | the same, $0.60 | 36 calls |
| 8 actions, 300 characters | context limit after 57 calls, $0.27 | the same, $0.33 | 21 calls |

* The highest reservation is $0.14 for one action and 300 characters, and up to $0.26 with more. It jumps from about $0.02 when a request passes 100,000 bytes, because the
  strict count then assumes the higher price. So up to that much of the money can stay unused at the end.
* Requests stay under 2 MB (limit 20 MB). At most about 510 game requests were used (limit 1,000), so that limit should not matter.
* No limit was changed, and none may be: see below.

### Estimate from the real smoke test (M1, 2026-12-26)

**An estimate from one unfinished flight, not a result.** M1 made 30 calls with 51 actions, 1,165 frames, 335,002 input and 5,916 output tokens for
$0.0364582. $0.8575228 is left, so that would be the study's session cap. The owner read "About 4 cents" in the Console on 2026-12-27, which fits the ledger.

| Question | Estimate |
| --- | --- |
| What stops the study first | **The 150 calls.** At M1's pace that is about 5,800 frames in all |
| Flights finished, of 10 | **About 3 (2 to 4).** The baselines crashed after 1,283 to 1,968 frames, which is 33 to 51 calls at M1's 39 frames per call. If the model stays in the air longer, fewer |
| Calls needed for all 10 | About 330 to 510 |
| Cost of 150 calls | **About $0.55** (M1's input grew by about 410 tokens per call). The simulation repeats M1's first 30 calls within 3% |
| Money limit | Not reached, but close: the last call reserves about $0.20 on top of the $0.54 already spent |
| Context limit (90,000 estimated) | Second closest: 59,000 to 85,000 at call 150 with 100 to 400 characters of text per reply. With 500 it ends the study at call 143, with 800 at call 110 |
| Game requests | About 250 of 1,000 |

**Consequence.** The study will most likely be reported as cut short, for example "x landings / 3 finished flights, 10 planned". Protocol section 8 forbids
changing the prompt, keys, effort, thinking or budgets because of how the model played, so this is not a reason to change them. The owner can run
the study as accepted, or not run it. Raising a limit now would be a change of the protocol after seeing the model play.

## Scripted baselines and `--max-requests` (Mission 018)

The non-AI baselines are recorded through the same host before any smoke test and use no API or credential. Since Mission 018, `python -m rewardbench.blindplay.host` accepts `--max-requests` (default unchanged, 20,000), and `python -m rewardbench.blindplay.baselines plan --keyset keyset.v2 --out-root <path that does not exist>` prints 14 commands: `matched-1000` (`--max-requests 1000`, the budget-matched control that equals the gateway's 1,000-request limit) and `diagnostic-20000` (`--max-requests 20000`, an extended diagnostic, not budget-matched). `--max-requests` and the condition labels are part of the plan hash (`bb527a18a5ad88e82769ee800d97b2bfe8c9de73d856be688024e0286d6922dd` at `e44d149`). A scripted run that the limit ends early is reported as `CENSORED_BY_REQUEST_LIMIT`. When the same limit is reached in an AI session, the gateway ends it with stop reason `game_request_limit`. Details: candidate protocol §9 and §10 rule 17; procedure: `docs/BASELINE_EXECUTION_CARD.md`. Nothing has been recorded.

## Remaining limitations

* **The real endpoint is untested**, as above.
* **Authorization files are not signed.** Anyone able to write files as your user could write one. The terminal confirmation is what stands in the way of unattended use, and a person typing it is taking responsibility for what they typed.
* **The Windows permission check** (Mission 016 made it SID-based; Mission 018 made it a fail-closed allowlist of your SID, SYSTEM, Administrators and OWNER RIGHTS) does not expand group membership and has a small window between checking the file and reading it (a changed file is refused, see the tests). It is tested on real files, never on a real key.
* **Everything in `docs/OFFLINE_AI_GATEWAY.md`'s limitations still applies**, including that a provider reporting more input than the estimate could slightly exceed a cap. The Console spend limits are the independent backstop.

## Owner decisions

1. **Thinking:** option A, `disabled` (recommended), accepting the trade-off above, or fund the work for B, C or D.
2. **Effort:** confirm `low`, knowing it can make the model stop early.
3. **Status of the pilot:** an excluded technical smoke test (recommended) or a pre-registered session. If a smoke test, amend P1's ordering, which puts baselines and pre-registration first.
4. **`keyset.v2`** and **protocol P1** with amendments §13 and §14.
5. **Provider, model, platform, episode and call limits, caps.** All provisional until you confirm them, including counting OpenAI's $0.106019 toward the $1.00.
6. **Billing:** open the Console account, credits and limits above. You choose the amount.
7. **Transport:** accept the standard-library transport, or ask for the SDK.
8. **The flag:** when, and in which reviewed commit, it may be set to True.
9. **Off-machine backup** of raw data, still open since Mission 012.
