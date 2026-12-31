# Install verification (milestone M10 preparation)

Plain summary: a new user can follow `README.md` on Linux and everything offline works.
The only surprise is that two tests fail inside shells that set proxy or cloud variables.
This is a record of one run. It does not award any milestone points.

- Date: 2026-12-21
- Machine: Linux 6.18 (x86_64), Python 3.12.3, Node v22.23.5
- Code: `origin/main` at `74e2fc2`, fresh clone worktree, fresh virtual environment
- No model API was called and no key was used.

## Commands tried and results

| Step | Command | Result |
| --- | --- | --- |
| Create venv | `python3.12 -m venv .venv && source .venv/bin/activate` | OK |
| Upgrade pip | `python -m pip install --upgrade pip` | OK |
| Install | `python -m pip install -e ".[dev,analysis,environments]"` | OK (gymnasium 1.4.0, numpy 2.5.5, scipy 1.18.1, matplotlib 3.11.2, pytest 9.2.0, box2d wheel, no compiler needed) |
| Python tests, as the README says | `python -m pytest tests -q` | 2 failed in the sandbox shell (see below) |
| Python tests, clean environment | `env -i HOME=$HOME PATH=$PATH .venv/bin/python -m pytest tests` | 1258 passed, 147 skipped on Python 3.12.3; a second independent run on Python 3.13 with all extras (`dev,analysis,environments`) gave 1279 passed, 147 skipped. The passed count depends on the Python version and installed extras; expect roughly 1260 to 1280 passed, about 5 minutes |
| Physics tests | `node frontend/apollolander/experiment/physics.test.js` | OK (exit 0) |
| Offline demo, numerical arm | `python -m rewardbench.run --config configs/apollolander_offline_development_numerical.yaml --mode mock` | OK |
| Offline demo, no-feedback arm | same with `..._nofeedback.yaml` | OK |
| Held-out evaluation | `python -m rewardbench.heldout --database runs/apollolander_offline_numerical.sqlite --source-config ... --record-dir ...` | OK |
| Report | `python -m rewardbench.analysis report --logs runs/apollolander_offline_numerical.sqlite --out reports/offline_numerical` | OK, writes `report.md` |
| Full offline verification | `python examples/verify_offline_v1.py --out runs/offline-v1-verification` | OK: two paired workflows, 41 replays, reports and figures |
| One-command operator | `python -m rewardbench.operate run --config ...nofeedback.yaml --config ...numerical.yaml --heldout` | OK |
| Study rehearsal | `python -m rewardbench.study rehearse --out runs/rehearsal` | OK, `"isolation": "verified"` |
| Free baselines | `python -m rewardbench.study baselines --out runs/baselines.json` | OK |
| Study v3 budget | `python -m rewardbench.study_v3 budget` | OK |
| Provider dry run | `python examples/providers/dry_run_first_call.py` | OK, "No network sockets were opened. No API key was read." |
| Flight replay snippet | the Python snippet in README "Example flight replay" | `matched` is `True` |
| README links | every `docs/`, `examples/`, `configs/` path named in README | all exist |

Generated files go to `runs/` and `reports/`, which git ignores; the worktree stayed clean.

## What failed or confused

1. Two tests fail when the shell sets proxy or cloud-credential variables:
   `test_local_gates_default_closed_and_loopback_enforced` and
   `test_local_session_cli_template_and_closed_gate` (`tests/blindplay/test_local_vlm.py`).
   The Track B local gate refuses on purpose when `HTTPS_PROXY`, `AWS_*` or `ANTHROPIC_BASE_URL`
   are set, so the test sees a different message than it expects. In a clean environment both pass.
   This is a test-isolation weakness, not a product bug. Fix applied: README now warns about it.
   Not fixed: making the tests clear those variables themselves (small change in Track B test files; left for the owner).
2. The README does not say the test suite takes about 5 minutes. A note was added.
3. The README tells users to type `python3.12`; the default `python3` here is 3.13 and the first install attempt used it
   and also worked. Both 3.12 and 3.13 install fine; 3.12 was used for the recorded run.

No stale commands, wrong paths or missing extras were found. `blindplay` extra (Playwright) was not installed or tested.

## Cannot be verified here (needs the owner)

- Windows install and Windows isolation behavior
- The real game in a browser (ApolloLander through Playwright / `blindplay` extra) and Chrome
- GPU or local model (Track B) runs
- Anything that needs a provider key (live API calls stay forbidden)

## 2026-12-30: clean clone on Windows (M10 preparation)

This is a record of one run. The owner accepted it on 2026-12-30 as the "clean machine" check of M10. It was a new clone and a new environment on an existing PC, not another computer.

- Machine: Windows 11 Pro 10.0.26300, Python 3.13.5, Node v22.17.1, Chromium 160.0.8195.19 (Playwright 1.66.0)
- Code: branch `release/v1.0.0`, cloned to a new folder with a fresh virtual environment. The commands of the README were run in order, with stdin from the null device. The suite was run on `0cfa43b` (the later commits change only documentation).
- No model API was called and no key was used. `LIVE_CALLS_PERMITTED` stays `False`.

| Step | Command | Result |
| --- | --- | --- |
| Install | `python -m pip install -e ".[dev,analysis,environments,blindplay]"` | OK, `rewardbench 1.0.0`, `playwright 1.66.0` |
| Browser | `python -m playwright install chromium` | OK |
| Physics tests | `node frontend/apollolander/experiment/physics.test.js` | exit 0 (`replay.test.js` also exit 0) |
| Baseline check | `python scripts/verify_baseline_results.py baseline-results/2026-12-18-ba902d95` | 34 passed, 0 failed, 3 skipped (raw evidence hashes, outcome recomputation and Chromium replay: the raw runs are not in the repository) |
| Offline verification | `python examples/verify_offline_v1.py --out runs/offline-v1-verification` | OK: two paired workflows, 41 replays |
| Plain-English demo | `python examples/plain_english_demo.py --out runs/plain-demo` | OK, wrote `index.html` |
| Offline demonstration | `rewardbench.run` (both configs, mock), `rewardbench.heldout`, `rewardbench.analysis report`, the flight replay snippet | OK, `matched` is `True` |
| Record and replay | `python -m rewardbench.blindplay.scripted --script key-sweep --episodes 1 --episode-frame-budget 600 --out runs/blind-visual/demo-1`, then `python -m rewardbench.blindplay.replay runs/blind-visual/demo-1` | `reproduced: true`, 31 of 31 screenshots identical, referee ticks and episodes identical |
| Wording check | `python -m rewardbench.blindplay.study_report check-wording` on `README.md` and `docs/RELEASE_NOTES_V1.0.0.md` | Only negated uses remain ("No claim of learning", "not evidence that a language model learned") |
| Full suite | `python -m pytest tests -q -rs` | **2071 passed, 26 skipped, 0 failed**, 1 warning |

Skipped (26): 11 are tests for other platforms or an optional package: `tests/blindplay/test_isolation.py` (9: POSIX paths, macOS Seatbelt cases, and one that needs a platform without a backend), `tests/blindplay/test_live_transport.py:1510` (POSIX file permissions) and `tests/blindplay/test_track_b_schema.py:214` (`jsonschema` is not installed). The other 15 are in `tests/test_colab_preflight.py` and skip because the Track B benchmark runner needs the POSIX-only `resource` module.
The Windows isolation tests ran: they were not skipped.

What failed first, and the fix: the first full run, on `e9ae1cd`, gave 2071 passed, 15 failed, 11 skipped. All 15 failures were in `tests/test_colab_preflight.py` and had one cause: `notebooks/run_m4_mock_benchmark.py` imports the POSIX-only `resource` module, which does not exist on Windows. Those tests now skip there, with a reason (commit `0cfa43b`; no behaviour changed). The README's commands themselves did not fail.

Oddity: the pytest run printed its progress, the skip list and one warning (`PytestUnhandledThreadExceptionWarning` in `tests/core/test_operate.py::test_real_closed_stdout_pipe_does_not_fail_experiments`), but not the final one-line total. A second full run at `8c33b4a` with a JUnit report confirmed the counts: 2097 tests, 0 failures, 0 errors, 26 skipped.
