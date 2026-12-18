# R.E.A.C.T. Notebooks (Colab Free & M4 Benchmark Spec)

> **Policy:** `$0` only ([`docs/ZERO_COST_INFERENCE_ASSESSMENT.md`](../docs/ZERO_COST_INFERENCE_ASSESSMENT.md) §5, [`PROJECT.md`](../PROJECT.md) §0.3). No Colab Pro, no compute units, no billing account, no paid API keys, no Colab Secrets, and no SSH/tunnels/proxies. Never touch `docs/assets/study-v3/`.

## Files

- [`react_colab_free_eval.ipynb`](./react_colab_free_eval.ipynb) — Reproducible Google Colab Free & Apple M4 evaluation/benchmark notebook (`nbformat` 4.5).
- [`react_colab_classical_rl.ipynb`](./react_colab_classical_rl.ipynb) — Classical RL baseline scaffold (`PPO` on `LunarLander-v3` / `CartPole-v1`; `RUN_TRAINING = False` default-off, gated on dated owner protocol approval per `PROJECT.md` §1.2/§1.3; strictly no LLM fine-tuning).
- [`run_m4_mock_benchmark.py`](./run_m4_mock_benchmark.py) — Standalone CLI runner emitting the standardized Metrics JSON (`--out`, `--work-dir`, `--with-verify-v1`).

## Scope & Platform Requirements

1. **Python `>=3.11` required (`pyproject.toml`):**
   - On **Apple M4 (macOS)**, invoke `python3.11+` explicitly (macOS system `python3` is `3.9.6 < 3.11`).
   - On **Colab Free (Linux)**, CPU runtime is sufficient for offline checks; GPU (`T4`/`L4`) is detected automatically when assigned (`nvidia-smi` guarded via `shutil.which`).
   - Always pin `COMMIT_SHA` to an exact 40-hex commit SHA (`HEAD` and short refs are refused; `main` lacks `examples/verify_offline_v1.py`).
2. **Current benchmark mode (Mock Pipeline + Report Build):**
   - `rewardbench.run` currently has **no local open-weight provider yet**, so the benchmark runs fresh each time and measures **mock pipeline wall-clock + report-build time** (`model: null`, `warm_latency_ms_p50: null`, `tokens_per_s: null`) without calling paid APIs (`cost_usd: 0`, `live_gate: false`).
   - Any future local open-weight server must be owner-approved in `PROJECT.md` and bind strictly to `127.0.0.1`-only inside the host/VM.
3. **Blind-visual play (`rewardbench.blindplay`) is NOT runnable on Colab:** OS isolation requires Windows AppContainer or macOS Seatbelt.

## Running `run_m4_mock_benchmark.py`

```bash
# Uses unique timestamped --work-dir and --out by default (never overwrites prior baselines)
/tmp/react-m4-venv/bin/python notebooks/run_m4_mock_benchmark.py --with-verify-v1

# Or pass an explicit unique output path:
/tmp/react-m4-venv/bin/python notebooks/run_m4_mock_benchmark.py \
  --with-verify-v1 \
  --out /tmp/react-m4-baseline-$(date +%s).json
```

## Standardized Metrics JSON Schema

Every benchmark run emits a JSON record with the exact top-level keys:
- `schema_version`, `run_id`, `created_utc`
- `platform` (`label`, `os`, `python`, `cpu_count`, `accelerator`, `gpu_name`, `driver_version`, `vram_total_mb`, `ram_total_mb`)
- `packages` (`{name: version}` from `importlib.metadata.distributions()`, per `PROJECT.md` evidence requirements)
- `git` (`commit`, `dirty`), `config` (`path`, `sha256`)
- `model` (`null` until a local provider is built & owner-approved), `sampling`, `seeds`
- `timing` (`mock_pipeline_ms`, `report_build_ms`, `total_wall_ms`, `verify_offline_v1_ms` / `resumed`)
- `throughput` (`warm_latency_ms_p50: null`, `tokens_per_s: null`)
- `memory` (`ram_total_mb`, `vram_total_mb`, `peak_child_rss_mb`)
- `checkpoint` (`sqlite_file`, `sqlite_sha256`, `sqlite_bytes`, `backup_method: "sqlite3.Connection.backup"`, `verified_on_restore: true`)
- `outcome` (`status`, `cost_usd: 0`, `live_gate: false`)

## SQLite Checkpoint Format

- Snapshots use `sqlite3.Connection.backup()` (WAL-safe) after `PRAGMA integrity_check == "ok"`.
- Both `run_m4_mock_benchmark.py` and notebook cell 6 verify `PRAGMA integrity_check` and SHA-256 on restore.

## M4 vs. Colab Free Comparison Instructions

1. Run the same pinned 40-hex `COMMIT_SHA`, `CONFIG_RELPATH`, and `SEED = 0` on:
   - **Apple M4 (macOS):** `python3.11+` (`platform.label == "macos-m4"`).
   - **Colab Free (`T4`/`L4`/`CPU`):** `platform.label == "colab-free"`.
2. Compare the unique exported Metrics JSON files (`timing.mock_pipeline_ms`, `timing.report_build_ms`, `timing.total_wall_ms`, `memory`, and `outcome.cost_usd == 0`).
3. Keep Colab Linux, macOS M4, and Windows P1 v1 results strictly separate; never pool results across platforms or touch `docs/assets/study-v3/`.
