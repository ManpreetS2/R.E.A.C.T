> **Status note, 2026-12-30:** historical. The baselines were recorded on 2026-12-18 on the owner's Windows PC, and the one study session ran on 2026-12-30 (`docs/V1_STUDY_RESULT.md`). The text below is not updated.

# R.E.A.C.T. Canonical Execution & Local Environment Packages (Preparation Only)

**Status:** **NOT EXECUTED / NOT AUTHORIZED FROM MACOS.** Preserves `model_gateway.LIVE_CALLS_PERMITTED = False` and `local_transport.LOCAL_VLM_PERMITTED = False`.

---

## Package 1 — Canonical PR #32 Windows 11 Execution Package (`ba902d95041d4b6fc0021fda12da030b14977e80`)

Use this exact sequence on the **Windows 11 PC** once you select PR #32 (`origin/owner-p1-baselines-authorization-2026-11-05` @ `ba902d95041d4b6fc0021fda12da030b14977e80`, stacked on accepted P1 v1 `c6506406d5686d1cabf090d4f353a038eb19d504`, modifying only `PROJECT.md`).

> **Commit lineage:** `ba902d95041d4b6fc0021fda12da030b14977e80` (PR #32) is the canonical Windows authorization and the **run SHA** for this package. `ff51bd3796fa1a938d343906d2d3644de2b9f144` is a sibling `PROJECT.md`-only authorization commit that serves **only as the branch base of Track B PR #33**; do not check it out, cite it, or record it as the run SHA for the Windows baselines.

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

# Approval reference = "PROJECT.md entry dated <date>, commit <sha>: <sentence B>" (docs/BASELINE_EXECUTION_CARD.md line 93),
# with sentence B copied verbatim from PROJECT.md line 78 at ba902d95 ("owner authorization B"). The single-quoted
# here-string keeps the Markdown backticks and asterisks literal; `run` records it verbatim in OWNER_APPROVAL_REFERENCE.txt.
$approvalReference = @'
PROJECT.md entry dated 2026-11-05, commit ba902d95041d4b6fc0021fda12da030b14977e80: On **2026-11-05**, I authorize recording the official **14 non-AI scripted baselines exactly once** according to `docs/BASELINE_EXECUTION_CARD.md`, with frozen **`plan_sha256 bb527a18a5ad88e82769ee800d97b2bfe8c9de73d856be688024e0286d6922dd`**, `keyset.v2`, game seed 0, 10 planned episodes per run, 8,000 frames per episode, and both `matched-1000` (7 budget-matched runs) and `diagnostic-20000` (7 separately labeled extended diagnostic runs) on the verified Windows PC. Execute at **the clean commit that adds this authorization entry to `PROJECT.md`**, with **`PROJECT.md` as the only file differing from accepted-protocol commit `c6506406d5686d1cabf090d4f353a038eb19d504`**. Check the new commit's cross-platform CI, real Windows isolation tests, frozen plan hash, historical evidence integrity and non-overwriting output directory before execution; preserve and report complete and censored runs, and do not rerun silently. The scripts use **no provider API, model credentials, or spending**. This authorization does **not** cover the real-model technical smoke test, any AI session, live-flag changes, pre-registration, billing, credential access, merges, or any additional run.
'@

.\.venv\Scripts\python.exe -m rewardbench.blindplay.baselines run `
  --keyset keyset.v2 `
  --out-root $out `
  --i-have-owner-approval-reference $approvalReference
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
Never rely on `GET /v1/models` alone to verify weights on disk: it only returns a **server-reported** id (`server_reported_identity` in the session report). Unless the files are hashed, the report says `sha256_verification_scope: "declared_in_authorization_only"`:
```zsh
shasum -a 256 /path/to/Qwen3-VL-8B-Instruct-Q4_K_M.gguf /path/to/mmproj-F16.gguf
```
`hf_revision` in the authorization must be the 40-hex Hugging Face commit SHA the files came from (not `main`).

Start the loopback server strictly bound to `127.0.0.1`, with `--alias` set to the authorized `model_id` so `GET /v1/models` and each response report exactly that id:
```zsh
llama-server --host 127.0.0.1 --port 8080 --jinja \
  -m /path/to/Qwen3-VL-8B-Instruct-Q4_K_M.gguf --mmproj /path/to/mmproj-F16.gguf \
  --alias Qwen3-VL-8B-Instruct-Q4_K_M
```

**macOS comparator baselines (separate owner approval required; not authorized by this package):** owner authorization B covers only the single Windows recording in Package 1. Recording the 14 scripted configurations on macOS needs its own dated owner approval, and the output must be **non-official** (`--dry-label`, written under `NON-STUDY-<label>`, marked "Not study evidence"):
```zsh
python -m rewardbench.blindplay.baselines run --keyset keyset.v2 \
  --out-root ~/react-track-b/macos-comparator-$(date +%Y-%m-%d) --dry-label macos-m4-track-b-comparator
```

Only after the Track B addendum is approved and `LOCAL_VLM_PERMITTED = True` lands in an explicit owner-approved commit, invoke the session with on-disk hash verification (hashed before the typed confirmation):
```zsh
python -m rewardbench.blindplay.local_session run --authorization <auth.json> --ledger <ledger.jsonl> --out <new-dir> \
  --weights /path/to/Qwen3-VL-8B-Instruct-Q4_K_M.gguf --mmproj /path/to/mmproj-F16.gguf
```
