"""Rule 18: when the game or its browser breaks, no further model call is made. A lander crash is not such a failure.

The real upstream game in a real browser, broken on purpose; the "model" is a fixed script. Nothing is charged.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from rewardbench.blindplay import baselines, contract, host as host_mod, referee as referee_mod, results, session as session_mod


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"_environment_failure_{name}", Path(__file__).with_name(f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


G = _load("test_model_gateway")
broker = G.broker   # the real host and gateway, with a stand-in for the referee process
needs_browser = _load("test_browser_environment").pytestmark


class RealGame:
    """The real session and browser behind the broker. ``breaks`` runs just before game request number ``at``."""

    def __init__(self, session, *, at=None, breaks=None):
        self.session, self.at, self.breaks, self.requests = session, at, breaks, 0
        self.model_calls = lambda: 0
        self.calls_before = None

    def call(self, request):
        self.requests += 1
        if self.requests == self.at:
            self.calls_before = self.model_calls()
            self.breaks(self.session.referee)
        return self.session.handle(request)


def _crash_page(referee):
    try:
        referee.page.goto("chrome://crash", timeout=5000)
    except Exception:  # noqa: BLE001 - the page is gone: that is the point
        pass


def _kill_browser(referee):
    referee._browser.close()


def _play(tmp_path, broker, *, at=None, breaks=None, frames=60, episodes=3, budget=8000, max_model_calls=20, keys=()):
    session = session_mod.Session(tmp_path / "referee-out", player_label="pytest (NOT AI)", player_is_ai=False, keyset="keyset.v2",
                                  max_episodes=episodes, episode_frame_budget=budget)
    game = RealGame(session, at=at, breaks=breaks)
    numbers = iter(range(1000))
    with session:
        host, gateway, provider, _, _ = broker([], game=game, max_episodes=episodes, episode_frame_budget=budget,
                                               max_model_calls=max_model_calls)
        provider.default = lambda wire: {"tool_calls": [G.act(f"c{next(numbers)}", keys, frames)]}
        game.model_calls = lambda: len(provider.requests)
        code, _ = G.relay(host)
    assert code == 0
    out = tmp_path / "referee-out"
    read = lambda name: [json.loads(x) for x in (out / name).read_text(encoding="utf-8").splitlines()]  # noqa: E731
    return gateway, provider, game, json.loads((out / "session.json").read_text(encoding="utf-8")), read("referee.jsonl"), read("episodes.jsonl")


# ---------------------------------------------------------------- no model call after the failure
@needs_browser
@pytest.mark.parametrize("breaks", [_crash_page, _kill_browser])
def test_a_broken_game_ends_the_session_with_no_further_model_call(tmp_path, broker, monkeypatch, breaks):
    monkeypatch.setattr(referee_mod, "SCREENSHOT_RETRY_SECONDS", 0, raising=False)
    gateway, provider, game, manifest, log, receipts = _play(tmp_path, broker, at=5, breaks=breaks)   # brief, observe, act, act, act
    assert game.calls_before == 3 and len(provider.requests) == 3
    assert gateway.stop_reason == "game_failure"
    assert manifest["environment_failure"] and receipts == [] and not any("terminal" in r for r in log)
    failed = log[-1]
    assert (failed["event"], failed["episode"], failed["episode_frame_after"]) == ("environment_failure", 1, 120)
    assert failed["error"] == manifest["environment_failure"]


@needs_browser
def test_a_game_that_breaks_between_episodes_keeps_the_finished_episode(tmp_path, broker, monkeypatch):
    monkeypatch.setattr(referee_mod, "SCREENSHOT_RETRY_SECONDS", 0, raising=False)
    gateway, provider, game, _, log, receipts = _play(tmp_path, broker, at=4, breaks=_kill_browser, budget=60)
    assert len(provider.requests) == game.calls_before == 2 and gateway.stop_reason == "game_failure"
    assert [(r["episode"], r["outcome"]) for r in receipts] == [(1, "frame_budget_exhausted")]
    assert (log[-1]["event"], log[-1]["episode"], log[-1]["episode_frame_after"]) == ("environment_failure", 2, 0)


@needs_browser
def test_a_game_that_breaks_before_the_first_picture_costs_no_model_call(tmp_path, broker):
    gateway, provider, *_ = _play(tmp_path, broker, at=2, breaks=_kill_browser)
    assert provider.requests == [] and gateway.stop_reason == "game_failure"


def test_no_gateway_of_any_kind_is_called_after_the_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(host_mod.isolation, "supported", lambda: None)
    monkeypatch.setattr(host_mod.isolation, "exposed_user_environment_secrets", lambda: [])
    called = []

    class Gateway(host_mod.ModelGateway):
        name, is_model = "scripted", False

        def complete(self, request):
            called.append(request)
            return {"text": "x", "tool_calls": []}

    host = host_mod.Host(host_mod.HostConfig(out=tmp_path / "s", mode="agent", player_label="pytest (NOT AI)", max_model_calls=5), gateway=Gateway())
    ask = b'{"tool":"model","messages":[{"role":"user","content":[{"type":"text","text":"x"}]}]}'
    assert host._handle_line(ask, False)[1] == "model" and len(called) == 1
    host._referee_call = lambda request: json.dumps(contract.error("environment failure; the session has ended")).encode() + b"\n"
    host._handle_line(b'{"tool":"observe"}', False)
    assert host._handle_line(ask, False)[1] == "rejected" and len(called) == 1


# ---------------------------------------------------------------- errors in the game's own code
def _broken_update(referee):
    referee.page.evaluate("() => { lander.update = () => { throw new Error('update broke'); }; }")


def _one_error(referee):
    referee.page.evaluate("() => { requestAnimationFrame(() => { throw new Error('update broke'); }); }")


def _broken_key_handler(referee):
    """Reported by the browser itself, not by the referee's clock."""
    referee.page.evaluate("() => { window.addEventListener('keydown', () => { throw new Error('update broke'); }); }")


@needs_browser
@pytest.mark.parametrize("breaks", [_broken_update, _one_error, _broken_key_handler])
@pytest.mark.parametrize("budget", [8000, 240])   # 240: the frozen lander would also use up the episode's frames
def test_an_error_in_the_games_own_code_ends_the_session_and_is_never_a_timeout(tmp_path, broker, breaks, budget):
    gateway, provider, game, manifest, log, receipts = _play(tmp_path, broker, at=5, breaks=breaks, budget=budget, keys=["ArrowUp"])
    assert game.calls_before == 3 and len(provider.requests) == 3
    assert gateway.stop_reason == "game_failure" and "update broke" in manifest["environment_failure"]
    assert receipts == [] and manifest["episode_outcomes"] == [] and not any("terminal" in r for r in log)
    assert (log[-1]["event"], log[-1]["episode"]) == ("environment_failure", 1)
    assert len(list((tmp_path / "referee-out" / "screenshots").iterdir())) == manifest["counts"]["observations"]


@needs_browser
def test_an_error_on_the_last_frame_of_an_episode_is_never_a_timeout(tmp_path, broker):
    _, provider, game, _, log, receipts = _play(tmp_path, broker, at=5, breaks=_broken_update, budget=180)
    assert receipts == [] and log[-1]["event"] == "environment_failure" and len(provider.requests) == game.calls_before


@needs_browser
def test_the_frozen_baselines_never_cause_an_error_in_the_game(tmp_path):
    """The same inputs as the 14 baseline runs (the 1,000-request runs are the start of the 20,000-request ones). Not a study:
    nothing is kept. The scripts ignore the screen, so one picture stands in for all."""
    runtime = G.load_runtime()
    runtime.report = lambda **fields: None

    class OnePicture(referee_mod.Referee):
        picture = None

        def screenshot(self):
            self.picture = self.picture or super().screenshot()
            return self.picture

    for number, run in enumerate(baselines.official_plan("keyset.v2", conditions=["diagnostic-20000"])):
        with session_mod.Session(tmp_path / str(number), player_label="pytest (NOT AI)", player_is_ai=False, keyset="keyset.v2",
                                 max_episodes=10, max_requests=20000, ref=OnePicture()) as session:
            class Pipe(runtime.Host):
                def __init__(self):
                    pass

                def raw(self, line):
                    return session.handle(json.loads(line))

            runtime.run_scripted(Pipe(), run["script"], run["script_seed"])
            assert session.referee.page_errors == [] and session.failure is None and len(session.episodes) == 10, run["subdir"]


_SET_DOWN = """(speed) => {
  const pad = landscape.lines.find((l) => l.landable && l.multiplier && l.p2.x - l.p1.x > lander.right - lander.left + 2);
  lander.pos.x = (pad.p1.x + pad.p2.x) / 2; lander.pos.y = pad.p1.y - 5;
  lander.vel.x = 0; lander.vel.y = speed; lander.setRotation(0); lander.rotation = 0;
}"""


@needs_browser
@pytest.mark.parametrize("prepare,argument,outcome", [
    (_SET_DOWN, 0.02, "landed_perfect"), (_SET_DOWN, 0.1, "landed_hard"),
    ("(fuel) => { lander.fuel = fuel; }", 200, "crashed_out_of_fuel_game_over"),   # with the low-fuel message and sound
])
def test_the_endings_the_baselines_never_reach_cause_no_error_either(tmp_path, prepare, argument, outcome):
    with session_mod.Session(tmp_path / "s", player_label="pytest (NOT AI)", player_is_ai=False, keyset="keyset.v2", max_episodes=1) as session:
        session.handle({"tool": "observe"})
        session.referee.page.evaluate(prepare, argument)
        while not session.session_over:
            session.handle({"tool": "act", "keys": [], "frames": 120})
        assert [e["outcome"] for e in session.episodes] == [outcome]
        assert session.referee.page_errors == [] and session.failure is None


# ---------------------------------------------------------------- what is not such a failure
@needs_browser
def test_a_lander_crash_does_not_end_the_session(tmp_path, broker):
    gateway, provider, _, manifest, log, receipts = _play(tmp_path, broker, frames=120, episodes=2, max_model_calls=60)
    assert [r["outcome"] for r in receipts] == ["crashed", "crashed"]
    assert gateway.stop_reason == "session_over" and manifest["environment_failure"] is None
    assert len(provider.requests) == sum(r["event"] == "act" for r in log) and not any(r["event"] == "environment_failure" for r in log)


def _flaky(referee, failures):
    """The next ``failures`` pictures fail; the game itself is fine."""
    real, left = referee.page.screenshot, [failures]

    def screenshot(**kwargs):
        if left[0]:
            left[0] -= 1
            raise RuntimeError("Timeout 30000ms exceeded")
        return real(**kwargs)
    referee.page.screenshot = screenshot


@needs_browser
@pytest.mark.parametrize("failures", [1, 2])
def test_a_screenshot_that_recovers_is_not_a_dead_game(tmp_path, broker, monkeypatch, failures):
    monkeypatch.setattr(referee_mod, "SCREENSHOT_RETRY_SECONDS", 0, raising=False)
    with session_mod.Session(tmp_path / "plain", player_label="pytest (NOT AI)", player_is_ai=False, keyset="keyset.v2",
                             max_episodes=1, episode_frame_budget=240) as plain:
        for _ in range(4):
            plain.handle({"tool": "act", "keys": [], "frames": 60})
    gateway, provider, _, manifest, _, receipts = _play(tmp_path, broker, at=4, frames=60, episodes=1, budget=240,
                                                        breaks=lambda referee: _flaky(referee, failures))
    assert manifest["environment_failure"] is None and gateway.stop_reason == "session_over"
    assert len(provider.requests) == 4
    assert receipts[0]["end_screenshot_sha256"] == plain.episodes[0]["end_screenshot_sha256"], "waiting does not advance the game"
    assert manifest["screenshot_failures"] == ["RuntimeError: Timeout 30000ms exceeded"] * failures


@needs_browser
def test_a_screenshot_that_never_recovers_is_a_dead_game(tmp_path, broker, monkeypatch):
    monkeypatch.setattr(referee_mod, "SCREENSHOT_RETRY_SECONDS", 0, raising=False)
    gateway, provider, game, manifest, _, _ = _play(tmp_path, broker, at=4, breaks=lambda referee: _flaky(referee, 3))
    assert len(provider.requests) == game.calls_before == 2 and gateway.stop_reason == "game_failure"
    assert "Timeout" in manifest["environment_failure"] and len(manifest["screenshot_failures"]) == 3


# ---------------------------------------------------------------- the report
def test_the_report_says_the_game_broke_and_how_many_calls_were_made(tmp_path):
    R = _load("test_mock_study_rehearsal")
    root = R._hand_built(tmp_path / "s", episodes=(1,), stop="game_failure")
    for path, extra in ((root / "referee" / "session.json", {"environment_failure": "TargetClosedError: gone\nlogs"}),
                        (root / "host_session.json", {"counts": {"player_lines": 30, "model_calls": 7}})):
        path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), **extra}), encoding="utf-8")
    R._log(root, R._played(1, 900, "crashed") + R._played(2, 240) + [
        {"event": "environment_failure", "episode": 2, "episode_frame_after": 240, "error": "TargetClosedError: gone\nlogs"}])
    s = results.summarize(root)
    c = s["completeness"]
    assert c["environment_failure"] == {"episode": 2, "frames_played": 240, "error": "TargetClosedError: gone", "model_calls": 7}
    assert "episode 2 ended in an environment failure after 240 frames, not by anything the player did: it has no outcome" in c["reasons"]
    assert "the game itself failed: TargetClosedError: gone; model calls made: 7" in c["reasons"]
    assert c["incomplete"] and c["unfinished_episode"] is None and s["outcome_counts"] == {"crashed": 1}
    assert "environment failure" in results.render_text(s)
