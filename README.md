# R.E.A.C.T.

**Reward-Enhanced Adaptive Controller Testing**

New here? [Read it in plain English](docs/EXPLAINED.md), with a free demo page you can build offline.

**Canonical research and development plan: [PROJECT.md](PROJECT.md).** Read it before planning missions; [AGENTS.md](AGENTS.md) and [CLAUDE.md](CLAUDE.md) direct coding agents to it. The full Google Docs master plan (all 421 paragraphs, including the owner's October 17 decision) has been migrated there.

**Primary research vision:** Can an AI learn to play the original ApolloLander using only genuine screenshots and bounded keyboard actions after being told "Land the rocket"? **In the one pre-registered study the AI did not land:** Claude Haiku 5.5 stopped using the controls during its first flight, and none of the ten planned flights finished. See [the study result](docs/V1_STUDY_RESULT.md). In [separate exploratory flights](docs/V1_STUDY_RESULT.md#separate-from-the-study-exploratory-flights), not pre-registered and not part of the study, Claude Opus 5.6 made 4 landings in 4 flights (one a deliberate repeat). It had the same instructions but a different model, more thinking and looser limits, so the two are not comparable. Neither result shows learning.

**Existing controller-tuning research track:** R.E.A.C.T. also asks whether an LLM revising a constrained guidance controller changes its behavior usefully in response to reward feedback. This is **in-context** adaptation, not weight training. The 12-call Mission 010 pilot produced valid controllers but **did not demonstrate feedback-driven improvement**. See [the committed results](docs/assets/study-v2-pilot/RESULTS.md). Do not conflate controller-parameter tuning with autonomous blind visual gameplay.

| | |
| --- | --- |
| Project | **R.E.A.C.T.** |
| Internal package | **`rewardbench`** |
| Status | Engineering / research **prototype** (v1) |
| Validated LLM rankings | **None published** |
| Repository | https://github.com/ManpreetS2/R.E.A.C.T |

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
| Blind play: the study (10 flights) | **Run once, 2026-12-30: no landing.** 0 of 10 flights finished; stopped by a rule fixed beforehand ([result](docs/V1_STUDY_RESULT.md)) |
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

## Quick start

Python **3.11+** (3.12 recommended) and Node.js (ApolloLander physics).

```bash
git clone https://github.com/ManpreetS2/R.E.A.C.T
cd R.E.A.C.T
python3.12 -m venv .venv
source .venv/bin/activate   # Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev,analysis,environments]"
```

### Tests

```bash
python -m pytest tests -q
node frontend/apollolander/experiment/physics.test.js
```

No API key required. The full suite takes about 5 minutes. If you run it inside a
managed or cloud shell that sets proxy or cloud-credential variables (`HTTPS_PROXY`,
`AWS_*`, `ANTHROPIC_BASE_URL`), two safety-gate tests in
`tests/blindplay/test_local_vlm.py` refuse on purpose and fail; run them in a clean
environment instead. Details: [docs/INSTALL_VERIFICATION.md](docs/INSTALL_VERIFICATION.md).

The blind-play tests drive the real game in a browser and are skipped unless the
extra is installed:

```bash
python -m pip install -e ".[dev,blindplay]"
python -m playwright install chromium
python -m pytest tests/blindplay -q
```

If the Chromium download fails, the browser tests are skipped and the run still passes. Set
`REACT_REQUIRE_BROWSER=1` to make a missing browser count as a failure.

The isolated player runtime needs Windows or macOS; on Linux it refuses to start and
those isolation tests are skipped.

Check the committed non-AI baseline results (raw runs are not in the repository, so
the checks that need them are reported as skipped):

```bash
python scripts/verify_baseline_results.py baseline-results/2026-12-18-ba902d95
```

Check that a recorded blind-play session's referee record agrees with what the game's own screen showed (replays a
temporary copy in Chromium; needs the blind-play extra; the session folder is only read). Skip this on a fresh clone:
it needs a session you have recorded yourself, and none is in the repository:

```bash
python scripts/check_hud_agreement.py runs/blind-visual/<id>
```

Repeat the entire offline demonstration twice in fresh databases, verify SQLite,
41 flight replays, and report/figure determinism:

```bash
python examples/verify_offline_v1.py --out runs/offline-v1-verification
```

Use a new output directory on each invocation; existing evidence is preserved.

### One-command operator

```bash
python -m rewardbench.operate run \
  --config configs/apollolander_offline_development_nofeedback.yaml \
  --config configs/apollolander_offline_development_numerical.yaml --heldout
```

Runs development → freeze → sealed held-out → report into one directory, shows revisions, controller changes and rewards, and resumes on re-run. See `docs/OPERATING.md` (mock vs live, credentials, outputs) and `docs/REWARD_ONLY_CONTROL.md`.

### Real-model study (revised exploratory protocol v2; pilot run, no feedback effect found)

The v2 pilot (12 `gpt-5.4-mini` calls, $0.039) produced 12/12 valid guidance controllers and gentle 8/8 landings,
but no feedback-driven improvement: the no-feedback arm improved most and the numerical-reward arm got worse. See
`docs/assets/study-v2-pilot/RESULTS.md`.

The controlled redesign (`docs/STUDY_V3_PROTOCOL.md`) starts every arm from the same fixed failing
controller (crash-type and timeout-type), measures improvement from that shared start against matched random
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
| `docs/V1_STUDY_RESULT.md` | The study result, and the separate exploratory landings |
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
