# R.E.A.C.T. Canonical Execution & Local Environment Packages (Preparation Only)

**Status:** **NOT EXECUTED / NOT AUTHORIZED FROM MACOS.** Preserves `model_gateway.LIVE_CALLS_PERMITTED = False` and `local_transport.LOCAL_VLM_PERMITTED = False`.

---

## Package 1 — Canonical PR #32 Windows 11 Execution Package (`ba902d95041d4b6fc0021fda12da030b14977e80`)

Use this exact sequence on the **Windows 11 PC** once you select PR #32 (`origin/owner-p1-baselines-authorization-2026-11-05` @ `ba902d95041d4b6fc0021fda12da030b14977e80`, stacked on accepted P1 v1 `c6506406d5686d1cabf090d4f353a038eb19d504`, modifying only `PROJECT.md`).

### 1.1 Fresh Clone & Pre-Execution Checks (PowerShell)
```powershell
git clone https://github.com/ManpreetS2/R.E.A.C.T.git C:\Users\sh1ft\R.E.A.C.T-p1-baselines
cd C:\Users\sh1ft\R.E.A.C.T-p1-baselines
git fetch origin owner-p1-baselines-authorization-2026-11-05
git checkout -B owner-p1-baselines-authorization-2026-11-05 ba902d95041d4b6fc0021fda12da030b14977e80
git status --porcelain                       # must be empty
git rev-parse HEAD                           # must equal ba902d95041d4b6fc0021fda12da030b14977e80
git diff --stat c6506406d5686d1cabf090d4f353a038eb19d504 HEAD  # must show ONLY PROJECT.md

python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".[dev,blindplay,analysis,environments]"
.\.venv\Scripts\python.exe -m playwright install chromium

# Confirm zero Anthropic credentials & verify historical backup integrity:
Get-ChildItem Env: | Where-Object { $_.Name -like "ANTHROPIC_*" }   # must be empty
.\.venv\Scripts\python.exe -m rewardbench.evidence_backup verify --root C:\Users\sh1ft\R.E.A.C.T

# Real Windows ACL + Chromium suite (0 failed expected):
$env:REACT_REQUIRE_ISOLATION = "1"
.\.venv\Scripts\python.exe -m pytest --tb=short -p no:cacheprovider
```

### 1.2 Plan & Execute the 14 Non-AI Scripted Baselines (`$0`)
```powershell
$sha = (git rev-parse --short=8 HEAD)   # ba902d95
$date = Get-Date -Format "yyyy-MM-dd"
$out = "runs\blind-visual\baselines-$date-$sha"
Test-Path $out   # must print False

.\.venv\Scripts\python.exe -m rewardbench.blindplay.baselines plan --keyset keyset.v2 --out-root $out
# Verify final line: plan_sha256 bb527a18a5ad88e82769ee800d97b2bfe8c9de73d856be688024e0286d6922dd

.\.venv\Scripts\python.exe -m rewardbench.blindplay.baselines run `
  --keyset keyset.v2 `
  --out-root $out `
  --i-have-owner-approval-reference "PR #32 PROJECT.md entry dated 2026-11-05, commit ba902d95041d4b6fc0021fda12da030b14977e80 (Authorization A+B)"
```

---

## Package 2 — Native ARM64 Apple Silicon (M4, 24 GB) Local Inference Setup Package

> **Toolchain Guardrail:** `/usr/local/bin/brew` on this M4 is Intel/Rosetta (`CPU: deca-core 64-bit westmere`). Do **not** use `/usr/local/bin/brew` to install local inference runtimes; it compiles x86_64 binaries under translation and breaks Apple Metal performance. Use native `/opt/homebrew` (`arm64`) or a native `arm64` virtual environment.

### 2.1 Verify Native ARM64 Environment (zsh, M4 Mac)
```zsh
uname -m                               # must print arm64
arch                                   # must print arm64
file /opt/homebrew/bin/brew 2>/dev/null || echo "Install ARM64 Homebrew to /opt/homebrew first"
df -h /                                # verify >= 20 GiB free before model download
```

### 2.2 Install Local Server Engine (When Owner Authorizes Local Study)
- **Option A — `llama.cpp` native ARM64 + Metal:**
  ```zsh
  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"   # if /opt/homebrew absent
  /opt/homebrew/bin/brew install llama.cpp
  llama-server --version
  ```
- **Option B — `mlx-vlm` inside an isolated native ARM64 venv:**
  ```zsh
  /Users/manpreetsingh/.local/share/uv/python/cpython-3.12.13-macos-aarch64-none/bin/python3.12 -m venv ~/.venvs/react-mlx-arm64
  ~/.venvs/react-mlx-arm64/bin/pip install --upgrade pip mlx-vlm
  ```

### 2.3 Verify Artifact Digests Before Starting Loopback Server
Never rely on `GET /v1/models` alone to verify weights on disk (`sha256_verification_scope: "declared_in_authorization_only"` unless checked explicitly):
```zsh
shasum -a 256 /path/to/Qwen3-VL-8B-Instruct-Q4_K_M.gguf /path/to/mmproj-F16.gguf
```
Then use `rewardbench.blindplay.local_providers.verify_declared_artifact_hashes(...)`, start loopback server strictly bound to `127.0.0.1` (`llama-server --host 127.0.0.1 --port 8080 --jinja ...`), record the 14 macOS comparator baselines, and review the Track B addendum + `LOCAL_VLM_PERMITTED = True` in an explicit owner-approved commit before invoking `python -m rewardbench.blindplay.local_session run ...`.
