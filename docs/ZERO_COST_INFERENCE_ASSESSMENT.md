# Zero-Cost Visual AI Inference Assessment (R.E.A.C.T.)

**Status:** Supporting technical literature and feasibility assessment only (`$0`, no installation, no model downloads, no experiments executed). External provider quotas, tier rules, and program grants were retrieved from public web documentation on **2026-12-11** and must be re-verified in the provider dashboard before any future session.
**Protocol constraint:** Accepted protocol **P1 v1** (`c6506406d5686d1cabf090d4f353a038eb19d504`) and the frozen Windows-only scripted baseline authorization (PR #32 `ba902d95041d4b6fc0021fda12da030b14977e80`, the canonical Windows run SHA; `ff51bd3796fa1a938d343906d2d3644de2b9f144` is only the branch base of this PR and is not a run SHA) remain **unchanged**. Non-Anthropic models, local runtimes, or macOS platforms cannot substitute for P1 v1 (`claude-haiku-5-5` on Windows) without a separate Track B addendum.

---

## 1. Verified Hardware Baseline & R.E.A.C.T. Workload Profile

### Host hardware verified on this Mac
- **Chip:** `Apple M4` (base M4, verified via `sysctl -n machdep.cpu.brand_string`), ~**120 GB/s** unified memory bandwidth.
- **Unified Memory:** **24 GB** (`25,769,803,776` bytes verified via `sysctl -n hw.memsize`); roughly **16–18 GB** usable for weights + vision encoder + KV cache before macOS swap pressure degrades latency.
- **OS:** macOS `26.6.2` (build `25G83`). No local VLM runtime (`ollama`, `llama-server`, `mlx_vlm`, `mlx-openai-server`) is currently installed.
- **Windows PC:** Separate PC (`win32`, Windows 11 Pro `10.0.26300` verified in historical records); dedicated GPU VRAM/architecture remains **unconfirmed** and is therefore treated as unknown.

### Workload imposed by R.E.A.C.T. (`blindplay`)
- **Screenshot input:** Up to **4 concurrent `1280×720` PNG screenshots** per model call, alongside growing full text history (`max_context_tokens = 90,000`).
- **Required structured action interface:** Strict `tool_use` / OpenAI-style function calling for `observe()` and `act(keys, frames)` (`keyset.v2`, 11 keys, `1 <= frames <= 120`, exact tool-call `id`, JSON object arguments).
- **Session limits:** `150` max model calls per 10-episode study (`30` for smoke), `120 s` hard per-call timeout, `7,200 s` (2 h) wall-clock limit.

---

## 2. Category Classification: Truly Free vs Trials vs Subscriptions

| Resource Type | Cost Status | Recurring / One-Time | Caveat for R.E.A.C.T. Automated Benchmarks |
| :--- | :--- | :--- | :--- |
| **Local Open-Weight VLMs (`Ollama` / `MLX` / `llama.cpp`)** | **Genuinely $0** | Unlimited runs | Requires hardware budget fit (24 GB M4), strict tool calling, and a new Track B local addendum + adapter (`$0` electricity only). |
| **Google Gemini API Free Tier** | **Genuinely $0** (no card) | Ongoing dynamic daily quotas | **Prompts/images may be reviewed by human annotators & used to improve Google products**; strict RPM/RPD caps (~10 RPM / ~250–1,500 RPD typical depending on Flash build) throttle sustained loops. |
| **Groq Free Plan** | **Genuinely $0** (no card) | Per-model RPM/RPD/TPM | Vision requests count ~2,048 tokens/image under tight free TPM caps (~8k TPM baseline) and some models cap at **3 images/request** (incompatible with P1's 4-screenshot window). AUP forbids multi-account limit circumvention and heavy automated sweeps. |
| **Mistral La Plateforme Free Mode** | **Genuinely $0** | 1 RPS / workspace caps | Phone verification + data-retention/training terms on free tier; strict 1 RPS cap. |
| **OpenRouter `:free` models** | **Genuinely $0** | **50 RPD** (or **1,000 RPD** only after $10+ lifetime credit purchase) & **20 RPM** | Unmodified `:free` tier is 50 RPD (<150 calls needed for 1 full R.E.A.C.T. session); upstream capacity frequently emits `429` mid-run; free vision models rotate frequently. |
| **NVIDIA NIM API (`build.nvidia.com`)** | **Temporary / Sandbox Trial** | Trial (~40 RPM dynamic) | Governed by **NVIDIA API Trial Terms**: personal eval/prototyping only, not production; subject to trial availability changes. |
| **Azure for Students / GitHub Student Pack** | **Student Grant ($100/yr)** | Annual $100 credit (no card) | Requires active student verification (`.edu` / enrollment proof). Credits consume quickly on frontier vision models (Azure AI Foundry GPT-4o); subject to regional quota approval. |
| **Anthropic AI for Science / External Researcher Access; OpenAI Researcher Access** | **Competitive Research Grant** | One-time award ($1,000–$20,000, 6–12 mo) | Application-gated; External Researcher prioritizes AI alignment/safety and AI for Science prioritizes high-impact scientific research. Only Anthropic credits run P1 v1 `claude-haiku-5-5` unmodified. |
| **Google Cloud Research Credits** | **Ineligible for Undergrads/MS** | Faculty / Postdoc / PhD only | Explicitly excludes undergraduate and Master's students individually. |
| **GitHub Models** | **Discontinued** | N/A | Official GitHub Docs confirm **GitHub Models retired July 30, 2026**. |
| **Pro/Team Subscriptions (Claude Pro, ChatGPT Plus)** | **Not API Access** | Paid subscription | Web chat subscriptions **do not pay for programmatic API usage** (`PROJECT.md` §0.3 / `OFFLINE_AI_GATEWAY.md`); automating web sessions violates ToS and breaks auditability. |

---

## 3. Ranked Shortlist (Zero-Cost Visual AI Candidates)

### Tier A — Best Local Candidates on Apple Silicon M4 (24 GB)

| Rank | Model Identifier | Runtime / Ecosystem | Est. Memory (4-bit) | Est. Speed (M4 120 GB/s) | Spatial / Tool-Calling Fit & Constraints |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **1** | **`Qwen3-VL-8B-Instruct`** (`qwen3-vl:8b` / `unsloth/Qwen3-VL-8B-Instruct-GGUF` / `mlx-community/Qwen3-VL-8B-Instruct-4bit`) | `llama.cpp` (`llama-server --jinja` + `mmproj`) · `mlx-vlm` (`mlx-openai-server`) · `Ollama` | ~6.2–6.5 GB weights + ~1–2 GB `mmproj`/proj + ~2–4 GB KV (`~9–12 GB` total) | **~18–26 tok/s** decode (bandwidth bound: `120 GB/s / ~5 GB`) + multi-image prefill pause (~1–4 s per call) | Strongest small VLM for 2D/UI spatial grounding and agentic tool calling (`observe`/`act`); fits cleanly alongside Chromium + Seatbelt inside 24 GB unified memory. Requires verified Jinja OpenAI tool-call emission per chosen runtime. |
| **2** | **`Qwen2.5-VL-7B-Instruct`** (`qwen2.5vl:7b` / `ggml-org/Qwen2.5-VL-7B-Instruct-GGUF` / `mlx-community/Qwen2.5-VL-7B-Instruct-4bit`) | `llama.cpp` · `mlx-vlm` · `Ollama` | ~5.5–6.5 GB weights (`~9–13 GB` runtime total) | **~20–26 tok/s** decode | Proven native dynamic resolution and localization; mature OpenAI tool-call templates in `llama.cpp` (`--jinja`) and `Ollama`. Strong deterministic fallback if `Qwen3-VL-8B` template exhibits `tool_call` formatting issues. |
| **3** | **`Gemma 3 12B`** (`gemma3:12b` / `gemma3:12b-it-qat`) | `Ollama` · `llama.cpp` (`libmtmd`) | ~7.5–9 GB weights (`~12–16 GB` runtime total) | **~13–17 tok/s** decode | Fixed 256 soft tokens/image keeps image KV growth bounded, but tighter RAM margin next to Chromium and weaker pixel/coordinate precision & tool-calling standardization vs Qwen-VL. |
| **4** | **`Qwen3-VL-4B-Instruct`** (`qwen3-vl:4b`) / **`MiniCPM-V 8B`** (`minicpm-v`) | `Ollama` · `llama.cpp` · `mlx-vlm` | ~4.5–8.5 GB total | **~30–45 tok/s** decode | Useful fast smoke-check/latency fallback if 8B prefill approaches timeout under 4×`1280×720` screenshots; weaker multi-step reasoning reliability. |

*Larger models (`Qwen3-VL-30B/32B`, `Qwen2.5-VL-32B`, `Gemma 3 27B`, `MiniCPM-V 35B-A3B`) require ~20–26 GB before Chromium and OS overhead, creating severe swap-thrashing risk on a 24 GB M4 and are therefore **not recommended** for simultaneous browser-referee sessions.*

### Tier B — Best Legitimate Zero-Cost / Student API Candidates

| Rank | Resource | Official Endpoint / Program | Free Allowance & Restrictions |
| :--- | :--- | :--- | :--- |
| **5** | **Google Gemini Free Tier (`gemini-2.5-flash` / `gemini-2.5-flash-lite`)** | `https://ai.google.dev/gemini-api/docs/rate-limits` · `https://aistudio.google.com/rate-limit` | Free (no billing). Dynamic project-level quotas (~10 RPM / 250–1,500 RPD typical). **Free-tier prompts/screenshots may be human-reviewed & used to train Google models**; Gemini Terms forbid using outputs to train competing models; rate-limited under 150-call automated loops unless paced carefully with backoff. |
| **6** | **GitHub Student Pack → Azure for Students ($100)** | `https://education.github.com/pack` | $100/year cloud credits without credit card for verified college students (renewable annually). Supports Azure AI Foundry endpoints (e.g., GPT-4o / mini vision), subject to regional model quota approval and rapid credit draw-down if abused. |
| **7** | **Anthropic Researcher / AI for Science Grants** | `https://claude.com` (Researcher Access / AI for Science) | Application-gated ($1,000–$20,000 API credits). **Only path that could test accepted P1 v1 `claude-haiku-5-5` unmodified** at $0 out-of-pocket, but approval is selective/project-scoped. |
| **8** | **Groq Free Plan & OpenRouter `:free`** | `https://console.groq.com/docs/rate-limits` · `https://openrouter.ai/docs` | Conditional/constrained: Groq enforces tight free TPM (~8k TPM) and 3-image limits on some vision models (`qwen/qwen3.8-27b`, incompatible with P1's 4-image window); OpenRouter base free tier caps at **50 RPD** (less than 1 full 150-call R.E.A.C.T. session) without prior $10 credit purchase. |

---

## 4. Recommended Runtime Comparison on M4 24 GB (Local Engine Selection)

1. **`llama.cpp` (`llama-server --jinja -m ... --mmproj ...`)** — **Most reproducible for benchmark hygiene:** Explicit `sha256` verification of both GGUF weights and `mmproj`, explicit `--ctx-size`, explicit sampling (`temperature=0`, `seed`), strict single-in-flight control, and cleanest native Jinja OpenAI tool-call integration (`tool_calls` IDs + usage fields). Slightly slower token generation than MLX (~18–23 tok/s estimated on 8B Q4_K_M) and heavier vision prefill latency.
2. **`mlx-vlm` / `mlx-openai-server`** — **Fastest Apple Silicon throughput (~15–30% faster decode, lower buffer duplication):** Compelling for speed on base M4 120 GB/s, **but** OpenAI `tool_calls` ID compliance, multi-image message formatting, and reproducible weight/tokenizer pinning must be validated empirically before relying on it for unattended sessions.
3. **`Ollama` (`ollama.com/library/qwen3-vl`)** — **Easiest setup, weakest strict reproducibility control:** Manages GGML blobs and chat templates behind daemon defaults, making explicit digest pinning, sampling invariance, and prompt-token usage reporting harder to freeze strictly across updates.

---

## 5. Google Colab Free (not yet used by this project)

Colab's free tier can host offline checks, data analysis and, later, open-weight inference at $0. Nothing in this section has been run on Colab yet, and it authorizes no experiment.

### What it is for

| Use | Status |
| --- | --- |
| Offline tests, scripted-mock runs, replay and report checks | Runnable with the commands below; CPU runtime is enough |
| Reports from logs of your own offline runs (`python -m rewardbench.analysis report`) | Runnable; CPU runtime. The completed v3 pilot is not re-run or re-analysed (`PROJECT.md` §0.3) |
| Open-weight GPU inference inside the experiment loop | **Not possible yet:** `rewardbench.run` offers only the scripted mock and hosted paid APIs. A reviewed, loopback-only, zero-cost local provider is needed first |
| Blind-visual play (`rewardbench.blindplay`) | **Not on Colab:** its OS isolation requires Windows or macOS |
| Classical RL baseline training (for example PPO on LunarLander) | **Not run:** this repository records no training run, and the project declares no training library as a dependency. `notebooks/react_colab_classical_rl.ipynb` is an optional scaffold that defaults to a dry run (`RUN_TRAINING = False`); a dated owner-approved protocol is still required before any training run ([rules](#classical-rl-baseline-training)) |
| Apple M4 versus Colab speed and memory | Test-suite, simulator and mock-pipeline timing: allowed. Comparing model inference: **not possible yet** ([rules](#comparing-the-apple-m4-with-colab)) |

### Offline check (notebook cells)

```bash
!git clone https://github.com/ManpreetS2/R.E.A.C.T.git
%cd R.E.A.C.T
!git checkout <commit-sha>
!python --version    # 3.11 or newer
!node --version      # required by ApolloLander
!pip install -e ".[dev,analysis,environments]"
!python -m pytest tests -q
!python examples/verify_offline_v1.py --out runs/colab-offline-verification
```

Tests that need Windows or macOS isolation are expected to skip. A scripted-mock result shows the pipeline works; it says nothing about a language model.

### Resource limits

From the [Colab FAQ](https://research.google.com/colaboratory/faq.html), read 2026-12-13. Recheck it before each use.

- Free runtimes last **at most 12 hours**, and can end sooner. Idle runtimes are shut down.
- GPUs are **not guaranteed**; free access is heavily restricted and the models offered change.
- Colab does not publish its usage limits, and they vary over time.
- The VM and its disk are temporary.

### Rules

- **$0 only:** no Colab Pro, no compute units, no billing account, no paid API keys in notebooks or Colab secrets.
- **No model experiment, hosted or open-weight,** without a written, dated owner approval in `PROJECT.md` naming the model, the seeds, the call budget and the commit.
- Stay within Colab's free-tier terms: no SSH or remote desktop, no remote proxies or tunnels, no driving the VM mainly through a web UI. A model server must listen on `127.0.0.1` inside the VM and be called from notebook cells.

### Reproducibility constraints

A Colab run counts as evidence only if it records:

1. repository commit and config file hash;
2. model repository, revision SHA, weight file SHA-256 and quantization;
3. inference engine and version, sampling settings and seeds;
4. GPU name and driver (`!nvidia-smi`), Python and package versions (`!pip freeze`);
5. wall-clock time, calls, tokens, errors and any interrupted or restarted session.

Rules for comparisons:

- Run both arms of a paired comparison in the same session on the same GPU. If the session dies, mark the pair incomplete; do not splice in a later run.
- Do not expect bit-identical model output across GPUs, drivers or engine versions, and do not pool results from different GPU types without reporting it.
- Keep Colab results separate from hosted-API pilots and from macOS or Windows runs.
- Download `runs/` and `reports/` (or copy them to Drive) before the session ends, and keep their SHA-256 hashes.

### Classical RL baseline training

`PROJECT.md` §1.3 keeps PPO on LunarLander as a classical RL baseline. §1.2 rules out LLM fine-tuning and PPO weight updates for GPT, Gemini, Claude or Grok, and this section does not change that.

- Only a small non-language-model policy is trained. Never fine-tune a language model under evaluation, and never report RL training as in-context adaptation.
- Before any training run, a dated owner-approved protocol in (or linked from) `PROJECT.md` must name the environment and version, algorithm, training library and version, seeds, step budget, checkpoint schedule and commit.
- Train on development seeds only. Reserved held-out seeds need separate explicit approval.
- Sessions can end without warning: save the policy weights, optimizer state and random-generator states periodically, and record every resume. A resumed run is not the same as an uninterrupted one.

### Comparing the Apple M4 with Colab

What can be compared today is the **offline baseline**: wall-clock time of the scripted-mock pipeline and of the report build. It calls no model and uses no GPU, so it says nothing about GPU or inference speed. A model comparison waits for a reviewed, loopback-only, zero-cost open-weight provider and the owner approval above; both platforms must then use the same model revision, weight SHA-256, quantization and sampling settings.

- Use Python 3.11 or newer on both; on the M4, check `python3 --version` and call `python3.11` or newer explicitly.
- Use the same full commit SHA, clean checkout, config file and seed on both.
- Write each run to a new output directory. Never delete or reuse one, and never report a timing loaded from a checkpoint as a new measurement.
- Record the chip or GPU name, RAM, VRAM, peak memory, Python and package versions, and `cost_usd: 0` with `live_gate: false`. A record with any other value for those two is not part of this comparison.
- Report every run, not the fastest one. Show the platforms side by side and never pool them.

**Checkpoint SQLite files with the backup API.** `rewardbench` opens its database in WAL mode, so copying only the `.sqlite` file can lose committed rows.

```python
import sqlite3
from pathlib import Path

assert Path(run_db).is_file()  # connect() would silently create an empty one
source, copy = sqlite3.connect(run_db), sqlite3.connect(checkpoint_db)
source.backup(copy)
assert copy.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
copy.close()
source.close()
```

Take the SHA-256 of the copy after closing it, and check that hash again before restoring.
