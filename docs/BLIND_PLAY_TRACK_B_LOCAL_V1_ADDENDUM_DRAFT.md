# Blind-Visual Gameplay Protocol — Track B Local VLM Addendum (Draft)

**Status:** **DRAFT ONLY — NOT APPROVED OR AUTHORIZED.** Preserves accepted **P1 v1** (`c6506406d5686d1cabf090d4f353a038eb19d504`) and the frozen Windows-only baseline authorization without modification.

**Commit lineage (do not conflate):**

| Commit | Role | Used for |
|---|---|---|
| `c6506406d5686d1cabf090d4f353a038eb19d504` | Accepted P1 v1 protocol text | Protocol of record |
| `ba902d95041d4b6fc0021fda12da030b14977e80` | **PR #32** (`owner-p1-baselines-authorization-2026-11-05`): canonical owner authorizations A + B, `PROJECT.md` only | **The Windows run SHA** for the 14 official non-AI baselines (`docs/CANONICAL_EXECUTION_PACKAGE.md`, Package 1) |
| `ff51bd3796fa1a938d343906d2d3644de2b9f144` | Sibling authorization commit (`owner-p1-baselines-authorized-2026-11-05`), `PROJECT.md` only | **Only the branch base of this Track B PR #33.** It is not the Windows run SHA, and Track B grants or changes no Windows authorization. |

---

## 1. Purpose & Non-Substitution Rule

1. Accepted protocol **P1 v1** fixes Anthropic `claude-haiku-5-5` (`effort: low`, `thinking: disabled`) on Windows 11 (`10.0.26300`).
2. **Track B** defines a strictly separate `$0` experimental lane for local open-weight Vision-Language Models (`Qwen3-VL-8B-Instruct` primary; `Qwen2.5-VL-7B-Instruct` fallback) on the owner's `Apple M4` (`24 GB` unified memory, macOS Seatbelt sandbox).
3. Track B findings **never overwrite or substitute** for P1 v1 results, and P1 v1 Windows baselines **cannot** serve as byte-identical comparators on macOS because Chromium-rendered PNG bytes differ across OSes.

---

## 2. Invariants Preserved Verbatim From P1 v1

- Objective text `"Land the rocket."` (`contract.OBJECTIVE`)
- Tools `observe()` and `act(keys, frames)` (`keyset.v2`, 11 keys, `KeyS` excluded, `1 <= frames <= 120`)
- Screenshot format & rolling window (`1280×720` PNG, max 4 screenshots/call, `[earlier screenshot omitted]`)
- Referee determinism (`game seed = 0`, fresh browser context per episode, immutable replay verification)
- Episode & call caps (`10` study episodes / `1` smoke episode; `8,000` frames/episode; `150` study / `30` smoke model calls; `120 s` call timeout; `7,200 s` session wall clock)
- OS isolation (`seatbelt.py` `sandbox-exec` confining the player process; local VLM runs host-side only on `127.0.0.1`)

---

## 3. Track B Amendments Required Before Execution

1. **Segregated Gate (`LOCAL_VLM_PERMITTED`):** Stays `False` (`local_transport.py`) until a reviewed commit + signed `react.blindplay.track-b-local-authorization.v1` JSON binds the exact config hash and clean commit. `LIVE_CALLS_PERMITTED` remains `False`.
2. **Loopback Endpoint & Model Pin:** Host-owned `llama-server` (`llama.cpp`, `--jinja`, `127.0.0.1` loopback only, `--alias <model_id>` so the served id equals the authorized `model_id`), preflight-probed via `GET /v1/models`. Example: `llama-server --host 127.0.0.1 --port 8080 --jinja -m <weights.gguf> --mmproj <mmproj.gguf> --alias Qwen3-VL-8B-Instruct-Q4_K_M`. The probe and the response `model` check only compare **server-reported** ids; they do not prove which weight bytes are loaded.
3. **Artifact Digest Pinning:** Pre-registration must record `hf_repo`, `hf_revision` (a 40-hex lowercase Hugging Face **commit SHA**; branch names such as `main` are refused), `quantization` (e.g. `Q4_K_M`), 64-hex `weights_sha256`, 64-hex `mmproj_sha256`, `engine_version`, `context_tokens` (e.g. `16384`), and explicit sampling (`temperature = "0.0"`, `top_p = "1.0"`, `seed = 0`). Digests are **declared** in the authorization file; they are **verified** against files on disk only when `open_local_gate(weights_path=..., mmproj_path=...)` (CLI `--weights` / `--mmproj`) is used, which hashes the files before human confirmation. The session report states which applies in `artifact_sha256_verification.sha256_verification_scope` (`"declared_in_authorization_only"` or `"verified_local_files"`); a report showing `declared_in_authorization_only` makes no claim that any hash was verified.
4. **Zero-Cost Hash-Chained Ledger:** Uses `SpendLedger(..., mode=MODE_LOCAL_ZERO)` at `$0.00` while retaining reservation/settlement integrity and token/latency logging.
5. **macOS Memory Preflight & Smoke Gate:** Requires `check_local_memory_budget()` (default ≥10 GiB free/inactive before spawning headless Chromium + VLM server) plus a 1-episode smoke test confirming valid JSON `tool_calls` IDs and p95 latency safely below `120 s` before any 150-call study.
6. **macOS Scripted Baselines (separate owner approval required):** A formal Track B study on macOS would need the 14 `baselines` configurations (`keyset.v2`, `matched-1000`, `diagnostic-20000`) recorded on macOS as the platform-matched comparator. **No existing authorization covers this:** owner authorization B covers only the single Windows recording. These macOS runs need their own separate, dated owner approval, and must be written as **non-official** output with `--dry-label` (e.g. `--dry-label macos-m4-track-b-comparator`, which writes under `NON-STUDY-<label>` and is labeled "Not study evidence"), never as official baselines.
7. **Screenshot Placement Deviation (`fold_tool_images_to_user=True`, default):** P1 v1 returns each screenshot inside the tool result. Many local OpenAI-compatible servers reject images in `role: "tool"` messages, so the Track B adapter sends each tool result as a **text-only** `tool` message and moves that turn's screenshots into one following `role: "user"` message (after all of the turn's `tool` messages). The images, their order and the 4-screenshot window are unchanged, but **their position in the conversation differs from P1 v1**. This is part of the provenance hash (`fold_tool_images_to_user` in `adapter_settings`) and must be disclosed in any Track B result.

---

## 4. Security Hardening & Execution Package Checklists (No Execution Performed)

1. **Authorization & Isolation Enforcement (`local_session.py`, `local_transport.py`, `local_providers.py`):**
   - `LocalSession` carries an in-process, module-private sentinel (`_GATE_TOKEN`) set by `open_local_gate()`. It prevents accidental construction elsewhere, but it is not a security boundary: any code in the same interpreter can read it, and `dataclasses.replace` copies it. `run_local_session()` therefore re-verifies the session against its authorization before running: the rebuilt `GatewayConfig.sha256()` equals `config_sha256` and the session config, the adapter is pinned to `expected_model_id == model_id` with matching provenance, the `LoopbackLocalTransport` authorization matches (`config_sha256`, `model_id`, host, port, call cap, keyset), and the ledger is the `MODE_LOCAL_ZERO` ledger at the audited path.
   - `open_local_gate()` requires an explicit `confirm` callable (the CLI passes the real-terminal `require_human`); there is no default that skips confirmation.
   - `VisionGateway` takes the local branch only for a genuine `LoopbackLocalTransport` with `provider_id == "local-openai"`; a self-declared `is_local` attribute is ignored. Zero spend caps are accepted only for `local-openai` with all-zero pricing; every other provider still requires positive caps.
   - `load_local_authorization()` requires `provider_id == "local-openai"`, `keyset == "keyset.v2"`, 40-hex lowercase `git_commit` and `hf_revision`, non-placeholder 64-hex `weights_sha256` (and `mmproj_sha256` for `llama.cpp`), and `open_local_gate()` requires a matching `GatewayConfig.sha256()`.
   - `open_local_gate()` refuses if ambient proxy variables (`HTTP_PROXY`/`HTTPS_PROXY`/`ALL_PROXY`) or cloud credential variables are set and non-empty: any `ANTHROPIC_*`, `OPENAI_*`, `AZURE_OPENAI_*`, `AWS_*`, `GROQ_*`, `MISTRAL_*`, `XAI_*`, or `GEMINI_API_KEY`, `GOOGLE_API_KEY`, `OPENROUTER_API_KEY`, `HF_TOKEN`, `HUGGING_FACE_HUB_TOKEN`.
   - `LoopbackLocalTransport` rejects non-loopback hosts, empty/malformed `getaddrinfo` results, HTTP `3xx` redirects, unexpected wire keys, and model count exhaustion; `OpenAICompatibleLocalAdapter(..., expected_model_id=...)` enforces response `model` identity match.
   - `run_local_session()` logs `authorization_sha256`, `provenance_sha256`, `declared_artifact_identity`, `server_reported_identity` (what `GET /v1/models` returned; not proof of the loaded weights), and `artifact_sha256_verification`.
2. **Windows P1 v1 Non-AI Baseline Package (`docs/BASELINE_EXECUTION_CARD.md`):**
   - Run purely on Windows against a clean checkout of **PR #32 at `ba902d95041d4b6fc0021fda12da030b14977e80`** (not `ff51bd3`, which is only this PR's branch base) with `REACT_REQUIRE_ISOLATION=1` and `ANTHROPIC_*` cleared; verify `plan_sha256 bb527a18a5ad88e82769ee800d97b2bfe8c9de73d856be688024e0286d6922dd` before executing, and pass the full verbatim sentence B as the approval reference (`docs/CANONICAL_EXECUTION_PACKAGE.md` §1.2, per `docs/BASELINE_EXECUTION_CARD.md` line 93).
3. **macOS M4 Local VLM Package (`docs/TRACK_B_LOCAL_VLM_FEASIBILITY.md`):**
   - Native ARM64 toolchain only (avoid `/usr/local/bin/brew` Rosetta `westmere`), local SHA-256 digests (`weights_sha256`, `mmproj_sha256`) checked with `--weights` / `--mmproj` so the report says `verified_local_files`, separate `LOCAL_VLM_PERMITTED = True` owner-reviewed commit, and explicit `MODE_LOCAL_ZERO` ledger (`$0.00`).
