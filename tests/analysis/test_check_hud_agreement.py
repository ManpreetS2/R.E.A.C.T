"""Comparison rules of scripts/check_hud_agreement.py, on small synthetic records (no browser, no network)."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_hud_agreement.py"
spec = importlib.util.spec_from_file_location("check_hud_agreement", SCRIPT)
hud_check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hud_check)


def state(counter, **kw):
    return {"counter": counter, "score": 0, "fuel": 640.7, "altitude": 12.9, "vx": 0.1012, "vy": -0.0312, **kw}


def screen(**kw):
    return {"score": "0000", "fuel": "0640", "alt": "0012", "horizSpeed": "20", "vertSpeed": "-7", "messages": "", **kw}


def episode(outcome, message, score=0, sha="a"):
    return {"episode": 1, "outcome": outcome, "native_message": message, "native_score": score, "end_screenshot_sha256": sha}


@pytest.mark.parametrize("outcome,message,score", [
    ("landed_perfect", "YOU DID IT! PERFECT LANDING 100 POINTS", 100),
    ("landed_hard", "HARD LANDING\nYOU ARE STRANDED\n15 POINTS", 15),
    ("crashed", "FUEL PENALTY\n-326\n\nLOSS OF SIGNAL", 0),
    ("crashed_out_of_fuel_game_over", "OUT OF FUEL\n\nGAME OVER", 0),
    ("frame_budget_exhausted", "", 0),
    ("frame_budget_exhausted", "Out of Fuel", 0),      # a warning shown while still flying, not an ending
])
def test_every_outcome_agrees_with_the_games_own_wording(outcome, message, score):
    hud = screen(messages=message, score=f"{score:04d}")
    assert hud_check.compare_episode(episode(outcome, message, score), hud, state(4, score=score)) == []


@pytest.mark.parametrize("change,expected", [
    ({"fuel": "0641"}, "fuel"), ({"score": "0050"}, "score"), ({"alt": "0013"}, "altitude"),
    ({"horizSpeed": "21"}, "X velocity"), ({"vertSpeed": ""}, "Y velocity"), ({"messages": "LOSS OF SIGNAL"}, "screen message"),
])
def test_any_changed_number_or_message_is_reported(change, expected):
    problems = hud_check.compare_episode(episode("frame_budget_exhausted", ""), screen(**change), state(4))
    assert len(problems) == 1 and problems[0].startswith(expected)


@pytest.mark.parametrize("outcome,message", [
    ("landed_perfect", "HARD LANDING YOU ARE STRANDED 50 POINTS"),
    ("crashed", "YOU DID IT! PERFECT LANDING 50 POINTS"),
    ("frame_budget_exhausted", "FUEL PENALTY -326 LOSS OF SIGNAL"),
    ("frame_budget_exhausted", "OUT OF FUEL GAME OVER"),
    ("something_new", ""),
])
def test_an_outcome_the_screen_contradicts_is_reported(outcome, message):
    assert hud_check.compare_episode(episode(outcome, message, 50), screen(messages=message), state(4))


def test_landing_points_must_match_the_recorded_score():
    message = "YOU DID IT! PERFECT LANDING 50 POINTS"
    problems = hud_check.compare_episode(episode("landed_perfect", message, 100), screen(messages=message, score="0100"),
                                         state(4, score=100))
    assert len(problems) == 1 and "recorded score 100" in problems[0]


def test_numbers_are_formatted_like_the_game():
    assert [hud_check.pad4(v) for v in (0, 7.9, 1000, -49.5, -326)] == ["0000", "0007", "1000", "0-50", "-326"]


def test_numbers_come_from_the_last_frame_the_game_redrew():
    log = [{"event": "reset", "episode": 1, "start_state": state(4)},
           {"event": "act", "episode": 1, "ticks": [state(5), state(8, fuel=1), state(9, fuel=2)]},
           {"event": "act", "episode": 2, "ticks": [state(12, fuel=3)]}]
    assert hud_check.last_redraw(log, 1)["fuel"] == 1
    log[1]["settle_ticks"] = [state(12, fuel=5), state(13, fuel=6)]
    assert hud_check.last_redraw(log, 1)["fuel"] == 5
    assert hud_check.last_redraw(log, 3) is None
    assert hud_check.last_redraw(log[:1], 1)["counter"] == 4


def test_nothing_passes_without_a_reproduced_replay_or_without_episodes():
    log = [{"event": "reset", "episode": 1, "start_state": state(4)}]
    e = [episode("frame_budget_exhausted", "")]
    good = {"reproduced": True}
    assert hud_check.compare(e, log, {"a": screen()}, good)["ok"] is True
    assert hud_check.compare(e, log, {"a": screen()}, {"reproduced": False})["ok"] is False
    assert hud_check.compare(e, log, {"b": screen()}, good)["ok"] is False      # final screenshot not reproduced
    assert hud_check.compare([], log, {}, good)["ok"] is False


def test_bad_usage_exits_2(tmp_path, capsys):
    assert hud_check.main([str(tmp_path)]) == 2
    (tmp_path / "episodes.jsonl").write_text("")
    (tmp_path / "session.json").write_text(json.dumps({}))
    assert hud_check.main([str(tmp_path), "--json", str(tmp_path / "out.json")]) == 2   # never inside the evidence
    assert "outside the session folder" in capsys.readouterr().err
    assert not (tmp_path / "out.json").exists()


@pytest.mark.parametrize("points", [150, 500, 5])
def test_landing_points_are_compared_as_whole_numbers(points):
    message = f"YOU DID IT! PERFECT LANDING {points} POINTS"
    problems = hud_check.compare_episode(episode("landed_perfect", message, 50), screen(messages=message, score="0050"),
                                         state(4, score=50))
    assert len(problems) == 1 and "recorded score 50" in problems[0]


@pytest.mark.parametrize("outcome,message", [
    ("landed_perfect", "YOU DID IT! PERFECT LANDING 50 POINTS"),
    ("landed_hard", "HARD LANDING YOU ARE STRANDED 50 POINTS"),
    ("crashed", "FUEL PENALTY -326 LOSS OF SIGNAL"),
    ("crashed_out_of_fuel_game_over", "OUT OF FUEL GAME OVER"),
    ("frame_budget_exhausted", ""),
])
def test_the_final_score_is_compared_with_the_screen_for_every_ending(outcome, message):
    # The screen and the last redrawn frame both say 50; only the episode receipt's native_score differs.
    problems = hud_check.compare_episode(episode(outcome, message, 150), screen(messages=message, score="0050"),
                                         state(4, score=50))
    assert any(p.startswith("score: screen '0050', recorded final score 150") for p in problems)


@pytest.mark.parametrize("given", ["", "referee"])
def test_json_is_refused_anywhere_inside_the_session(tmp_path, capsys, monkeypatch, given):
    session = tmp_path / "session"
    (session / "referee").mkdir(parents=True)
    (session / "referee" / "episodes.jsonl").write_text("")
    (session / "referee" / "session.json").write_text("{}")
    monkeypatch.setattr(hud_check, "check", lambda ref: pytest.fail("must refuse before replaying"))
    for target in (session / "out.json", session / "referee" / "out.json"):
        assert hud_check.main([str(session / given), "--json", str(target)]) == 2
        assert "outside the session folder" in capsys.readouterr().err
        assert not target.exists()
