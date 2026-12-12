# Blind-Visual Gameplay Protocol — Track B Local VLM Addendum (Draft)

**Status:** **DRAFT ONLY — NOT APPROVED OR AUTHORIZED.** Preserves accepted **P1 v1** (`c6506406d5686d1cabf090d4f353a038eb19d504`) and the frozen Windows-only baseline authorization (`ff51bd3796fa1a938d343906d2d3644de2b9f144`) without modification.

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
2. **Loopback Endpoint & Model Pin:** Host-owned `llama-server` (`llama.cpp`, `--jinja`, `127.0.0.1` loopback only), preflight-probed via `GET /v1/models`.
3. **Artifact Digest Pinning:** Pre-registration must record `hf_repo`, `hf_revision`, `quantization` (e.g. `Q4_K_M`), 64-hex `weights_sha256`, 64-hex `mmproj_sha256`, `engine_version`, `context_tokens` (e.g. `16384`), and explicit sampling (`temperature = "0.0"`, `top_p = "1.0"`, `seed = 0`).
4. **Zero-Cost Hash-Chained Ledger:** Uses `SpendLedger(..., mode=MODE_LOCAL_ZERO)` at `$0.00` while retaining reservation/settlement integrity and token/latency logging.
5. **macOS Memory Preflight & Smoke Gate:** Requires `check_local_memory_budget()` (default ≥10 GiB free/inactive before spawning headless Chromium + VLM server) plus a 1-episode smoke test confirming valid JSON `tool_calls` IDs and p95 latency safely below `120 s` before any 150-call study.
6. **macOS Scripted Baselines:** Before running a formal Track B study on macOS, the 14 `baselines` configurations (`keyset.v2`, `matched-1000`, `diagnostic-20000`) must be recorded on macOS as the platform-matched comparator.
