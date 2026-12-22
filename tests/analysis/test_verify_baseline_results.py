"""Tests for scripts/verify_baseline_results.py using tiny synthetic fixtures (no real evidence, no browser, no network)."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "verify_baseline_results.py"
spec = importlib.util.spec_from_file_location("verify_baseline_results", SCRIPT)
vbr = importlib.util.module_from_spec(spec)
sys.modules["verify_baseline_results"] = vbr
spec.loader.exec_module(vbr)

CONDS = {"matched-1000": 1000, "diagnostic-20000": 20000}
RUN_BASE = "runs/blind-visual/baselines-test"


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def jl(rows) -> bytes:
    return "".join(json.dumps(r) + "\n" for r in rows).encode()


def tick(state, score=0, fuel=500.0, alt=3.0, mult=0):
    return {"gameState": state, "score": score, "fuel": fuel, "altitude": alt, "multiplier": mult}


def make_episode_logs(n_eps=2):
    """Two acts per episode; episode 1 crashes, episode 2 crashes."""
    log, eps, seq = [], [], 0
    for ep in range(1, n_eps + 1):
        log.append({"event": "act", "episode": ep, "ticks": [tick(1)] * 4})
        last = tick(3, fuel=400.0 + ep)
        log.append({"event": "act", "episode": ep, "ticks": [tick(1)] * 2 + [last]})
        seq += 2
        eps.append({"episode": ep, "outcome": "crashed", "frames": 7, "terminal_tick_state": last, "native_score": 0,
                    "native_message": "FUEL PENALTY\n-300\n\nLOSS OF SIGNAL", "end_seq": seq, "utc": f"2026-12-19T00:00:0{ep}+00:00"})
    return log, eps


def summary_for(cond, script, eps, requests):
    rows = [{"episode": e["episode"], "outcome": e["outcome"], "timed_out": False, "frames": e["frames"], "native_score": 0,
             "native_message": e["native_message"], "end_seq": e["end_seq"], "utc": e["utc"],
             "terminal_fuel": e["terminal_tick_state"]["fuel"], "terminal_altitude": 3.0} for e in eps]
    return {"schema": vbr.SUMMARY_SCHEMA,
            "header": {"player_is_ai": False, "script": script, "script_seed": 0, "condition": cond, "max_requests": CONDS[cond],
                       "condition_max_requests": CONDS[cond], "condition_max_requests_agrees": True,
                       "session_dir": f"<run-clone>\\runs\\x\\{cond}"},
            "episodes": rows, "outcome_counts": {"crashed": len(rows)},
            "completeness": {"planned_episodes": len(rows), "flag": "complete", "incomplete": False,
                             "censoring": {"flag": "not_censored", "requests_used": requests}},
            "integrity": {"ok": True, "checks": {"a": True}, "screenshots_checked": 0,
                          "replay_receipt": {"reproduced": True, "requests": requests, "episode_outcomes": [r["outcome"] for r in rows]}},
            "cost": {"charged_usd": "0", "model_calls": 0}}


@pytest.fixture()
def world(tmp_path):
    """results dir + raw root for an 'idle' pair of runs. Returns (results_dir, raw_root)."""
    results, raw = tmp_path / "results", tmp_path / "private"
    (results / "summaries").mkdir(parents=True)
    inv_files = {}

    def put_raw(rel, data):
        p = raw / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        inv_files[rel] = {"path": rel, "bytes": len(data), "sha256": sha(data)}

    put_raw(f"{RUN_BASE}/baseline_plan.json", b'{"host_args": ["--episode-frame-budget", "8000"]}')
    put_raw(f"{RUN_BASE}/baseline_run_log.json", b"{}")
    pub_lines, base_lines = [], []
    for i, cond in enumerate(CONDS, 1):
        sub = f"{cond}_01_idle"
        log, eps = make_episode_logs()
        put_raw(f"{RUN_BASE}/{sub}/host_session.json", b"{}")
        put_raw(f"{RUN_BASE}/{sub}/referee/episodes.jsonl", jl(eps))
        put_raw(f"{RUN_BASE}/{sub}/referee/referee.jsonl", jl(log))
        put_raw(f"{RUN_BASE}/{sub}/referee/player_transcript.jsonl", b"")
        text = (json.dumps(summary_for(cond, "idle", eps, 5), indent=1) + "\n").encode()
        (results / "summaries" / f"{sub}.json").write_bytes(text)
        pub_lines.append(f"{sha(text)}  {sub}.json")
        base_lines.append(f"{sha(text + b' ')}  {sub}.json")  # the 'original' hash; not checkable here
    inv = {"root_directory": "runs", "file_count": len(inv_files), "total_bytes": sum(f["bytes"] for f in inv_files.values()),
           "files": sorted(inv_files.values(), key=lambda f: f["path"])}
    inv_bytes = json.dumps(inv, indent=1).encode()
    (results / "baseline-inventory-t.json").write_bytes(inv_bytes)
    plan, runlog = inv_files[f"{RUN_BASE}/baseline_plan.json"], inv_files[f"{RUN_BASE}/baseline_run_log.json"]
    base_lines += [f"{plan['sha256']}  baseline_plan.json", f"{runlog['sha256']}  baseline_run_log.json", f"{sha(inv_bytes)}  baseline-inventory-t.json"]
    (results / "published-summary-hashes-t.txt").write_text("\n".join(pub_lines) + "\n")
    (results / "baseline-hashes-t.txt").write_text("\n".join(base_lines) + "\n")
    return results, raw


def failed(rep):
    return [(n, d) for s, n, d in rep.results if s == "FAIL"]


def snapshot(*roots):
    return {str(p): (sha(p.read_bytes()), p.stat().st_mtime_ns) for r in roots for p in sorted(r.rglob("*")) if p.is_file()}


def test_clean_fixture_passes_everything_checkable(world):
    results, raw = world
    rep = vbr.verify(results, raw)
    assert failed(rep) == []
    names = [n for s, n, _ in rep.results if s == "PASS"]
    assert any("raw outcome recomputation" in n for n in names) and any("paired runs" in n for n in names)
    skips = [n for s, n, _ in rep.results if s == "SKIP"]
    assert "original (unscrubbed) summary hashes" in skips and "replay in fresh Chromium" in skips


def test_verifier_is_strictly_read_only(world):
    results, raw = world
    before = snapshot(results, raw)
    vbr.verify(results, raw)
    assert snapshot(results, raw) == before


def test_json_out_inside_evidence_is_refused(world):
    results, raw = world
    with pytest.raises(SystemExit):
        vbr.main([str(results), "--raw-root", str(raw), "--json-out", str(results / "out.json")])
    assert not (results / "out.json").exists()
    assert vbr.main([str(results), "--json-out", str(results.parent / "ok.json")]) == 0


def test_tampered_published_summary_is_caught(world):
    results, _ = world
    f = next((results / "summaries").glob("matched*.json"))
    f.write_bytes(f.read_bytes().replace(b"LOSS OF SIGNAL", b"LOSS OF SIGNAL!"))
    names = [n for n, _ in failed(vbr.verify(results))]
    assert "every published summary's SHA-256 matches published-summary-hashes" in names


def test_inventory_crlf_variant_is_accepted_but_flagged(world):
    results, _ = world
    inv = next(results.glob("baseline-inventory-*.json"))
    crlf = inv.read_bytes().replace(b"\n", b"\r\n")
    # record the CRLF form's hash, store the LF form (what Git does)
    hashes = next(results.glob("baseline-hashes-*.txt"))
    lines = [ln for ln in hashes.read_text().splitlines() if not ln.endswith("baseline-inventory-t.json")]
    hashes.write_text("\n".join(lines + [f"{sha(crlf)}  baseline-inventory-t.json"]) + "\n")
    rep = vbr.verify(results)
    assert failed(rep) == []
    assert any("only after restoring Windows line endings" in n for _, n, _ in rep.results)


def test_inventory_hash_really_wrong_fails(world):
    results, _ = world
    inv = next(results.glob("baseline-inventory-*.json"))
    inv.write_bytes(inv.read_bytes() + b" ")
    assert any("inventory file SHA-256" in n for n, _ in failed(vbr.verify(results)))


def _rewrite_summary(results, name, mutate):
    """Edit a summary AND keep the published-hash file consistent, so only the consistency check can notice."""
    path = results / "summaries" / name
    data = json.loads(path.read_text())
    mutate(data)
    new = (json.dumps(data, indent=1) + "\n").encode()
    path.write_bytes(new)
    hf = next(results.glob("published-summary-hashes-*.txt"))
    hf.write_text("".join(f"{sha(new)}  {name}\n" if ln.endswith(name) else ln + "\n" for ln in hf.read_text().splitlines()))


@pytest.mark.parametrize("label,mutate", [
    ("count mismatch", lambda d: d["outcome_counts"].update(crashed=1)),
    ("landed with fuel-penalty message", lambda d: d["episodes"][0].update(outcome="landed_hard")),
    ("frames over budget", lambda d: d["episodes"][0].update(frames=9000)),
    ("crash with nonzero score", lambda d: d["episodes"][0].update(native_score=50)),
    ("end_seq not increasing", lambda d: d["episodes"][1].update(end_seq=1)),
    ("leaked local path", lambda d: d["header"].update(session_dir="C:\\Users\\someone\\runs")),
    ("AI flag set", lambda d: d["header"].update(player_is_ai=True)),
    ("replay not reproduced", lambda d: d["integrity"]["replay_receipt"].update(reproduced=False)),
    ("cost not zero", lambda d: d["cost"].update(charged_usd="1.50")),
])
def test_summary_inconsistencies_are_reported(world, label, mutate):
    results, _ = world
    _rewrite_summary(results, "matched-1000_01_idle.json", mutate)
    bad = failed(vbr.verify(results))
    assert any(n == "summary consistency: matched-1000_01_idle.json" for n, _ in bad), label


def test_paired_runs_that_disagree_are_reported(world):
    results, _ = world
    _rewrite_summary(results, "matched-1000_01_idle.json", lambda d: d["episodes"][0].update(terminal_fuel=1.0))
    assert any(n.startswith("paired runs reproduce each other") for n, _ in failed(vbr.verify(results)))


def _tamper_raw(raw, rel_suffix, fn):
    p = next(raw.rglob(rel_suffix))
    p.write_bytes(fn(p.read_bytes()))


def test_raw_file_changed_after_inventory_is_caught(world):
    results, raw = world
    _tamper_raw(raw, "matched-1000_01_idle/host_session.json", lambda b: b + b" ")
    assert any(n.startswith("raw files match the inventory") for n, _ in failed(vbr.verify(results, raw)))


def test_recomputed_outcome_disagreeing_with_recorded_is_caught(world):
    """Terminal tick says LANDED hard, but the record (and summary) say crashed. Inventory is refreshed so only the outcome check can notice."""
    results, raw = world
    log_path = next(raw.rglob("matched-1000_01_idle/referee/referee.jsonl"))
    rows = [json.loads(x) for x in log_path.read_text().splitlines()]
    rows[1]["ticks"][-1]["gameState"] = 2  # LANDED instead of CRASHED, not perfect (score 0, no multiplier)
    log_path.write_bytes(jl(rows))
    inv_path = next(results.glob("baseline-inventory-*.json"))
    inv = json.loads(inv_path.read_text())
    for f in inv["files"]:
        if f["path"].endswith("matched-1000_01_idle/referee/referee.jsonl"):
            f["sha256"], f["bytes"] = sha(log_path.read_bytes()), log_path.stat().st_size
    inv_bytes = json.dumps(inv, indent=1).encode()
    inv_path.write_bytes(inv_bytes)
    hf = next(results.glob("baseline-hashes-*.txt"))
    hf.write_text("".join(f"{sha(inv_bytes)}  baseline-inventory-t.json\n" if ln.endswith("baseline-inventory-t.json") else ln + "\n"
                          for ln in hf.read_text().splitlines()))
    bad = dict(failed(vbr.verify(results, raw)))
    assert "raw outcome recomputation: matched-1000_01_idle" in bad
    assert "recomputed 'landed_hard'" in bad["raw outcome recomputation: matched-1000_01_idle"]


def test_classify_matches_the_repository_referee_rules():
    assert vbr.classify(tick(2, score=100, mult=2)) == "landed_perfect"
    assert vbr.classify(tick(2, score=40, mult=2)) == "landed_hard"
    assert vbr.classify(tick(2, score=50, mult=0)) == "landed_hard"
    assert vbr.classify(tick(3)) == "crashed"
    assert vbr.classify(tick(4)) == "crashed_out_of_fuel_game_over"
    with pytest.raises(ValueError):
        vbr.classify(tick(1))


def test_timeout_and_early_terminal_are_recomputed():
    ticks = [tick(1)] * 10
    eps = [{"episode": 1, "outcome": "frame_budget_exhausted", "frames": 10, "native_score": 0, "terminal_tick_state": ticks[-1]}]
    rows, problems = vbr.recompute_run_outcomes(eps, [{"event": "act", "episode": 1, "ticks": ticks}], frame_budget=10)
    assert problems == [] and rows[0]["outcome"] == "frame_budget_exhausted"
    _, problems = vbr.recompute_run_outcomes(eps, [{"event": "act", "episode": 1, "ticks": ticks}], frame_budget=50)
    assert any("before the 50-frame budget" in p for p in problems)
    early = [tick(1), tick(3), tick(1)]
    _, problems = vbr.recompute_run_outcomes([{"episode": 1, "outcome": "unfinished", "frames": 3, "native_score": 0}],
                                             [{"event": "act", "episode": 1, "ticks": early}], frame_budget=50)
    assert any("terminal state appears at tick 2" in p for p in problems)


def test_replay_skips_cleanly_without_playwright(world, monkeypatch):
    results, raw = world
    monkeypatch.setitem(sys.modules, "playwright", None)  # "import playwright" now fails, installed or not
    rep = vbr.verify(results, raw, replay=True)
    assert failed(rep) == []
    assert any(s == "SKIP" and n == "replay in fresh Chromium" for s, n, _ in rep.results)


def test_committed_baseline_results_verify_as_checked_out():
    """CI runs this on Windows too, where Git converts line endings unless .gitattributes says otherwise."""
    results = SCRIPT.parents[1] / "baseline-results" / "2026-12-18-ba902d95"
    assert failed(vbr.verify(results)) == []
