# M1: smoke test result

> **Technical smoke test; not a study session; not pre-registered; excluded from all study analyses; reported in full.**
> One session, one unfinished flight. It says whether the connection works. It supports no statement about what the model is capable of.

**M1 is earned (10 points): the owner decided so on 2026-12-27**, answering "Mark it complete" in the project chat. That covers the milestone only. It approves
nothing about the study.

The figures come from the program's output on the owner's Windows PC, as reported by the owner's side. The raw records stay there and are not in this repository.

| Fact | Value |
| --- | --- |
| Session | `smoke-1`, evening of 2026-12-26 (Pacific time), Windows |
| Commit | `b866c66d94e572ab46e681154e08094dcd9e6fff` |
| Model settings | `claude-haiku-5-5`, effort `low`, thinking `disabled`, `keyset.v2` |
| Ended by | `model_call_limit`: all 30 allowed calls were used |
| Flight | Episode 1, **unfinished**: 1,165 of 8,000 frames. No outcome: neither a landing nor a crash |
| Tool calls | 51 requested, 51 executed, 0 rejected; 52 screenshots |
| Replies without a tool call | 5 (calls 9, 21, 23, 25, 30). The model wrote a status report and said it would stop |
| Provider errors | 0 |
| Tokens | 335,002 input, 5,916 output |
| Cost by the ledger | $0.0364582. Counted in total: $0.1424772 of $1.00. No open charge |
| Replay | Reproduced; all integrity checks passed |
| `config_sha256` | `431153037d2dc0a09ec51c7051eb97f20a6c0afd8f2b195e9a0ce342067fe8e4` |
| `tools_sha256` | `5b8cc302404ebc02a11ea01c80aa64ad774f503911c4e08c256223dcafe8c960` |
| Transcript tip | `fea29be70b327bce1abea334777113b887f1205ab2f29b462bd1dcc33a3f274b` |

The code on `main` computes the same `config_sha256` and `tools_sha256` for the approved configuration.

## The pass criteria of protocol section 8

| Criterion | State |
| --- | --- |
| (a) A valid tool call from a real screenshot | Met: 51 executed, none rejected |
| (b) The game advances | Met: 1,165 frames |
| (c) The ledger agrees with the Console | Met, as far as the reading goes: on 2026-12-27 the owner read **"About 4 cents"** for the `react-smoke` key in the Console. The ledger has $0.0364582, which rounds to 4 cents. This is an approximate reading by a person, not an exact match. On the evening of the test the Console still showed $0 |

## Was there a technical defect?

None is visible in the reported facts. A defect is behaviour that contradicts the protocol, a provider rejection or a parse error (section 8). No
rejection or parse error was reported. The rest is foreseen by the protocol:

* The 30-call limit ended the session before the flight ended (sections 2 and 8: reported as a session cut short).
* A reply without a tool call gets the fixed text `Use a tool to continue.`, counts as a call, and ends a session only after 10 in a row (sections 7 and 10).

So nothing may be changed because of this test. How the model played, how often it wrote instead of acting and how many calls it used are not reasons to
change the prompt, keys, effort, thinking or budgets. The Console reading gives no reason to correct the ledger. If an exact figure ever differs from it, this has
to be looked at again.

The live flag was True only in the reviewed commit above. Its pull request (#92) was closed without merging, and `LIVE_CALLS_PERMITTED` is `False` on `main`.

**One fault outside the session:** the video tool saved numbered pictures instead of a video, because `imageio` and `imageio-ffmpeg` were not installed, and
did not say so clearly. It now says `NOT A VIDEO` with the install command, and `--require-video` refuses at the start. The evidence was not affected.
