# R.E.A.C.T. — agent instructions (main)

This short file exists so agents can start tasks on `main`. The canonical research plan (`PROJECT.md`) currently lives on candidate branches such as `candidate/track-b-offline-2026-12-16`. Read its §0 there if your task touches research scope.

## Hard limits
- Draft PRs only. The owner merges. Never merge or push to `main`.
- No paid APIs, no changed ceilings, no evaluation of reserved held-out seeds, no publishing raw/private data, no deleting historical evidence, without explicit owner approval for that action.
- Do not claim results prove blind gameplay or reward-driven learning unless the evidence in the task says so.
- Stay inside the task. If it is unclear or out of scope, stop and say why.

## Verify
`python -m pip install -e ".[dev,analysis]"` then `python -m pytest tests/core tests/providers tests/prompts tests/analysis -q`. Environment tests: `python -m pip install -e ".[environments]"` then `python -m pytest tests/environments -q`.
