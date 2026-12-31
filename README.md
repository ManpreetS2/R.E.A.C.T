# R.E.A.C.T.

**Reward-Enhanced Adaptive Controller Testing**

| | |
| --- | --- |
| Project | **R.E.A.C.T.** (internal Python package `rewardbench`) |
| Version | 1.0.0. Published versions are on the [releases page](https://github.com/ManpreetS2/R.E.A.C.T/releases) |
| Status | Research prototype with one finished pre-registered study. See [the changelog](CHANGELOG.md) and [the release notes](docs/RELEASE_NOTES_V1.0.0.md) |
| Validated LLM rankings | **None published** |
| Repository | https://github.com/ManpreetS2/R.E.A.C.T |

New here? [Read it in plain English](docs/EXPLAINED.md). The canonical plan is [PROJECT.md](PROJECT.md); coding agents start from [AGENTS.md](AGENTS.md) and [CLAUDE.md](CLAUDE.md).

## What it is

A test bench for one question, with the software to run it, record it and check it. The game is ApolloLander, a moon-landing game by Seb Lee-Delisle (MIT).
Every session is recorded, so anyone who has the record can replay it.

## The original question

Told only "Land the rocket", can an AI land the original ApolloLander by trying, looking at the screen and trying again, using only genuine screenshots and bounded keyboard actions? It gets no
game variables and no hand-written flight controller. Nothing in this repository answers that question: the one pre-registered study did not finish a flight (below).

## What the software does

* Runs the authentic upstream game in Chromium and gives the player only screenshots, simple counters and a fixed set of keys.
* Runs the player inside an operating-system boundary, so it cannot read the game's code or the referee.
* Lets a model play through a gateway that enforces call, token and money limits and keeps a ledger. Live blind-play calls are switched off: `LIVE_CALLS_PERMITTED` is `False`. (The older controller-tuning track has its own paid-call command, which needs a key and an explicit authorization flag.)
* Records every session, and replays it in a fresh browser to check that every screenshot comes out identical.
* Reports the results next to 14 scripted baselines that never look at the screen, and can film a session from its replayed record.
* Also holds an older, separate track: an AI editing the numbers of a hand-written autopilot ([below](#the-earlier-controller-tuning-track)).

## How screenshot, model and keyboard fit together

1. The host gives the player the fixed text "Land the rocket." and two tools: `observe` (take a screenshot) and `act` (hold some keys for a number of frames, at most 120).
2. The model gets a PNG screenshot and simple counters back. It can reply with text and tool calls; a reply without a valid tool call is answered with the fixed reminder "Use a tool to continue."
3. The host checks every tool call against the contract, forwards only valid ones to the game, and runs the game for those frames.
4. The referee watches the game from outside and decides each flight's outcome (landing, crash or unfinished). A statement by the model never counts.

## Why the privileged referee is separate from the AI

The referee reads the game's internal state, such as exact position, speed and angle. The player never gets that data. It gets the picture a person would see,
including the fuel, altitude and speed figures the game draws on its screen, plus simple counters: flight number, frames used, frame limit, and whether the flight or session has ended. So the referee runs outside the player's boundary, the host re-validates
every line the player sends, and the player gets only screenshots and those counters. The AI cannot mark its own work and cannot peek. This isolation exists on **Windows** (AppContainer)
and **macOS** (Seatbelt); on **Linux** the isolated runtime refuses to start. The study ran on Windows. Details: [docs/ISOLATED_PLAYER_RUNTIME.md](docs/ISOLATED_PLAYER_RUNTIME.md).

## Official and exploratory evidence

* **Official:** the 14 scripted baselines (2026-12-18) and the one pre-registered study (2026-12-30). Rules, limits and counting were fixed and recorded before the first model call.
* **Technical test:** one short Haiku flight on 2026-12-26 to check the connection ([M1](docs/M1_SMOKE_TEST_RESULT.md)). Excluded from all results.
* **Exploratory:** every other blind-play flight with a model, including the Opus flights below. Not pre-registered, not study data, not comparable with the study. Local open models also flew exploratory flights; none landed.

## The Haiku study

Claude Haiku 5.5 (effort low, thinking disabled) had one session of up to ten flights on one fixed start. **No flight was completed.** In flight 1, at 1,755 of 8,000 frames, the model wrote that it would
make no more tool calls. After 10 replies in a row without a tool call, a rule fixed beforehand ended the session. Flights 2 to 10 never started. The replay reproduced all 103 screenshots.
This says that this configuration did not finish a flight under these rules. It does not say what it would have done if it had kept playing. Full result: [docs/V1_STUDY_RESULT.md](docs/V1_STUDY_RESULT.md).

## What Opus 5.6 demonstrated

> **Exploratory. Not pre-registered, not study data, not comparable with the study.**

![The game's screen after the first exploratory landing: YOU DID IT! PERFECT LANDING 200 POINTS](docs/assets/v1-study/exploratory-landing.png)

*Exploratory: the screen after the first Claude Opus 5.6 landing.*

After the study, Claude Opus 5.6 flew 4 flights in two sessions, and the referee scored all 4 as perfect landings. They are 3 different flights: one was a deliberate repeat of the same key presses, and
the flights of one session are not independent. The model, effort, thinking, screenshot history and limits all differed from the study, and the limits were looser. The flights were replayed with identical screenshots.
This shows that a landing happened under these exploratory conditions. See [the details and limits](docs/V1_STUDY_RESULT.md#separate-from-the-study-exploratory-flights).

## What the results do not prove

No claim of learning, superiority, generalisation or a success rate. One model per result, one fixed start, one platform, a few flights, and several settings changed at once between the Haiku study and
the Opus flights. The Opus model may know this kind of game from its training. A claim would need a new protocol and a new pre-registration. All limitations: [docs/RESULTS_AND_LIMITATIONS.md](docs/RESULTS_AND_LIMITATIONS.md).

## Install, test and reproduce offline

Python **3.11+** (3.12 recommended). Node.js is needed for the physics test and the ApolloLander physics. No API key and no network model call is needed for anything in this section.

```bash
git clone https://github.com/ManpreetS2/R.E.A.C.T
cd R.E.A.C.T
python -m venv .venv
source .venv/bin/activate   # Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev,analysis,environments,blindplay]"
python -m playwright install chromium
```

Tests:

```bash
python -m pytest tests -q
node frontend/apollolander/experiment/physics.test.js
```

The full suite takes several minutes. Without the Chromium download the browser tests are skipped, and `REACT_REQUIRE_BROWSER=1` makes that a failure. The isolation tests need Windows or macOS and are skipped on Linux.
Recorded runs: [docs/INSTALL_VERIFICATION.md](docs/INSTALL_VERIFICATION.md).

Free offline reproduction:

```bash
# Both arms of the scripted demonstration, 41 flight replays, reports and figures (use a new output folder each time)
python examples/verify_offline_v1.py --out runs/offline-v1-verification

# Record a short scripted blind-play session (no AI) and replay it in a fresh browser
python -m rewardbench.blindplay.scripted --script key-sweep --episodes 1 --episode-frame-budget 600 --out runs/blind-visual/demo-1
python -m rewardbench.blindplay.replay runs/blind-visual/demo-1

# A free web page with two simulated flights
python examples/plain_english_demo.py --out runs/plain-demo
```

More offline commands, such as the matched demonstration arms and the one-command operator, are under [Offline tools](#offline-tools) below.

## Examine the published evidence

```bash
python scripts/verify_baseline_results.py baseline-results/2026-12-18-ba902d95
```

This checks the 14 committed baseline summaries against their recorded hashes and plan. The raw runs are private, so the checks that need them are reported as skipped.

* [`docs/assets/v1-study/REPORT.md`](docs/assets/v1-study/REPORT.md) is the unchanged report of the study's session: every flight, the baselines, the cost and the sha256 of the session's files.
  The hash of the report itself is in [docs/V1_STUDY_RESULT.md](docs/V1_STUDY_RESULT.md).
* **Private, not in this repository:** the raw session records and screenshots, the raw baseline runs (4,613 files, hashed in `baseline-results/`), and the film. The owner keeps them. The published hashes let you check a copy if you are given one.
* To check a session you recorded yourself: `python scripts/check_hud_agreement.py runs/blind-visual/<id>` compares the referee's record with the screen's own figures.

## What is left: R.E.A.C.T. ERP

R.E.A.C.T. ERP (Expanded Research Program) is a separate, future program with new protocols. It has not started. Nothing here is part of it. A question for it, for example: does a model that lands under
exploratory conditions also land in a pre-registered study? The state of the v1 milestones is in [docs/COMPLETION_MILESTONES.json](docs/COMPLETION_MILESTONES.json).

## The earlier controller-tuning track

R.E.A.C.T. also asks whether an LLM revising a constrained guidance controller changes its behavior usefully in response to reward feedback. This is **in-context** adaptation, not weight training.
The 12-call Mission 010 pilot produced valid controllers but **did not demonstrate feedback-driven improvement**. See [the committed results](docs/assets/study-v2-pilot/RESULTS.md).
Do not conflate controller-parameter tuning with blind visual gameplay.

```mermaid
flowchart LR
  subgraph Dev["Development experiment"]
    CFG[YAML config] --> CLI["rewardbench.run"]
    CLI --> PRE[Preflight / mock]
    PRE --> MOD[ModelClient.propose]
    MOD --> VAL[Schema validation]
    VAL --> SIM[ApolloLander / LunarLander]
    SIM --> SQL[(SQLite)]
  end
  subgraph Eval["Sealed held-out evaluation"]
    SQL --> FRZ["rewardbench.heldout"]
    FRZ --> FREEZE[Freeze last_valid_selected]
    FREEZE --> HOSIM[Held-out starts only]
    HOSIM --> SQL
  end
  SQL --> REP["rewardbench.analysis report"]
  SQL --> FLT[.flight.json replay]
```

## What is proven vs empty

| Slot | Status |
| --- | --- |
| Offline mock numerical vs no-feedback loop | **Proven** (scripted model, real physics) |
| Research-mode development baselines (0/16 / 16/16) | **Proven** (hand-specified / scripted; not LLM) |
| Flight manifests + deterministic replay | **Proven** |
| Freeze → sealed held-out eval (no model call) | **Proven** (offline) |
| Authorized live CLI + spend gates | **Proven** with mocked HTTP |
| Real OpenAI controller-tuning pilots | **Exploratory:** v2 (Mission 010, 12 calls) and v3 (Mission 012, 18 calls) with GPT-5.4-mini; valid controllers; no measured feedback-driven gain; no cross-provider model rankings |
| Blind play: real AI connected to the game | **One technical test flight** (M1, 30 calls, 1,165 frames, unfinished: no landing, no crash). Not a study result |
| Blind play: the study (10 flights) | **Run once, 2026-12-30: no flight completed.** Flight 1 was cut short by a rule fixed beforehand; flights 2 to 10 never started ([result](docs/V1_STUDY_RESULT.md)) |
| Blind play: exploratory flights, Claude Opus 5.6 | **4 of 4 landed** (3 different flights and one deliberate repeat, not independent), checked by replay. Not pre-registered, other settings than the study |
| Independently validated model ranking | **Empty** — not claimed |

Scripted and hand-specified controllers demonstrate the pipeline. They are **not** evidence that a language model learned.

## Architecture

| Layer | Role |
| --- | --- |
| Contracts | `ModelClient`, `EnvironmentAdapter`, budgets, splits (`docs/INTERFACES.md`) |
| Runner | Revisions, episodes, resume, SQLite |
| Environments | Gymnasium LunarLander-v3 · ApolloLander (Seb Lee-Delisle, MIT) |
| Providers | OpenAI · Google Gemini · Anthropic Claude · xAI Grok (+ mock) |
| Held-out | Freeze final selected controller; score sealed starts; never `propose` |
| Analysis | Session stats, figures, markdown reports |

Controller revisions and simulated episodes are different records. Gymnasium and ApolloLander scores are never pooled.

## Experiment workflow

1. **Development** (matched seeds; numerical **or** no-feedback)  
2. **Freeze** the last valid selected controller  
3. **Held-out evaluation** on sealed starts (no model calls; scores never re-enter prompts)  
4. **Report** from SQLite · **Replay** `.flight.json` manifests  

Paired configs share simulator settings and seed lists; only feedback condition (and names/paths) differ.

See [the independent offline v1 audit](docs/OFFLINE_V1_VERIFICATION.md) for the
verified release scope, repairs, exact evidence, and remaining research limits.

## Offline tools

### One-command operator

```bash
python -m rewardbench.operate run \
  --config configs/apollolander_offline_development_nofeedback.yaml \
  --config configs/apollolander_offline_development_numerical.yaml --heldout
```

Runs development → freeze → sealed held-out → report into one directory, shows revisions, controller changes and rewards, and resumes on re-run. See `docs/OPERATING.md` (mock vs live, credentials, outputs) and `docs/REWARD_ONLY_CONTROL.md`.

### Real-model study (revised exploratory protocol v2; pilot run, no feedback effect found)

The v2 pilot (12 `gpt-5.4-mini` calls, $0.039) produced 12/12 valid guidance controllers and gentle 8/8 landings,
but no feedback-driven gain: the no-feedback arm gained most and the numerical-reward arm lost. See
`docs/assets/study-v2-pilot/RESULTS.md`.

The controlled redesign (`docs/STUDY_V3_PROTOCOL.md`) starts every arm from the same fixed failing
controller (crash-type and timeout-type), measures the gain from that shared start against matched random
search, and checks whether edits move in the direction the failure calls for. Free tools:
`python -m rewardbench.study_v3 budget`, then `python -m rewardbench.study_v3 rehearse --out runs/v3-rehearsal`
(scripted mock, about a minute) and `python -m rewardbench.study_v3 analyze --out runs/v3-rehearsal`; `seed` needs
`--config` files, as shown in the protocol. Its pilot (Mission 012, 18 calls, $0.063)
gave 17/18 valid controllers but **no evidence of feedback use** by its predeclared rule: from the crash start
every arm, including no feedback, landed 8/8 after one edit; from the timeout start no arm landed. See
`docs/assets/study-v3/PILOT_RESULTS.md`.


`docs/STUDY_V2_PROTOCOL.md`, `docs/FIRST_LLM_STUDY_BUDGET.md` and `docs/FIRST_LLM_STUDY_LAUNCH.md` define the
three-arm (no feedback / reward only / full numerical) study, its worst-case spend and the exact paid commands.
Two exploratory single calls were made under the original protocol (`docs/FIRST_LLM_STUDY_PROTOCOL.md`, see its
Deviations): the schema was echoed back, then a prompt example was copied. v2 (prompt v4) restricts the model to the
guidance law, teaches the flight mechanics and shows no copyable controller. Live execution needs the owner's
approval of provider, model and a USD ceiling. Free tools: `python -m rewardbench.study rehearse --out runs/rehearsal`
(whole design with the scripted mock), `python -m rewardbench.study baselines --out <file>` (scripted and
hand-specified controllers on the development seeds) and `python -m rewardbench.autopilot plan ...` (would the next
matched round fit the ceiling?).

### Offline demonstration (scripted mock — infrastructure)

```bash
# Matched development arms
python -m rewardbench.run \
  --config configs/apollolander_offline_development_numerical.yaml --mode mock

python -m rewardbench.run \
  --config configs/apollolander_offline_development_nofeedback.yaml --mode mock

# Engineering/demo held-out evaluation (no model calls)
python -m rewardbench.heldout \
  --database runs/apollolander_offline_numerical.sqlite \
  --source-config configs/apollolander_offline_development_numerical.yaml \
  --record-dir runs/heldout-flights/numerical

python -m rewardbench.heldout \
  --database runs/apollolander_offline_nofeedback.sqlite \
  --source-config configs/apollolander_offline_development_nofeedback.yaml \
  --record-dir runs/heldout-flights/nofeedback

# Reports
python -m rewardbench.analysis report \
  --logs runs/apollolander_offline_numerical.sqlite --out reports/offline_numerical

python -m rewardbench.analysis report \
  --logs runs/apollolander_offline_nofeedback.sqlite --out reports/offline_nofeedback
```

See `examples/heldout/README.md` and `docs/DEMO.md`.

### Launch ApolloLander locally

From the repository root:

```bash
python -m http.server 8766 --directory frontend/apollolander
```

Open http://localhost:8766/experiment/index.html and press Ctrl+C in the terminal when finished.

### Example flight replay

Tracked sample (scripted mock; verifies):

`docs/assets/v1-evidence/flights/offline_mock_development_episode.flight.json`

Run this in Python from the repository root:

```python
from rewardbench.environments import make_environment

adapter = make_environment("ApolloLander", research_mode=True)
verified = adapter.verify_flight_record(
    "docs/assets/v1-evidence/flights/offline_mock_development_episode.flight.json"
)
assert verified["matched"] is True
```

### Evidence figures (scripted offline mock)

![Numerical reward vs revision](docs/assets/v1-evidence/figures/offline_v1_matched_numerical_reward_vs_revision.png)

![No-feedback reward vs revision](docs/assets/v1-evidence/figures/offline_v1_matched_nofeedback_reward_vs_revision.png)

These plots come from real SQLite logs of the **scripted** mock model. They are pipeline evidence, not LLM success.

## Four model providers

| Provider | Typical models | Live path |
| --- | --- | --- |
| OpenAI | e.g. `gpt-5.4-mini` | Authorized CLI + preflight |
| Google | Gemini family | Same contract |
| Anthropic | Claude family | Same contract |
| xAI | Grok family | Same contract |

Pilot template (requires owner spend approval; **do not run casually**):

- `configs/apollolander_pilot_openai_gpt54mini.yaml`
- Companion: `configs/apollolander_pilot_openai_gpt54mini_nofeedback.yaml`

Cost safeguards: explicit `--i-authorize-paid-api-calls`, one new paid `propose` per invocation, `max_model_retries: 0`, software ceiling `$0.05` (**not** a vendor billing guarantee), priced-model preflight, continuation flag for revision 2.

Dry-run without a key:

```bash
python examples/providers/dry_run_first_call.py
```

## Reproducibility

| Item | Value (verified on integration tip) |
| --- | --- |
| Python | 3.12.x |
| Node | 22.x (physics tests) |
| Key packages | PyYAML, pytest, numpy, scipy, matplotlib, gymnasium, imageio |
| Install | `pip install -e ".[dev,analysis,environments]"` |
| Apollo schedule | `apollolander.starts.v1` |
| Apollo env version | `apollolander.env.v1` |
| Offline numerical config | `configs/apollolander_offline_development_numerical.yaml` |
| Offline no-feedback config | `configs/apollolander_offline_development_nofeedback.yaml` |
| Held-out CLI | `python -m rewardbench.heldout ...` |

Pin tip SHA when publishing results. Development and held-out seeds must stay disjoint; held-out scores must never appear in model prompts.

## Testing and cost safeguards

- Full suite: `pytest tests` + Node physics  
- Live mode refuses without explicit authorization  
- Missing credentials / unpriced models / budget misconfig refuse before network use  
- Invalid controllers are not flown  
- No-feedback history withholds numerical rewards from prompts while SQLite still stores them for analysis  
- Held-out tables are additive and unread by development history builders  

## Honest limitations

- The current comparison tests richer simulator feedback versus no feedback: the numerical arm also includes outcome/state metrics. It does not identify the isolated causal effect of scalar reward.
- Average reward change across different research starts alone does **not** prove improvement.  
- Compare revisions on matched development conditions, then score **frozen** final policies on sealed held-out starts.  
- Seeds `1000000–1000007` were used in engineering demos — they are **not** untouched final-evaluation evidence. See `docs/FINAL_EVALUATION_PROTOCOL.md`.  
- This repository currently publishes **no** independently validated LLM ranking.  
- Software spend caps cannot cap a vendor invoice if keys escape process control.  
- Credit economy, competition mode, and Minecraft are **out of scope** for v1.

## Documentation map

| Doc | Contents |
| --- | --- |
| `docs/EXPLAINED.md` | The project in plain English, with a free offline demo page |
| `docs/PROJECT_HANDOFF.md` | Current state in one page |
| `docs/COMPLETION_MILESTONES.json` | Scored v1 milestones and what each one needs |
| `docs/M1_SMOKE_TEST_RESULT.md` | The one AI technical test flight, reported in full |
| `CHANGELOG.md`, `docs/RELEASE_NOTES_V1.0.0.md` | What v1.0.0 contains, its limits and known issues |
| `docs/V1_STUDY_RESULT.md` | The study result, and the separate exploratory landings |
| `docs/V1_RELEASE_INTEGRATION_PLAN.md` | What happens to the open pull requests |
| `docs/RESULTS_AND_LIMITATIONS.md` | Baselines, study, the two pilots and all limitations |
| `docs/DEMO.md` | Short technical demonstration plan |
| `docs/FINAL_EVALUATION_PROTOCOL.md` | Burned vs reserved final-eval cohorts |
| `docs/PILOT_CHECKLIST.md` | First paid LLM call checklist |
| `docs/FIRST_EXPERIMENT_PROTOCOL.md` | Paired LLM study protocol (not executed) |
| `docs/INTERFACES.md` | Contracts, SQLite, live + held-out CLI |
| `docs/EXPERIMENTS.md` | Conditions and export |
| `docs/ANALYSIS.md` | Figures and sessions |
| `docs/LIMITATIONS.md` | Leakage and fairness |
| `docs/assets/v1-evidence/` | Tracked figures + sample flight |
| `PLAN.md` | Historical engineering roadmap (2026-10-24) |
| `examples/heldout/README.md` | Freeze / held-out commands |
| `docs/ZERO_COST_INFERENCE_ASSESSMENT.md` | Zero-cost inference options, incl. Google Colab Free |

## Credits

**ApolloLander was created by Seb Lee-Delisle and published under the MIT License.**  
Upstream snapshot `0da09dccbadf0d6ee6efcce1f72e9ae206d341d2`. See `frontend/apollolander/upstream/LICENSE` and `frontend/apollolander/THIRD_PARTY.md`.

## License

R.E.A.C.T. experiment code does not yet include a project-wide license. ApolloLander game files keep their MIT license.
