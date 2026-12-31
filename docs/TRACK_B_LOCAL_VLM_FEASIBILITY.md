# Track B Feasibility & P1 v1 Reconciliation: Local `Qwen3-VL-8B` on M4 (24 GB)

**Scope:** Architecture, protocol reconciliation, and offline readiness assessment only (`$0`, no model downloads, no live/local model sessions executed).
**Protocol preservation:** Accepted protocol **P1 v1** (`c6506406d5686d1cabf090d4f353a038eb19d504`, `claude-haiku-5-5` on Windows) and the Windows-only 14-run scripted baseline authorization (PR #32 `ba902d95041d4b6fc0021fda12da030b14977e80`, the canonical Windows run SHA; `ff51bd3796fa1a938d343906d2d3644de2b9f144` is only this PR's branch base and is not a run SHA) stay **strictly untouched**.

---

## 1. Reconciliation Against Accepted P1 v1 (`c650640`)

| Dimension | Accepted P1 v1 (`c650640`; authorization PR #32 `ba902d9`) | Track B Proposed Local VLM (`Qwen3-VL-8B` on M4) | Status / Action |
| :--- | :--- | :--- | :--- |
| **Game Contract & Keyset** | `contract.V2` (`keyset.v2`, 11 keys, `KeyS` removed, `observe`/`act`, `frames ∈ [1,120]`) | Identical | **Already exists & preserved** |
| **Screenshot Window & Integrity** | `1280×720` PNG, max 4 screenshots/call, SHA-256 + IHDR/CRC check, `[earlier screenshot omitted]` | Identical | **Already exists & preserved** |
| **Episode / Call Budgets** | `10` episodes × `8,000` frames; `150` study / `30` smoke calls; `120 s` call timeout; `7,200 s` wall clock | Identical (`120 s` retained initially; smoke test measures actual p95 prefill) | **Already exists & preserved** |
| **OS Sandbox Isolation** | Windows AppContainer (D6) / macOS Seatbelt `sandbox-exec` (`seatbelt.py`) | macOS Seatbelt isolates player process; local VLM runs trusted host-side on loopback only | **Already exists on macOS** |
| **Model & Provider (D3–D5)** | Anthropic `claude-haiku-5-5`, `effort: low`, `thinking: disabled`, no sampling params | `OpenAICompatibleLocalAdapter` (`Qwen3-VL-8B-Instruct`, Q4/4-bit, `temperature=0`, `seed=0`) | **Requires Track B Addendum** |
| **Platform & Baseline Comparator (D6)** | Windows 11 `10.0.26300` (macOS screenshot PNG bytes differ from Windows!) | Apple M4 (`24 GB` unified memory, macOS `26.6.2`) | **Requires separate macOS baselines under Track B** |
| **Transport & Gate** | `LIVE_CALLS_PERMITTED = False`, HTTPS `api.anthropic.com`, `sk-ant-*` SID ACL allowlist | Segregated `LOCAL_VLM_PERMITTED = False`, HTTP `127.0.0.1` loopback-only allowlist | **Prototype built & offline mock-tested; gate stays False** |
| **Ledger Mode** | `MODE_LIVE` with USD spend caps (`$0.50` / `$1.00`) and opening balance | `MODE_LOCAL_ZERO` (`$0` USD reserve/settle while preserving hash-chained call records + tokens) | **Prototype built & offline-tested** |
| **Artifact Provenance** | Pricing check expiry (`≤7 d`) + echoed `model_id` | Engine + version, HF repo + revision, `weights_sha256`, `mmproj_sha256`, `context_tokens`, sampling tuple | **Requires local preflight verification against live engine** |
| **Memory Guard** | Seatbelt host watchdog limits **player** to `1 GB` RSS (`seatbelt.py`) | `check_local_memory_budget()` preflight check for shared Chromium + VLM server inside `24 GB` | **Preflight helper built; server RSS telemetry needed before live study** |

---

## 2. Feasibility Analysis: `Qwen3-VL-8B` on Apple M4 (24 GB Unified Memory)

### Memory Allocation Budget (Worst-Case Concurrent Footprint)
During active R.E.A.C.T. episodes on macOS, four processes share the **24 GB** unified pool simultaneously:
1. **macOS OS + Desktop baseline:** ~4.5–6.0 GB.
2. **Headless Chromium referee (`serve.py` / Playwright) + Python host gateway + Seatbelt player (≤1 GB cap):** ~1.2–2.0 GB.
3. **`Qwen3-VL-8B` quantized weights + vision encoder (`mmproj`) + compute buffers:** ~6.2–7.5 GB (`Q4_K_M` GGUF or MLX 4-bit).
4. **KV Cache (`16,384`–`32,768` context) + 4×`1280×720` high-res visual patch embeddings:** ~2.5–4.5 GB depending on quantization (`q8_0` KV vs fp16 KV) and dynamic visual tiling count.

**Total estimated peak:** **~14.5–20.0 GB**, leaving a healthy **4–9 GB headroom** when context is capped at `16K–32K` (`Q4_K_M` + quantized KV) — **viable without swap**, whereas `30B/32B` models or unbounded `128K–256K` contexts would spill into swap and stall inference.

### Inference Latency & Timeout Headroom
- **Decode speed:** Base Apple M4 (`120 GB/s` bandwidth) reads ~5–6 GB of active weights per token, yielding **~18–26 tok/s** decode (~1–2 seconds for a short `act`/`observe` JSON tool call).
- **Prefill latency (the true bottleneck):** Encoding up to **4 × `1280×720` PNG screenshots** (roughly 5,000–7,000 input tokens after tiling) plus replaying growing text turns takes ~2–8 seconds per step depending on Metal/MLX vs `llama.cpp` vision batching and KV prompt-prefix caching. Keeping single-call latency far below the `120 s` gateway timeout is plausible, but **p95 call time must be empirically verified in a smoke test before any 150-call run** to guard against thermal throttling.

---

## 3. Segregated Offline Adapter Implemented in This Worktree

To close implementation gaps without disturbing P1 v1, the `omega/track-b-local-vlm-prep` branch adds an isolated, fail-closed preparation layer:
- [`src/rewardbench/blindplay/spend_ledger.py`](../src/rewardbench/blindplay/spend_ledger.py): Adds `MODE_LOCAL_ZERO` (`"local-zero"`) preserving the locked, fsynced, hash-chained ledger mechanics at `$0.00`.
- [`src/rewardbench/blindplay/model_gateway.py`](../src/rewardbench/blindplay/model_gateway.py): Adds `ModelPricing.is_zero` and segregates genuine `LoopbackLocalTransport` instances serving `provider_id == "local-openai"` (never a self-declared `is_local` attribute) under `local_transport.LOCAL_VLM_PERMITTED` + `MODE_LOCAL_ZERO`; `$0` caps are accepted only for `local-openai` with all-zero pricing, leaving `LIVE_CALLS_PERMITTED = False`, `MODE_LIVE`, and Anthropic wire/cap assertions untouched.
- [`src/rewardbench/blindplay/local_providers.py`](../src/rewardbench/blindplay/local_providers.py): Implements `LocalProvenance` (requiring 64-hex `weights_sha256` plus `mmproj_sha256` for `llama.cpp`) and `OpenAICompatibleLocalAdapter` (`tools`, `data:image/png;base64,...`, strict JSON `tool_calls` parsing, contiguous OpenAI `tool` turn ordering by folding tool images into the immediately following `user` message).
- [`src/rewardbench/blindplay/local_transport.py`](../src/rewardbench/blindplay/local_transport.py): Enforces `LOCAL_VLM_PERMITTED = False`, loopback-only hosts (`127.0.0.1` / `localhost` / `::1`), wire-field allowlist, `/v1/models` identity probe, and macOS `check_local_memory_budget()` (`vm_stat`).
- [`tests/blindplay/test_local_vlm.py`](../tests/blindplay/test_local_vlm.py): Exercises unit formatting, strict JSON error rejection, fail-closed gates, memory preflight, and full loopback HTTP + macOS Seatbelt + Chromium referee + replay verification at `$0`.

---

## 4. Roadmap Separation: P1 v1 Completion vs Future Track B

### Milestone Path A — Accepted P1 v1 (Unchanged)
1. **Milestone 2 (Done):** Owner accepted P1 v1 text (`c650640`); the acceptance is recorded in the authorization commit PR #32 `ba902d9` (sibling `ff51bd3` only bases this PR).
2. **Milestone 3 (Pending on Windows PC):** Owner executes **one** authorized 14-run `$0` scripted baseline (`plan_sha256 bb527a18a5ad88e82769ee800d97b2bfe8c9de73d856be688024e0286d6922dd`, `keyset.v2`) on Windows and backs up `runs/`.
3. **Milestones 1, 4–10 (Blocked on Owner Decisions):** Smoke test authorization, Anthropic billing setup, pre-registration commit, formal 10-episode `claude-haiku-5-5` study, replay verification, footage, and final v1 release merge.
   *Status note, 2026-12-30: M1 to M6 and M8 are done (the baselines were recorded 2026-12-18, the study ran once on 2026-12-30); M7, M9 and M10 are open. See `docs/COMPLETION_MILESTONES.json`. The text above is the historical wording.*

### Milestone Path B — Proposed Local VLM Extension (Optional, Post-Baseline / Separate Track)
1. Approve standalone Track B addendum (pinning engine e.g. `llama.cpp`, `Qwen3-VL-8B-Instruct` `Q4_K_M` + `mmproj` SHA-256 digests, macOS platform, explicit sampling, and `local_session.py` CLI).
2. Re-record macOS scripted baselines (`keyset.v2`, Apple M4) as the platform-matched comparator (`P1 v1` Windows baselines are not byte-identical).
3. Run 1-episode local smoke test to measure real `Qwen3-VL-8B` OpenAI tool-call compliance, unified memory headroom, and p95 screenshot prefill latency before any multi-episode run.

---

## 5. Authorization Lineage (`ff51bd3` vs PR #32 `ba902d9`) & M4 Install Guardrail

- **PR #32 (`origin/owner-p1-baselines-authorization-2026-11-05` @ `ba902d95041d4b6fc0021fda12da030b14977e80`) vs `ff51bd3` (`origin/owner-p1-baselines-authorized-2026-11-05`):** Both are siblings directly on `c650640` modifying **only `PROJECT.md`** with identical scope (P1 v1 acceptance + one Windows 14-run `$0` baseline, `plan_sha256 bb527a18a5ad88e82769ee800d97b2bfe8c9de73d856be688024e0286d6922dd`). The canonical Windows run SHA is PR #32 `ba902d95041d4b6fc0021fda12da030b14977e80` (`docs/CANONICAL_EXECUTION_PACKAGE.md`); `ff51bd3` is only the branch base of Track B PR #33 and is not a run SHA. Neither commit was modified.
- **M4 Install Architecture Pitfall:** Existing `/usr/local/bin/brew` runs under Rosetta (`CPU: westmere`), whereas host Python is native `arm64`. Before any authorized local inference, install `llama.cpp` via native `/opt/homebrew` or native `arm64` `-DGGML_METAL=ON` build (~6.19 GB for `Qwen3-VL-8B-Instruct-Q4_K_M.gguf` + `mmproj-BF16.gguf` vs `405 GiB` free disk), and confirm `file $(which llama-server)` reports `arm64` + Metal `Apple M4`.
