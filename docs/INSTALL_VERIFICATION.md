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
