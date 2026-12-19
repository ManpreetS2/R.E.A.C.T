"""State capture and restoration (Track B), proven against the pinned upstream game in headless Chromium.

The claim under test: restoring a checkpoint and stepping on gives the same ticks, state, clock/RNG state and pixels as
one uninterrupted run from the start, for many seeds, frame counts and boundary cases; and the restore check has the
power to notice when it is wrong (negative controls). Skipped when Playwright or Chromium is unavailable, unless
REACT_REQUIRE_BROWSER=1 (CI sets it), in which case a missing browser fails.
"""

from __future__ import annotations

import hashlib
import json
import os
import random

import pytest

from rewardbench.blindplay import contract, referee as referee_mod, state_capture as sc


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
pytestmark = pytest.mark.skipif(_REASON is not None, reason=_REASON or "")

KEYS = contract.V2.keys
FRAME_COUNTS = (1, 2, 3, 19, 20, 21, 60, 119, 120)   # includes both oracle durations and the 1 / 120 contract limits


def _script(rng: random.Random, n: int) -> list[tuple[tuple[str, ...], int]]:
    return [(tuple(rng.sample(KEYS, rng.choice((0, 0, 1, 1, 2, 3)))), rng.choice(FRAME_COUNTS)) for _ in range(n)]


def _shot(ref) -> str:
    return hashlib.sha256(ref.screenshot()).hexdigest()


def _drive(rec: sc.Recorder, steps, *, stop: bool = True) -> list:
    """Run steps; per step keep (ticks, screenshot hash) so any divergence is localised."""
    out = []
    for keys, frames in steps:
        ticks = rec.step(keys, frames, stop_on_terminal=stop)
        out.append((ticks, _shot(rec.ref)))
    return out


def _same_state(a: sc.Checkpoint, b: sc.Checkpoint) -> None:
    for name in ("tick_count", "tick_digest", "snapshot", "clock", "screenshot_sha256"):
        assert getattr(a, name) == getattr(b, name), name


# ---------------------------------------------------------------- the accessor does not change the game
def test_state_clock_is_inert_and_has_exactly_one_splice_point():
    with sc.StateReferee(seed=5) as a, referee_mod.Referee(seed=5) as b:
        assert a.reset() == b.reset()
        for keys, frames in [(("ArrowUp",), 40), (("ArrowLeft", "ArrowUp"), 25), ((), 120), (("Space",), 7)]:
            assert a.run(keys, frames) == b.run(keys, frames)
        assert a.screenshot() == b.screenshot()
        assert a.snapshot() == b.snapshot()
        assert a.state_clock_sha256 != a.clock_sha256, "the variant must record that it is a different shim"
    text = referee_mod.CLOCK_JS.read_text(encoding="utf-8")
    assert text.count(sc._SPLICE_MARKER) == 1
    assert "__reactClockState" not in text, "the pristine shim used for the official baselines is unchanged"


def test_snapshot_units_are_per_update_and_start_attitude_is_minus_90():
    with sc.StateReferee(seed=0) as ref:
        start = ref.reset()
        assert (start["gameState"], start["rotation"]) == (referee_mod.PLAYING, -90)
        t1, t2 = ref.run([], 1), ref.run([], 1)
        a, b = t1[0], t2[0]
        assert b["tick"] == a["tick"] + 1
        assert b["vy"] - a["vy"] == pytest.approx(0.0005, abs=1e-12), "gravity is 0.0005 per update"
        assert b["y"] - a["y"] == pytest.approx(b["vy"] - 0.0005, abs=1e-9), "position moves by the velocity before gravity"
        assert b["vx"] / a["vx"] == pytest.approx(0.9997, abs=1e-9), "horizontal drag is 0.9997 per update"


# ---------------------------------------------------------------- restore equals replay from the start
@pytest.mark.parametrize("seed", [0, 1, 7, 12345, 2**32 - 1])
def test_restore_then_step_equals_continuous_replay(seed):
    rng = random.Random(seed)
    steps = _script(rng, 10)
    split = rng.randrange(0, len(steps) + 1)          # 0 = checkpoint at the episode start; len = at the very end
    with sc.StateReferee(seed=seed) as live:
        rec = sc.Recorder(live)
        rec.start()
        _drive(rec, steps[:split])
        checkpoint = rec.capture()
        continued = _drive(rec, steps[split:])        # the uninterrupted run keeps going from the capture point
        final_live = rec.capture()
    with sc.StateReferee(seed=seed) as other:
        restored = sc.restore(other, checkpoint)
        _same_state(restored.capture(), checkpoint)
        assert _drive(restored, steps[split:]) == continued, "restore-then-step diverged from the continuous run"
        _same_state(restored.capture(), final_live)


def test_many_seeds_and_scripts_never_diverge():
    """A wider sweep than the parametrised cases: 12 seeds x random scripts and split points."""
    for seed in range(100, 112):
        rng = random.Random(seed)
        steps, split = _script(rng, 6), rng.randrange(0, 7)
        with sc.StateReferee(seed=seed) as ref:
            rec = sc.Recorder(ref)
            rec.start()
            _drive(rec, steps[:split])
            cp = rec.capture()
            tail = _drive(rec, steps[split:])
            end = rec.capture()
            again = sc.restore(ref, cp)               # the same browser can be restored repeatedly
            assert _drive(again, steps[split:]) == tail
            _same_state(again.capture(), end)


def test_checkpoint_at_a_terminal_state_and_inside_the_restart_window():
    with sc.StateReferee(seed=3) as ref:
        rec = sc.Recorder(ref)
        rec.start()
        while ref.snapshot()["gameState"] == referee_mod.PLAYING:
            rec.step((), 120)
        crashed = rec.capture()
        assert crashed.snapshot["gameState"] in (referee_mod.CRASHED, referee_mod.GAMEOVER)
        assert any(t["every"] == 0 for t in crashed.clock["timers"]), "the 4 s restart timer is pending and is captured"
        settle = [((), 60)] * 3 + [((), 120)]        # across the restart (240 ticks): new random position, RNG advances
        tail = _drive(rec, settle, stop=False)
        end = rec.capture()
        assert end.clock["rng"] != crashed.clock["rng"]
    with sc.StateReferee(seed=3) as other:
        restored = sc.restore(other, crashed)
        assert _drive(restored, settle, stop=False) == tail
        _same_state(restored.capture(), end)


def test_boundary_frame_counts_one_and_120_and_all_keys_at_once():
    steps = [(KEYS, 1), (KEYS, 120), ((), 1), (("ArrowUp",), 120), (("ArrowRight",), 1)]
    with sc.StateReferee(seed=9) as ref:
        rec = sc.Recorder(ref)
        rec.start()
        _drive(rec, steps[:2])
        cp = rec.capture()
        tail = _drive(rec, steps[2:])
        end = rec.capture()
    with sc.StateReferee(seed=9) as other:
        again = sc.restore(other, cp)
        assert _drive(again, steps[2:]) == tail
        _same_state(again.capture(), end)


def test_checkpoint_after_fuel_is_exhausted():
    with sc.StateReferee(seed=2) as ref:
        rec = sc.Recorder(ref)
        rec.start()
        for _ in range(200):
            rec.step(("ArrowUp",), 120)
            snap = ref.snapshot()
            if snap["fuel"] <= 0 or snap["gameState"] != referee_mod.PLAYING:
                break
        assert ref.snapshot()["fuel"] <= 0 or ref.snapshot()["gameState"] != referee_mod.PLAYING
        cp = rec.capture()
        tail = _drive(rec, [(("ArrowUp",), 30), ((), 30)], stop=False)
        end = rec.capture()
    with sc.StateReferee(seed=2) as other:
        again = sc.restore(other, cp)
        assert _drive(again, [(("ArrowUp",), 30), ((), 30)], stop=False) == tail
        _same_state(again.capture(), end)


def test_key_order_within_one_action_does_not_change_the_game():
    results = []
    for keys in (("ArrowUp", "ArrowLeft"), ("ArrowLeft", "ArrowUp")):
        with sc.StateReferee(seed=4) as ref:
            rec = sc.Recorder(ref)
            rec.start()
            rec.step(keys, 60)
            results.append(rec.capture())
    assert results[0].snapshot == results[1].snapshot and results[0].screenshot_sha256 == results[1].screenshot_sha256


# ---------------------------------------------------------------- the check has teeth
@pytest.fixture(scope="module")
def checkpoint():
    with sc.StateReferee(seed=11) as ref:
        rec = sc.Recorder(ref)
        rec.start()
        for step in [(("ArrowUp",), 50), (("ArrowRight",), 40), ((), 60)]:
            rec.step(*step)
        return rec.capture()


@pytest.mark.parametrize("mutate", [
    lambda cp: sc.with_step(cp, cp.steps[:-1]),                                            # lost a step
    lambda cp: sc.with_step(cp, cp.steps[:1] + (sc.Step(cp.steps[1].keys, cp.steps[1].frames - 1),) + cp.steps[2:]),
    lambda cp: sc.with_step(cp, (sc.Step((), cp.steps[0].frames),) + cp.steps[1:]),       # thrust dropped from step 0
    lambda cp: sc.replace(cp, tick_digest="0" * 64),
    lambda cp: sc.replace(cp, screenshot_sha256="0" * 64),
    lambda cp: sc.replace(cp, clock={**cp.clock, "rng": cp.clock["rng"] + 1}),
    lambda cp: sc.replace(cp, snapshot={**cp.snapshot, "vy": cp.snapshot["vy"] + 1e-9}),
    lambda cp: sc.replace(cp, upstream_sha256="0" * 64),
    lambda cp: sc.replace(cp, clock_sha256="0" * 64),
    lambda cp: sc.replace(cp, schema="react.blindplay.state-checkpoint.v0"),
], ids=["lost-step", "one-frame-short", "dropped-thrust", "tick-digest", "pixels", "rng-word", "tiny-velocity-error",
        "other-upstream", "other-clock", "other-schema"])
def test_a_wrong_checkpoint_is_refused(checkpoint, mutate):
    with sc.StateReferee(seed=11) as ref:
        with pytest.raises(sc.RestoreMismatch):
            sc.restore(ref, mutate(checkpoint))


def test_restoring_on_a_referee_with_another_seed_is_refused(checkpoint):
    with sc.StateReferee(seed=12) as ref:
        with pytest.raises(sc.RestoreMismatch, match="seed"):
            sc.restore(ref, checkpoint)


def test_checkpoint_round_trips_through_json_and_has_a_stable_hash(checkpoint):
    raw = json.loads(json.dumps(checkpoint.as_json()))
    parsed = sc.Checkpoint.from_json(raw)
    assert parsed == checkpoint and parsed.sha256() == checkpoint.sha256()
    with sc.StateReferee(seed=11) as ref:
        _same_state(sc.restore(ref, parsed).capture(), checkpoint)
    with pytest.raises(sc.RestoreMismatch):
        sc.Checkpoint.from_json({**raw, "schema": "nope"})
