#!/usr/bin/env python3
"""Independent, offline, READ-ONLY re-check of a baseline results directory (M6 preparation).

Usage (from the repository root):

    python scripts/verify_baseline_results.py baseline-results/2026-12-18-ba902d95
    python scripts/verify_baseline_results.py <results-dir> --raw-root <folder-that-contains-runs/>
    python scripts/verify_baseline_results.py <results-dir> --raw-root <folder> --replay

What it checks, in plain words:

1. HASHES. Each published summary's SHA-256 matches ``published-summary-hashes-*.txt``. The inventory file's
   SHA-256 matches the line for it in ``baseline-hashes-*.txt``. The plan and run log hashes listed there match the
   inventory. (The hashes of the ORIGINAL unscrubbed summaries cannot be re-checked without the private originals;
   that is reported as "not checkable here", never as a pass.)
2. PUBLISHED-SUMMARY CONSISTENCY. Using only the published summaries: counts add up, outcomes agree with the
   recorded native game message and score, frames never exceed the budget, episode numbers/times/sequence numbers
   go the right way, the header agrees with the file name, and every run has its raw files listed in the inventory.
   The paired runs (matched-1000 vs diagnostic-20000) used the same scripts and seed, so where both stopped
   before the smaller request limit their episode results must be identical; that is checked too.
3. RAW EVIDENCE (only with ``--raw-root``; the raw runs are NOT in the repository). Every raw file is hashed
   against the inventory. For each run the terminal outcome is RECOMPUTED from the recorded game ticks
   (``referee/referee.jsonl`` and the terminal tick stored in ``referee/episodes.jsonl``) and compared with the
   recorded outcome and with the published summary.
4. REPLAY (only with ``--raw-root --replay``). Re-runs the recorded requests in a fresh browser using the
   repository's own replay code, on a temporary COPY. Needs Playwright + Chromium; if missing it is reported as
   skipped.

The script only ever opens evidence files for reading. It never writes inside the results directory or the raw
root. It never calls any model, provider or network service. Exit code: 0 = every check that ran passed, 1 = at
least one check failed, 2 = bad usage. Skipped checks are listed but are not passes.

This script does NOT award or imply milestone M6. It is a helper for the owner's later review.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Upstream ApolloLander game states (see src/rewardbench/blindplay/referee.py): WAITING, PLAYING, LANDED, CRASHED, GAMEOVER.
PLAYING, LANDED, CRASHED, GAMEOVER = 1, 2, 3, 4
TERMINAL_STATES = {LANDED, CRASHED, GAMEOVER}
TIMEOUT_OUTCOME = "frame_budget_exhausted"
KNOWN_OUTCOMES = {"landed_perfect", "landed_hard", "crashed", "crashed_out_of_fuel_game_over", TIMEOUT_OUTCOME}
CRASH_OUTCOMES = {"crashed", "crashed_out_of_fuel_game_over"}
SUMMARY_SCHEMA = "react.blindplay.results-summary.v1"
EPISODE_FRAME_BUDGET = 8000  # recorded in baseline_plan.json (--episode-frame-budget 8000); re-read from the plan when present
SHA_RE = re.compile(r"^[0-9a-f]{64}$")


@dataclass
class Report:
    results: list[tuple[str, str, str]] = field(default_factory=list)  # (status, name, detail)

    def ok(self, name: str, detail: str = "") -> None:
        self.results.append(("PASS", name, detail))

    def fail(self, name: str, detail: str) -> None:
        self.results.append(("FAIL", name, detail))

    def skip(self, name: str, detail: str) -> None:
        self.results.append(("SKIP", name, detail))

    def check(self, cond: bool, name: str, detail_if_fail: str, detail_if_ok: str = "") -> bool:
        (self.ok(name, detail_if_ok) if cond else self.fail(name, detail_if_fail))
        return cond

    @property
    def failed(self) -> int:
        return sum(1 for s, _, _ in self.results if s == "FAIL")

    def counts(self) -> dict[str, int]:
        return {s: sum(1 for x, _, _ in self.results if x == s) for s in ("PASS", "FAIL", "SKIP")}


# ----------------------------------------------------------------------------------------------- helpers (read-only)

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_json(path: Path) -> Any:
    with path.open("rb") as fh:
        return json.loads(fh.read().decode("utf-8"))


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    out = []
    with path.open("rb") as fh:
        for n, raw in enumerate(fh.read().decode("utf-8").splitlines(), 1):
            if raw.strip():
                value = json.loads(raw)
                if not isinstance(value, dict):
                    raise ValueError(f"{path.name} line {n} is not a JSON object")
                out.append(value)
    return out


def parse_hash_file(path: Path) -> dict[str, str]:
    """``<sha256>  <name>`` lines (sha256sum format). Raises ValueError on a malformed or duplicated line."""
    out: dict[str, str] = {}
    for n, line in enumerate(path.read_bytes().decode("utf-8").splitlines(), 1):
        if not line.strip():
            continue
        m = re.fullmatch(r"([0-9a-fA-F]{64}) [ *](.+)", line.strip("\r"))
        if not m:
            raise ValueError(f"{path.name} line {n} is not '<sha256>  <name>'")
        name = m.group(2)
        if name in out:
            raise ValueError(f"{path.name} lists {name} twice")
        out[name] = m.group(1).lower()
    return out


# ----------------------------------------------------------------------------------------------- outcome recomputation

def classify(final: dict[str, Any], previous_score: int = 0) -> str:
    """Independent re-statement of referee.classify (same rules, written separately on purpose)."""
    state = final["gameState"]
    if state == LANDED:
        points = final["score"] - previous_score
        return "landed_perfect" if final.get("multiplier") and points == 50 * final["multiplier"] else "landed_hard"
    if state == CRASHED:
        return "crashed"
    if state == GAMEOVER:
        return "crashed_out_of_fuel_game_over"
    raise ValueError(f"not a terminal state: {state}")


def recompute_run_outcomes(episodes: list[dict[str, Any]], referee_log: list[dict[str, Any]],
                           frame_budget: int) -> tuple[list[dict[str, Any]], list[str]]:
    """Recompute every episode's terminal outcome from the recorded ticks. Returns (rows, problems)."""
    problems: list[str] = []
    acts: dict[int, list[dict[str, Any]]] = {}
    for rec in referee_log:
        if rec.get("event") == "act" and isinstance(rec.get("episode"), int):
            acts.setdefault(rec["episode"], []).append(rec)
    rows = []
    for ep in episodes:
        n = ep.get("episode")
        row: dict[str, Any] = {"episode": n}
        ticks: list[dict[str, Any]] = []
        for rec in acts.get(n, []):
            ticks.extend(rec.get("ticks") or [])
        if not ticks:
            problems.append(f"episode {n}: no recorded ticks in referee.jsonl")
            rows.append(row)
            continue
        terminal_idx = [i for i, t in enumerate(ticks) if t.get("gameState") in TERMINAL_STATES]
        if terminal_idx and terminal_idx[0] != len(ticks) - 1:
            problems.append(f"episode {n}: a terminal state appears at tick {terminal_idx[0] + 1} but play continued to tick {len(ticks)}")
        last = ticks[-1]
        if last.get("gameState") in TERMINAL_STATES:
            recomputed = classify(last, 0)
        elif len(ticks) >= frame_budget:
            recomputed = TIMEOUT_OUTCOME
        else:
            recomputed = "unfinished"
            problems.append(f"episode {n}: ended after {len(ticks)} ticks with no terminal state and before the {frame_budget}-frame budget")
        row.update(outcome=recomputed, frames=len(ticks), native_score=last.get("score"))
        if ep.get("outcome") != recomputed:
            problems.append(f"episode {n}: recorded outcome {ep.get('outcome')!r} but recomputed {recomputed!r}")
        if ep.get("frames") != len(ticks):
            problems.append(f"episode {n}: recorded frames {ep.get('frames')!r} but {len(ticks)} ticks are recorded")
        term = ep.get("terminal_tick_state")
        if isinstance(term, dict) and last.get("gameState") in TERMINAL_STATES and term != last:
            problems.append(f"episode {n}: terminal_tick_state in episodes.jsonl differs from the last tick in referee.jsonl")
        if ep.get("native_score") != last.get("score"):
            problems.append(f"episode {n}: recorded native_score {ep.get('native_score')!r} but last tick score is {last.get('score')!r}")
        rows.append(row)
    return rows, problems


# ----------------------------------------------------------------------------------------------- part 1: hashes

def find_one(results_dir: Path, pattern: str) -> Path | None:
    hits = sorted(results_dir.glob(pattern))
    return hits[0] if len(hits) == 1 else None


def verify_hashes(results_dir: Path, rep: Report) -> dict[str, Any]:
    ctx: dict[str, Any] = {"inventory": None}
    pub_file = find_one(results_dir, "published-summary-hashes-*.txt")
    base_file = find_one(results_dir, "baseline-hashes-*.txt")
    inv_file = find_one(results_dir, "baseline-inventory-*.json")
    for label, f in (("published-summary-hashes file", pub_file), ("baseline-hashes file", base_file), ("inventory file", inv_file)):
        if not rep.check(f is not None, f"found exactly one {label}", f"expected exactly one {label} in {results_dir}"):
            return ctx
    assert pub_file and base_file and inv_file
    try:
        pub, base = parse_hash_file(pub_file), parse_hash_file(base_file)
    except ValueError as exc:
        rep.fail("hash files are well formed", str(exc))
        return ctx
    rep.ok("hash files are well formed", f"{len(pub)} published lines, {len(base)} baseline lines")

    summaries_dir = results_dir / "summaries"
    on_disk = {p.name: p for p in summaries_dir.glob("*.json")} if summaries_dir.is_dir() else {}
    rep.check(set(on_disk) == set(pub), "published summary files on disk == files listed in the hash file",
              f"only on disk: {sorted(set(on_disk) - set(pub))}; only in hash file: {sorted(set(pub) - set(on_disk))}",
              f"{len(on_disk)} files")
    bad = [name for name, p in sorted(on_disk.items()) if name in pub and sha256_file(p) != pub[name]]
    rep.check(not bad, "every published summary's SHA-256 matches published-summary-hashes", f"mismatch: {bad}",
              f"{len(on_disk) - len(bad)} of {len(on_disk)} match")
    ctx["summary_paths"] = on_disk

    inv_name = inv_file.name
    want, got = base.get(inv_name), sha256_file(inv_file)
    if want == got:
        rep.ok("inventory file SHA-256 matches baseline-hashes", inv_name)
    else:
        # Git stores the file with LF; the original was written on Windows with CRLF. Try that restored form (read-only, in memory).
        lf = inv_file.read_bytes().replace(b"\r\n", b"\n")
        crlf = lf.replace(b"\n", b"\r\n")
        variants = {"CRLF restored": crlf, "CRLF restored, no final newline": crlf.removesuffix(b"\r\n")}
        hit = next((k for k, v in variants.items() if hashlib.sha256(v).hexdigest() == want), None)
        if hit:
            rep.ok("inventory file SHA-256 matches baseline-hashes (only after restoring Windows line endings)",
                   f"the file in Git ({got[:12]}...) differs byte-wise from the recorded hash; it matches when {hit}. "
                   "README calls this file an 'unchanged original', but Git stores it with LF")
        else:
            rep.fail("inventory file SHA-256 matches baseline-hashes", f"baseline-hashes says {want}, file is {got}, and no line-ending variant matches")
    try:
        inv = read_json(inv_file)
        files = inv["files"]
        by_name: dict[str, dict[str, Any]] = {}
        for f in files:
            by_name[f["path"]] = f
    except (ValueError, KeyError, TypeError) as exc:
        rep.fail("inventory is readable", f"{type(exc).__name__}: {exc}")
        return ctx
    ctx["inventory"] = by_name
    rep.check(inv.get("file_count") == len(files) == len(by_name), "inventory file_count matches its list (no duplicate paths)",
              f"file_count={inv.get('file_count')} list={len(files)} unique={len(by_name)}", f"{len(files)} files")
    rep.check(inv.get("total_bytes") == sum(f["bytes"] for f in files), "inventory total_bytes equals the sum of its files",
              f"total_bytes={inv.get('total_bytes')} sum={sum(f['bytes'] for f in files)}")
    rep.check(all(SHA_RE.match(f["sha256"]) for f in files), "every inventory entry has a valid SHA-256", "malformed SHA-256 in inventory")

    for tail in ("baseline_plan.json", "baseline_run_log.json"):
        listed = base.get(tail)
        inv_hits = [f for p, f in by_name.items() if p.endswith("/" + tail)]
        rep.check(listed is not None and len(inv_hits) == 1 and inv_hits[0]["sha256"] == listed, f"{tail} hash in baseline-hashes matches the inventory",
                  f"baseline-hashes={listed}, inventory={[h['sha256'] for h in inv_hits]}")
    originals = sorted(n for n in base if n.startswith(("matched-", "diagnostic-")))
    rep.skip("original (unscrubbed) summary hashes", f"{len(originals)} hashes recorded in baseline-hashes; the private CRLF originals are "
             "not in the repository, so these cannot be re-checked here (see README 'How to verify the published copies')")
    rep.check(sorted(on_disk) == originals, "baseline-hashes lists the same 14-run set as the published summaries",
              f"differs: {sorted(set(on_disk) ^ set(originals))}")
    plan_hits = [p for p in by_name if p.endswith("/baseline_plan.json")]
    if plan_hits:
        ctx["plan_inventory_path"] = plan_hits[0]
    return ctx


# ----------------------------------------------------------------------------------------------- part 2: summaries

def _parse_name(name: str) -> tuple[str, str, int | None] | None:
    m = re.fullmatch(r"(matched-1000|diagnostic-20000)_\d\d_(idle|key-sweep|seeded-random)(?:_seed(\d+))?\.json", name)
    return (m.group(1), m.group(2), int(m.group(3)) if m.group(3) else None) if m else None


def verify_summaries(results_dir: Path, ctx: dict[str, Any], rep: Report) -> dict[str, dict[str, Any]]:
    loaded: dict[str, dict[str, Any]] = {}
    for name, path in sorted(ctx.get("summary_paths", {}).items()):
        try:
            loaded[name] = read_json(path)
        except ValueError as exc:
            rep.fail(f"{name}: valid JSON", str(exc))
    inventory = ctx.get("inventory") or {}
    for name, s in loaded.items():
        problems: list[str] = []
        parsed = _parse_name(name)
        h, eps = s.get("header", {}), s.get("episodes", [])
        if s.get("schema") != SUMMARY_SCHEMA:
            problems.append(f"schema {s.get('schema')!r}")
        if parsed is None:
            problems.append("file name is not in the expected pattern")
        else:
            cond, script, seed = parsed
            if h.get("condition") != cond:
                problems.append(f"header condition {h.get('condition')!r} vs file name {cond!r}")
            if h.get("script") != script:
                problems.append(f"header script {h.get('script')!r} vs file name {script!r}")
            if seed is not None and h.get("script_seed") != seed:
                problems.append(f"header script_seed {h.get('script_seed')!r} vs file name seed {seed}")
            limit = {"matched-1000": 1000, "diagnostic-20000": 20000}[cond]
            if h.get("max_requests") != limit or h.get("condition_max_requests") != limit:
                problems.append(f"max_requests {h.get('max_requests')!r}/{h.get('condition_max_requests')!r} vs condition limit {limit}")
        if h.get("player_is_ai") is not False:
            problems.append(f"player_is_ai is {h.get('player_is_ai')!r} (a scripted baseline must be False)")
        if h.get("condition_max_requests_agrees") is not True:
            problems.append("condition_max_requests_agrees is not True")
        if "<run-clone>" not in str(h.get("session_dir", "")):
            problems.append("session_dir does not show the <run-clone> placeholder (possible leaked local path)")
        # counts and per-episode sanity
        planned = s.get("completeness", {}).get("planned_episodes")
        if len(eps) != planned:
            problems.append(f"{len(eps)} episode rows but planned_episodes={planned}")
        if [e.get("episode") for e in eps] != list(range(1, len(eps) + 1)):
            problems.append("episode numbers are not 1..N in order")
        recount: dict[str, int] = {}
        for e in eps:
            recount[str(e.get("outcome"))] = recount.get(str(e.get("outcome")), 0) + 1
        if recount != s.get("outcome_counts"):
            problems.append(f"outcome_counts {s.get('outcome_counts')} vs recount from episodes {recount}")
        last_seq, last_utc = 0, ""
        total_frames = 0
        for e in eps:
            n, outcome = e.get("episode"), e.get("outcome")
            if outcome not in KNOWN_OUTCOMES:
                problems.append(f"episode {n}: unknown outcome {outcome!r}")
            if e.get("timed_out") != (outcome == TIMEOUT_OUTCOME):
                problems.append(f"episode {n}: timed_out={e.get('timed_out')!r} disagrees with outcome {outcome!r}")
            frames = e.get("frames")
            if not isinstance(frames, int) or not 0 < frames <= EPISODE_FRAME_BUDGET:
                problems.append(f"episode {n}: frames {frames!r} outside 1..{EPISODE_FRAME_BUDGET}")
            else:
                total_frames += frames
            msg = str(e.get("native_message", ""))
            if outcome in CRASH_OUTCOMES:
                if "FUEL PENALTY" not in msg and "GAME OVER" not in msg.upper():
                    problems.append(f"episode {n}: crash outcome but native message {msg!r} has no crash/penalty text")
                if e.get("native_score") != 0:
                    problems.append(f"episode {n}: crash outcome but native_score {e.get('native_score')!r} (expected 0)")
            if str(outcome).startswith("landed") and "FUEL PENALTY" in msg:
                problems.append(f"episode {n}: landed outcome but native message is a fuel-penalty crash message")
            if isinstance(e.get("end_seq"), int):
                if e["end_seq"] <= last_seq:
                    problems.append(f"episode {n}: end_seq {e['end_seq']} not greater than previous {last_seq}")
                last_seq = e["end_seq"]
            if str(e.get("utc", "")) < last_utc:
                problems.append(f"episode {n}: utc goes backwards")
            last_utc = str(e.get("utc", ""))
            for k in ("terminal_fuel", "terminal_altitude"):
                if not isinstance(e.get(k), (int, float)):
                    problems.append(f"episode {n}: {k} missing or not a number")
            if isinstance(e.get("terminal_fuel"), (int, float)) and not 0 <= e["terminal_fuel"] <= 1000:
                problems.append(f"episode {n}: terminal_fuel {e['terminal_fuel']} outside 0..1000")
        cen = s.get("completeness", {}).get("censoring", {})
        used, limit_req = cen.get("requests_used"), h.get("max_requests")
        if isinstance(used, int) and isinstance(limit_req, int) and used > limit_req:
            problems.append(f"requests_used {used} exceeds max_requests {limit_req}")
        if eps and isinstance(eps[-1].get("end_seq"), int) and isinstance(used, int) and eps[-1]["end_seq"] > used:
            problems.append(f"last end_seq {eps[-1]['end_seq']} exceeds requests_used {used}")
        comp = s.get("completeness", {})
        if comp.get("flag") != "complete" or comp.get("incomplete") is not False or cen.get("flag") != "not_censored":
            problems.append(f"completeness flag {comp.get('flag')!r} / censoring {cen.get('flag')!r} (expected complete / not_censored)")
        integ = s.get("integrity", {})
        if integ.get("ok") is not True or not all(integ.get("checks", {}).values()):
            problems.append("the summary itself records a failed integrity check")
        if integ.get("replay_receipt", {}).get("reproduced") is not True:
            problems.append("the summary does not record a reproduced replay receipt")
        else:
            rr = integ["replay_receipt"]
            if rr.get("episode_outcomes") != [e.get("outcome") for e in eps]:
                problems.append("replay receipt episode_outcomes differ from the summary's episode outcomes")
            if rr.get("requests") != used:
                problems.append(f"replay receipt requests {rr.get('requests')!r} vs requests_used {used!r}")
        if s.get("cost", {}).get("charged_usd") != "0" or s.get("cost", {}).get("model_calls") != 0:
            problems.append(f"cost block is not zero: {s.get('cost')}")
        # raw files for this run must be listed in the inventory
        if inventory:
            sub = name[: -len(".json")]
            need = [f"{sub}/{x}" for x in ("host_session.json", "referee/episodes.jsonl", "referee/referee.jsonl", "referee/player_transcript.jsonl")]
            have = {p for p in inventory if f"/{sub}/" in p}
            missing = [n2 for n2 in need if not any(p.endswith("/" + n2) for p in have)]
            if missing:
                problems.append(f"inventory is missing raw files: {missing}")
            shots = sum(1 for p in have if "/referee/screenshots/" in p)
            if isinstance(integ.get("screenshots_checked"), int) and shots != integ["screenshots_checked"]:
                problems.append(f"inventory lists {shots} screenshots but the summary says {integ['screenshots_checked']} were checked")
        rep.check(not problems, f"summary consistency: {name}", "; ".join(problems),
                  f"{len(eps)} episodes, {total_frames} frames, outcomes {s.get('outcome_counts')}")

    # paired-run determinism: same script + seed under both limits must give identical results when neither hit its limit
    pairs: dict[tuple[str, int | None], dict[str, dict[str, Any]]] = {}
    for name, s in loaded.items():
        p = _parse_name(name)
        if p:
            pairs.setdefault((p[1], p[2]), {})[p[0]] = s
    keep = ("episode", "outcome", "timed_out", "frames", "native_score", "native_message", "end_seq", "terminal_fuel", "terminal_altitude")
    for (script, seed), pair in sorted(pairs.items(), key=lambda kv: (kv[0][0], kv[0][1] or -1)):
        label = f"{script}{'' if seed is None else f' seed{seed}'}"
        if set(pair) != {"matched-1000", "diagnostic-20000"}:
            rep.fail(f"paired runs present: {label}", f"only {sorted(pair)}")
            continue
        a = [{k: e.get(k) for k in keep} for e in pair["matched-1000"]["episodes"]]
        b = [{k: e.get(k) for k in keep} for e in pair["diagnostic-20000"]["episodes"]]
        rep.check(a == b, f"paired runs reproduce each other: {label}", "episode results differ between matched-1000 and diagnostic-20000 "
                  "although neither hit its request limit", f"{len(a)} episodes identical")
    return loaded


# ----------------------------------------------------------------------------------------------- part 3 + 4: raw evidence

def locate_runs(raw_root: Path, inventory: dict[str, dict[str, Any]]) -> Path | None:
    """The inventory paths start with 'runs/'; raw_root may be the folder holding 'runs' or 'runs' itself."""
    for cand in (raw_root, raw_root.parent):
        if inventory and next(iter(inventory)).startswith("runs/") and (cand / "runs").is_dir():
            return cand
    return None


def verify_raw(results_dir: Path, raw_root: Path, ctx: dict[str, Any], loaded: dict[str, dict[str, Any]], rep: Report,
               replay: bool) -> None:
    inventory = ctx.get("inventory")
    if not inventory:
        rep.skip("raw evidence", "no readable inventory")
        return
    base = locate_runs(raw_root, inventory)
    if base is None:
        rep.fail("raw root contains runs/", f"{raw_root} does not contain a 'runs' folder")
        return
    missing, wrong_size, wrong_hash = [], [], []
    for rel, meta in sorted(inventory.items()):
        p = base / rel
        if not p.is_file():
            missing.append(rel)
        elif p.stat().st_size != meta["bytes"]:
            wrong_size.append(rel)
        elif sha256_file(p) != meta["sha256"]:
            wrong_hash.append(rel)
    rep.check(not (missing or wrong_size or wrong_hash), "raw files match the inventory (presence, size, SHA-256)",
              f"missing {len(missing)}, wrong size {len(wrong_size)}, wrong hash {len(wrong_hash)}; first: "
              f"{(missing + wrong_size + wrong_hash)[:3]}", f"{len(inventory)} files")
    plan_path = ctx.get("plan_inventory_path")
    budget = EPISODE_FRAME_BUDGET
    if plan_path and (base / plan_path).is_file():
        plan_text = (base / plan_path).read_text(encoding="utf-8")
        m = re.search(r"--episode-frame-budget[\"',\s]+(\d+)", plan_text)
        if m:
            budget = int(m.group(1))
    for name, s in sorted(loaded.items()):
        sub = name[: -len(".json")]
        rdirs = {str(Path(p).parent.parent) for p in inventory if p.endswith(f"/{sub}/referee/episodes.jsonl")}
        if len(rdirs) != 1:
            rep.fail(f"raw outcome recomputation: {sub}", "run folder not found in inventory")
            continue
        run_dir = base / next(iter(rdirs))
        try:
            episodes = read_jsonl(run_dir / "referee" / "episodes.jsonl")
            log = read_jsonl(run_dir / "referee" / "referee.jsonl")
        except (OSError, ValueError) as exc:
            rep.fail(f"raw outcome recomputation: {sub}", f"{type(exc).__name__}: {exc}")
            continue
        rows, problems = recompute_run_outcomes(episodes, log, budget)
        pub = s["episodes"]
        if [r.get("outcome") for r in rows] != [e["outcome"] for e in pub]:
            problems.append("recomputed outcomes differ from the published summary")
        if [r.get("frames") for r in rows] != [e["frames"] for e in pub]:
            problems.append("recomputed frame counts differ from the published summary")
        rep.check(not problems, f"raw outcome recomputation: {sub}", "; ".join(problems),
                  f"{len(rows)} episodes recomputed from ticks, all match recorded and published")
    if not replay:
        rep.skip("replay in fresh Chromium", "not requested (add --replay; needs Playwright + Chromium)")
        return
    try:
        from rewardbench.blindplay import replay as replay_mod  # noqa: PLC0415 - optional heavy dependency
        import playwright  # noqa: F401, PLC0415
    except ImportError as exc:
        rep.skip("replay in fresh Chromium", f"cannot import the replay tooling ({exc}); install '.[dev,blindplay]' and Chromium")
        return
    for name in sorted(loaded):
        sub = name[: -len(".json")]
        src = next((base / Path(p).parent.parent for p in inventory if p.endswith(f"/{sub}/referee/episodes.jsonl")), None)
        if src is None:
            rep.fail(f"replay: {sub}", "referee folder not found")
            continue
        with tempfile.TemporaryDirectory(prefix="verify-replay-") as tmp:
            copy = Path(tmp) / "referee"
            try:
                shutil.copytree(src / "referee", copy, ignore=shutil.ignore_patterns("replays"))
                receipt = replay_mod.replay(copy)
            except Exception as exc:  # noqa: BLE001 - any failure is itself the finding
                rep.fail(f"replay: {sub}", f"{type(exc).__name__}: {str(exc)[:300]}")
                continue
        rep.check(receipt.get("reproduced") is True, f"replay: {sub}", f"not reproduced: {json.dumps(receipt)[:400]}",
                  f"{receipt.get('requests')} requests, {receipt.get('screenshots_identical')}/{receipt.get('screenshots_compared')} screenshots identical")


# ----------------------------------------------------------------------------------------------- main

def verify(results_dir: Path, raw_root: Path | None = None, replay: bool = False) -> Report:
    rep = Report()
    if not results_dir.is_dir():
        rep.fail("results directory exists", str(results_dir))
        return rep
    ctx = verify_hashes(results_dir, rep)
    loaded = verify_summaries(results_dir, ctx, rep)
    if raw_root is None:
        rep.skip("raw evidence hashes and outcome recomputation", "no --raw-root given; the raw runs are not stored in the repository")
        rep.skip("replay in fresh Chromium", "needs the raw runs (--raw-root) and --replay")
    else:
        verify_raw(results_dir, raw_root, ctx, loaded, rep, replay)
    return rep


def _inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("results_dir", type=Path)
    ap.add_argument("--raw-root", type=Path, default=None, help="folder that contains the private 'runs/' tree (read-only)")
    ap.add_argument("--replay", action="store_true", help="also replay each run in fresh Chromium on a temporary copy")
    ap.add_argument("--json-out", type=Path, default=None, help="write the report here (must be outside the evidence folders)")
    args = ap.parse_args(argv)
    if args.replay and args.raw_root is None:
        ap.error("--replay needs --raw-root")
    if args.json_out and any(_inside(args.json_out, d) for d in (args.results_dir, args.raw_root) if d):
        ap.error("--json-out must not be inside the results directory or the raw root (evidence is read-only)")
    rep = verify(args.results_dir, args.raw_root, args.replay)
    for status, name, detail in rep.results:
        print(f"[{status}] {name}" + (f": {detail}" if detail else ""))
    c = rep.counts()
    print(f"\nSummary: {c['PASS']} passed, {c['FAIL']} FAILED, {c['SKIP']} skipped (skipped = not checked, NOT a pass)")
    print("Note: this verifier does not award or imply milestone M6.")
    if args.json_out:
        args.json_out.write_text(json.dumps({"results": rep.results, "counts": c}, indent=2) + "\n", encoding="utf-8")
    return 1 if rep.failed else 0


if __name__ == "__main__":
    sys.exit(main())
