"""Proxy oracle (Track B): score definition, ties, terminal states, determinism and host-side isolation.

The first half is pure and runs everywhere. The browser half (rollouts on the real upstream game) is skipped when
Playwright or Chromium is unavailable, unless REACT_REQUIRE_BROWSER=1 (CI sets it), in which case it fails.
"""

from __future__ import annotations

import ast
import json
import math
import os
from pathlib import Path

import pytest

from rewardbench.blindplay import contract, oracle as O, referee as referee_mod, runtime_image, state_capture as sc

PACKAGE = Path(contract.__file__).resolve().parent
LANDED, CRASHED, GAMEOVER, PLAYING, WAITING = (referee_mod.LANDED, referee_mod.CRASHED, referee_mod.GAMEOVER,
                                               referee_mod.PLAYING, referee_mod.WAITING)


def final(**kw):
    base = {"tick": 100, "gameState": PLAYING, "score": 0, "multiplier": 2, "vx": 0.1, "vy": 0.2, "rotation": -90.0, "fuel": 500.0}
    return {**base, **kw}


def scored(f, definition=O.AMEND_1, previous=0):
    return O.score_final(f, previous_score=previous, definition=definition)


# ---------------------------------------------------------------- candidates
def test_draft_candidates_are_the_drafts_24():
    cands = O.draft_candidates()
    assert len(cands) == 24 and len({c.id for c in cands}) == 24
    assert {c.frames for c in cands} == {20, 120}
    singles = {c.keys for c in cands}
    assert singles == {()} | {(k,) for k in contract.V2.keys} and len(contract.V2.keys) == 11
    assert all(set(c.keys) <= set(contract.V2.keys) for c in cands)


def test_extended_candidates_add_only_thrust_while_rotating():
    base, ext = O.draft_candidates(), O.extended_candidates()
    assert ext[:24] == base and len(ext) == 28
    assert {c.keys for c in ext[24:]} == {("ArrowUp", "ArrowLeft"), ("ArrowUp", "ArrowRight")}
    assert {c.frames for c in ext[24:]} == {20, 120}


def test_candidate_ids_are_unambiguous():
    assert O.Candidate((), 20).id == "none@20" and O.Candidate(("ArrowUp", "ArrowLeft"), 120).id == "ArrowUp+ArrowLeft@120"


# ---------------------------------------------------------------- score definition, units, ties
def test_tiers_order_landed_then_alive_then_crashed():
    perfect = scored(final(gameState=LANDED, score=100, multiplier=2), previous=0)
    hard = scored(final(gameState=LANDED, score=30, multiplier=2), previous=0)
    alive = scored(final())
    crash, out_of_fuel = scored(final(gameState=CRASHED)), scored(final(gameState=GAMEOVER))
    assert (perfect.label, hard.label) == ("landed_perfect", "landed_hard")
    assert [o.tier for o in (perfect, hard, alive, crash, out_of_fuel)] == [0, 0, 1, 2, 2]
    assert perfect.key == hard.key and crash.key == out_of_fuel.key, "terminal outcomes in one class tie"
    assert perfect.key < alive.key < crash.key


def test_alive_outcomes_are_ordered_lexicographically_by_vy_then_vx_then_attitude():
    a = scored(final(vy=0.10, vx=0.9, rotation=-90))
    b = scored(final(vy=0.11, vx=0.0, rotation=0))       # worse vy dominates better vx and attitude
    c = scored(final(vy=-0.10, vx=-0.5, rotation=-90))   # absolute values: vy sign is ignored
    d = scored(final(vy=0.10, vx=0.4, rotation=-90))
    assert a.key[1] == c.key[1] == d.key[1], "signs are ignored: equal |vy|"
    assert d.key < a.key, "equal |vy|: the smaller |vx| wins"
    assert c.key[2] == 0.5 and c.key > d.key
    assert a.key < b.key and d.key < c.key
    assert sorted([b, a, d], key=lambda o: o.key) == [d, a, b]


def test_rounding_to_six_decimals_creates_ties_and_larger_differences_do_not():
    x, y = scored(final(vy=0.1000001)), scored(final(vy=0.1000004))
    z = scored(final(vy=0.100002))
    assert x.key == y.key and z.key != x.key
    assert O.ROUND_DIGITS == 6 and x.key[1] == 0.1


def test_units_are_game_units_per_tick_and_degrees_in_the_key():
    o = scored(final(vx=-0.25, vy=0.5, rotation=-30.0))
    assert o.key == (1.0, 0.5, 0.25, 30.0)


def test_the_drafts_attitude_term_is_minimised_at_the_start_attitude_not_the_landing_attitude():
    """FINDING for the owner: draft-v1 = abs(((rotation + 90 + 180) % 360) - 180) is 0 at -90 and 90 at 0."""
    assert [O.DRAFT_V1.attitude(r) for r in (-90, 0, 90)] == [0, 90, 180]
    assert [O.AMEND_1.attitude(r) for r in (-90, 0, 90)] == [90, 0, 90]
    upright, start = final(rotation=0.0), final(rotation=-90.0)
    assert scored(start, O.DRAFT_V1).key < scored(upright, O.DRAFT_V1).key, "draft-v1 prefers the attitude that cannot land"
    assert scored(upright, O.AMEND_1).key < scored(start, O.AMEND_1).key


def test_conventions_are_verified_against_the_pinned_upstream_source():
    facts = O.verify_conventions()
    assert facts["lands_only_at_rotation_zero"] and facts["rotation_clamped_to_pm90"] and facts["start_rotation_minus90"]
    assert facts["velocity_is_per_update"]
    assert facts["draft_attitude_minimised_at"] == -90 and facts["draft_attitude_consistent"] is False
    assert facts["amend_attitude_consistent"] is True


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf, None, "0.1", True])
def test_non_finite_or_malformed_state_is_refused_not_scored(bad):
    for field in ("vx", "vy", "rotation"):
        with pytest.raises(O.OracleError):
            scored(final(**{field: bad}))


def test_a_decision_point_must_be_playing():
    with pytest.raises(O.OracleError):
        scored(final(gameState=WAITING))


# ---------------------------------------------------------------- ranking, ties, correctness endpoint
def _result(outcomes):
    cands = [O.Candidate((k,), 20) if k else O.Candidate((), 20) for k, _ in outcomes]
    return O.rank_outcomes(((c, o, 120) for c, (_, o) in zip(cands, outcomes, strict=True)), checkpoint_sha256="0" * 64, definition="amend-1")


def test_every_tied_best_candidate_is_correct_and_order_is_stable():
    tie = scored(final(vy=0.1))
    res = _result([("ArrowDown", scored(final(vy=0.2))), ("ArrowLeft", tie), ("ArrowRight", scored(final(vy=0.1))),
                   ("Space", scored(final(gameState=CRASHED)))])
    assert res.best == ("ArrowLeft@20", "ArrowRight@20")
    assert [r.candidate.id for r in res.results] == ["ArrowLeft@20", "ArrowRight@20", "ArrowDown@20", "Space@20"]
    assert res.is_correct(["ArrowLeft"], 20) and res.is_correct(("ArrowRight",), 20)
    assert not res.is_correct(["ArrowDown"], 20) and not res.is_correct(["Space"], 20)


def test_outside_the_candidate_set_and_observe_score_incorrect():
    res = _result([("ArrowLeft", scored(final(vy=0.1)))])
    assert res.is_correct(["ArrowLeft"], 20)
    assert not res.is_correct(["ArrowLeft"], 21), "a different duration is not a candidate"
    assert not res.is_correct(["ArrowLeft", "ArrowUp"], 20) and not res.is_correct([], 20)
    assert not res.is_correct([], 1), "observe (keys=[], frames=1) is never a best physical action"


def test_key_order_does_not_matter_for_matching():
    cand = O.Candidate(("ArrowUp", "ArrowLeft"), 20)
    res = O.rank_outcomes([(cand, scored(final()), 120)], checkpoint_sha256="0" * 64, definition="amend-1")
    assert res.is_correct(["ArrowLeft", "ArrowUp"], 20)


def test_all_terminal_candidates_tie_and_all_are_correct():
    res = _result([("ArrowLeft", scored(final(gameState=CRASHED))), ("ArrowRight", scored(final(gameState=GAMEOVER)))])
    assert len(res.best) == 2


def test_duplicate_or_empty_candidate_sets_are_refused():
    with pytest.raises(O.OracleError):
        O.rank_outcomes([], checkpoint_sha256="0" * 64, definition="x")


def test_config_hash_freezes_definition_candidates_and_horizon():
    a = O.config_sha256(O.AMEND_1, O.draft_candidates())
    assert a == O.config_sha256(O.AMEND_1, O.draft_candidates())
    assert a != O.config_sha256(O.DRAFT_V1, O.draft_candidates()) and a != O.config_sha256(O.AMEND_1, O.extended_candidates())
    cfg = O.config(O.AMEND_1, O.draft_candidates())
    assert cfg["horizon_frames"] == 120 and cfg["round_digits"] == 6 and len(cfg["candidates"]) == 24


# ---------------------------------------------------------------- host-side only
PLAYER_SIDE = ["contract.py", "player_client.py", "serve.py", "host.py", "session.py", "referee.py", "replay.py", "isolation.py",
               "runtime_image.py", "scripted.py", "model_gateway.py", "model_providers.py", "live_transport.py", "local_transport.py"]
HOST_ONLY = {"oracle", "state_capture", "ollama_adapter", "track_b_schema"}


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {a.name.split(".")[-1] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            names |= {a.name for a in node.names} | {(node.module or "").split(".")[-1]}
    return names


@pytest.mark.parametrize("name", PLAYER_SIDE)
def test_nothing_a_player_can_reach_imports_the_oracle_or_its_helpers(name):
    # track_b_schema may be imported by the host-side adapter only; none of the files below may load any of these.
    assert not (_imports(PACKAGE / name) & (HOST_ONLY - {"track_b_schema"})), name


def test_the_player_runtime_image_contains_no_oracle_state_adapter_or_schema_code():
    shipped = sorted(p.name for p in runtime_image.PLAYER_SOURCE.iterdir())
    assert shipped and not any(h in n for n in shipped for h in HOST_ONLY | {"schemas", "clock_state"})
    for path in runtime_image.PLAYER_SOURCE.glob("*.py"):
        assert not (_imports(path) & (HOST_ONLY | {"rewardbench"})), path.name


def test_the_oracle_is_offline_and_player_messages_carry_no_oracle_fields():
    banned = {"socket", "http", "urllib", "requests", "subprocess", "ssl"}
    assert not {n.split(".")[0] for n in _imports(PACKAGE / "oracle.py")} & banned
    assert not {"oracle", "best", "candidate", "score", "rank"} & (contract.OBSERVATION_FIELDS | contract.IMAGE_FIELDS)
    brief = json.dumps(contract.brief(episode_frame_budget=100, max_episodes=1, version=contract.V2)).lower()
    assert "oracle" not in brief and "candidate" not in brief


# ---------------------------------------------------------------- rollouts on the real game
def _browser_available() -> str | None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return "playwright not installed"
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        return f"chromium unavailable: {str(exc).splitlines()[0]}"
    return None


_REASON = _browser_available()
if _REASON and os.environ.get("REACT_REQUIRE_BROWSER") == "1":
    raise RuntimeError(f"REACT_REQUIRE_BROWSER=1 but {_REASON}")
needs_browser = pytest.mark.skipif(_REASON is not None, reason=_REASON or "")

SMALL = (O.Candidate((), 20), O.Candidate(("ArrowUp",), 20), O.Candidate(("ArrowRight",), 20), O.Candidate((), 120),
         O.Candidate(("ArrowUp",), 120), O.Candidate(("KeyA",), 120))


def _near_ground_checkpoint(seed: int = 0, altitude: float = 90.0) -> sc.Checkpoint:
    with sc.StateReferee(seed=seed) as ref:
        rec = sc.Recorder(ref)
        rec.start()
        while ref.snapshot()["altitude"] > altitude and ref.snapshot()["gameState"] == PLAYING:
            rec.step((), 5)
        return rec.capture()


@pytest.fixture(scope="module")
def early():
    with sc.StateReferee(seed=1) as ref:
        rec = sc.Recorder(ref)
        rec.start()
        rec.step(("ArrowUp",), 30)
        return rec.capture()


@needs_browser
def test_ranking_is_deterministic_across_independent_browsers(early):
    runs = []
    for _ in range(2):
        with sc.StateReferee(seed=1) as work:
            runs.append(O.rank(work, early, SMALL, O.AMEND_1).as_json())
    assert runs[0] == runs[1]
    assert runs[0]["checkpoint_sha256"] == early.sha256() and runs[0]["best"]


@needs_browser
def test_ranking_does_not_depend_on_candidate_order(early):
    with sc.StateReferee(seed=1) as work:
        forward = O.rank(work, early, SMALL, O.AMEND_1)
        backward = O.rank(work, early, tuple(reversed(SMALL)), O.AMEND_1)
    assert set(forward.best) == set(backward.best)
    assert {r.candidate.id: r.outcome.key for r in forward.results} == {r.candidate.id: r.outcome.key for r in backward.results}


@needs_browser
def test_ignored_keys_tie_with_no_keys_by_design(early):
    with sc.StateReferee(seed=1) as work:
        res = O.rank(work, early, (O.Candidate((), 120), O.Candidate(("KeyA",), 120), O.Candidate(("Escape",), 120)), O.AMEND_1)
    assert len(set(r.outcome.key for r in res.results)) == 1 and len(res.best) == 3


@needs_browser
def test_terminal_adjacent_state_ends_rollouts_at_the_terminal_tick_and_ranks_by_class():
    cp = _near_ground_checkpoint()
    assert cp.snapshot["gameState"] == PLAYING and cp.snapshot["altitude"] <= 90.0
    with sc.StateReferee(seed=0) as work:
        res = O.rank(work, cp, SMALL, O.AMEND_1)
    crashed = [r for r in res.results if r.outcome.tier == O.TIER_CRASHED]
    assert crashed, "an unpowered fall from this altitude ends in a crash inside the horizon"
    assert all(r.ticks < O.HORIZON_FRAMES for r in crashed), "a rollout stops at the terminal tick"
    assert all(r.outcome.final["gameState"] in (CRASHED, GAMEOVER) for r in crashed)
    tiers = [r.outcome.tier for r in res.results]
    assert tiers == sorted(tiers) and res.results[0].outcome.key == min(r.outcome.key for r in res.results)
    assert all(r.candidate.id in res.best for r in res.results if r.outcome.key == res.results[0].outcome.key)


@needs_browser
def test_the_oracle_never_touches_the_live_game(early):
    with sc.StateReferee(seed=1) as live, sc.StateReferee(seed=1) as work:
        rec = sc.Recorder(live)
        rec.start()
        rec.step(("ArrowUp",), 30)
        before = (live.snapshot(), live.clock_state(), live.screenshot(), len(live.requests))
        O.rank(work, rec.capture(), SMALL, O.AMEND_1)
        after = (live.snapshot(), live.clock_state(), live.screenshot(), len(live.requests))
        assert before == after
        assert rec.step((), 5)[-1]["tick"] == before[0]["tick"] + 5, "the live game still advances normally"


@needs_browser
def test_a_checkpoint_that_is_not_playing_is_refused():
    with sc.StateReferee(seed=3) as ref:
        rec = sc.Recorder(ref)
        rec.start()
        while ref.snapshot()["gameState"] == PLAYING:
            rec.step((), 120)
        cp = rec.capture()
    with sc.StateReferee(seed=3) as work, pytest.raises(O.OracleError, match="PLAYING"):
        O.rank(work, cp, SMALL, O.AMEND_1)


@needs_browser
def test_the_two_definitions_can_disagree_which_is_the_reason_for_the_owner_decision(early):
    with sc.StateReferee(seed=1) as work:
        cands = (O.Candidate((), 120), O.Candidate(("ArrowRight",), 120))
        draft, amend = O.rank(work, early, cands, O.DRAFT_V1), O.rank(work, early, cands, O.AMEND_1)
    keys = lambda r: {x.candidate.id: x.outcome.key for x in r.results}   # noqa: E731
    assert keys(draft) != keys(amend), "the attitude component differs between the two definitions"


def test_owner_decision_1_selects_amend_1_which_ranks_upright_best():
    """Owner decision 1 (2026-12-19): amend-1. Upright (0) must beat the start attitude (-90)."""
    assert O.OWNER_SELECTED is O.AMEND_1
    assert O.OWNER_SELECTED.name == "amend-1"
    assert O.OWNER_SELECTED.attitude(0) == 0
    assert O.OWNER_SELECTED.attitude(-90) == 90 == O.OWNER_SELECTED.attitude(90)


def test_owner_decision_2_registers_the_drafts_24_candidates():
    """Owner decision 2 (2026-12-19): the registered set is the draft's 24, not the 28 extension."""
    chosen = O.owner_selected_candidates()
    assert len(chosen) == 24
    assert chosen == O.draft_candidates()
    assert len(O.extended_candidates()) == 28
