"""scripts/check_hud_agreement.py against the real upstream game in headless Chromium (scripted input, NOT AI)."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
from pathlib import Path

import pytest

from rewardbench.blindplay import referee as referee_mod, session as session_mod

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_hud_agreement.py"
spec = importlib.util.spec_from_file_location("check_hud_agreement", SCRIPT)
hud_check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hud_check)


@pytest.fixture(scope="module")
def recorded(tmp_path_factory) -> Path:
    """Episode 1 falls untouched and crashes; episode 2 too. A second session (`timeout`) runs out of frames."""
    try:
        with referee_mod.Referee():
            pass
    except Exception as exc:  # noqa: BLE001
        if os.environ.get("REACT_REQUIRE_BROWSER") == "1":
            raise
        pytest.skip(f"chromium unavailable: {str(exc).splitlines()[0]}")
    root = tmp_path_factory.mktemp("hud")
    for name, keys, budget in (("crash", [], 8000), ("timeout", ["ArrowUp"], 62)):
        with session_mod.Session(root / name, episode_frame_budget=budget, max_episodes=2, player_label="pytest (NOT AI)",
                                 player_is_ai=False, keyset="keyset.v2") as s:
            while not s.session_over:
                assert "error" not in s.handle({"tool": "act", "keys": keys, "frames": 120})
    return root


def _files(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob("*") if p.is_file()}


@pytest.mark.parametrize("name,outcome", [("crash", "crashed"), ("timeout", "frame_budget_exhausted")])
def test_the_real_games_screen_agrees_with_the_referee(recorded, tmp_path, name, outcome):
    before = _files(recorded / name)
    assert hud_check.main([str(recorded / name), "--json", str(tmp_path / "out.json")]) == 0
    result = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    assert [e["outcome"] for e in result["episodes"]] == [outcome, outcome]
    assert all(e["hud"]["fuel"].isdigit() for e in result["episodes"])
    assert _files(recorded / name) == before       # the evidence folder is untouched


def test_an_edited_outcome_is_caught(recorded, tmp_path):
    copy = tmp_path / "edited"
    shutil.copytree(recorded / "crash", copy)
    path = copy / "episodes.jsonl"
    path.write_text(path.read_text(encoding="utf-8").replace('"outcome": "crashed"', '"outcome": "landed_perfect"', 1),
                    encoding="utf-8")
    result = hud_check.check(copy)
    assert not result["ok"] and not result["replay_reproduced"]
    assert [e["agrees"] for e in result["episodes"]] == [False, True]
    assert "landed_perfect" in result["episodes"][0]["problems"][0]


def test_a_missing_screenshot_is_a_finding_not_a_crash(recorded, tmp_path):
    copy = tmp_path / "damaged"
    shutil.copytree(recorded / "crash", copy)
    next((copy / "screenshots").glob("*.png")).unlink()
    result = hud_check.check(copy)
    assert not result["ok"] and "error" in result["replay_receipt"]
