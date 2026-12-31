"""Offline rehearsal of the study's reporting path (M5 to M8) with the mock provider. **No model, no network, no money.**

The first half uses hand-built records and runs everywhere. The second half plays ten real episodes through the real sandbox and
browser with a scripted mock, then runs the results, HUD and footage tools on them. All output goes to tmp_path.
"""
from __future__ import annotations

import gc
import hashlib
import importlib.util
import io
import json
import os
import shutil
import sys
import weakref
from pathlib import Path

import pytest

from rewardbench.blindplay import footage, host as host_mod, isolation, model_gateway as mg, model_providers as mp, results, spend_ledger as sl

MOCK = "MOCK MODEL - NOT AI, NOT A RESULT"
UNKNOWN = "PLAYER TYPE UNKNOWN (host record missing or inconsistent)"


def _browser_reason() -> str | None:
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        return f"browser unavailable: {str(exc).splitlines()[0]}"
    return None


_REASON = isolation.supported() or _browser_reason()
if _REASON and os.environ.get("REACT_REQUIRE_ISOLATION") == "1":
    raise RuntimeError(f"REACT_REQUIRE_ISOLATION=1 but {_REASON}")
needs_sandbox = pytest.mark.skipif(_REASON is not None, reason=_REASON or "")


# ---------------------------------------------------------------- hand-built records
def _hand_built(root: Path, *, episodes=(1, 2), planned=2, is_ai=False, stop="session_over", **gateway) -> Path:
    ref = root / "referee"
    ref.mkdir(parents=True)
    records = []

    def sink(record):
        records.append(record)

    ledger = sl.SpendLedger(root.parent / f"{root.name}-ledger.jsonl", mode=sl.MODE_OFFLINE_MOCK)
    config = mg.GatewayConfig(provider_id="offline-mock", model_id="mock-vision-0", pricing=mg.ModelPricing("0.10", "0.50", source="MOCK"),
                              session_cap_usd="1", cumulative_cap_usd="1")
    provider = mp.MockVisionProvider([{"text": "a", "usage": {"input_tokens": 1000, "output_tokens": 20}},
                                      mp.TransportResponse(429, {}), {"text": "b", "usage": {"input_tokens": 500, "output_tokens": 7}}])
    gw = mg.VisionGateway(config, mp.MockAdapter(), mp.OfflineTransport(provider), ledger, session_id=root.name, sink=sink, sleep=lambda s: None)
    gw._messages.append({"role": "user", "content": [{"type": "text", "text": "x"}]})
    gw.turn()
    gw.turn()
    gw.stop(stop)
    (root / "gateway_transcript.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    (root / "host_session.json").write_text(json.dumps({
        "status": "closed", "player_exit_code": 0, "watchdog_fired": False, "player_is_ai": is_ai, "config": {"mode": "model"}, "counts": {"player_lines": 30},
        "gateway_session": {**gw.manifest(), **gateway}}), encoding="utf-8")
    (ref / "session.json").write_text(json.dumps({
        "status": "closed", "budgets": {"max_episodes": planned, "max_requests": 1000}, "counts": {"requests": 30},
        "player": {"is_ai": is_ai, "label": "pytest"}, "software": {"browser": "none"}}), encoding="utf-8")
    (ref / "episodes.jsonl").write_text("".join(json.dumps({"episode": n, "outcome": "crashed", "utc": f"t{i}", "end_screenshot_sha256": "0" * 64}) + "\n"
                                                for i, n in enumerate(episodes)), encoding="utf-8")
    (ref / "screenshots").mkdir()
    host_lines, player_lines = [], []
    for n in range(1, 31):   # the last request, like the first, was answered without a picture
        host_response, response = {}, {}
        if 1 < n < 30:
            name, png = f"screenshots/{n - 1:06d}.png", f"picture {n}".encode()
            (ref / name).write_bytes(png)
            digest = hashlib.sha256(png).hexdigest()
            host_response, response = {"image": {"sha256": digest}}, {"image": {"sha256": digest, "file": name}}
        host_lines.append(json.dumps({"index": n, "response": host_response}) + "\n")
        player_lines.append(json.dumps({"request_index": n, "response": response}) + "\n")
    (root / "host_transcript.jsonl").write_text("".join(host_lines), encoding="utf-8")
    (ref / "player_transcript.jsonl").write_text("".join(player_lines), encoding="utf-8")
    _log(root, [r for n in episodes for r in _played(n, 900, "crashed")])
    return root


def _played(episode: int, frames: int, outcome: str | None = None) -> list[dict]:
    """What the referee logs for one episode; without an outcome it was cut off in the middle."""
    act = {"event": "act", "episode": episode, "episode_frame_after": frames}
    return [{"event": "reset", "episode": episode}, {**act, "terminal": {"outcome": outcome, "message": "m"}} if outcome else act]


def _log(root: Path, records: list[dict]) -> None:
    (root / "referee" / "referee.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")


def test_a_study_that_finished_all_its_episodes_is_complete(tmp_path):
    c = results.summarize(_hand_built(tmp_path / "s"))["completeness"]
    assert c["flag"] == "complete", c["reasons"]


def test_a_study_stopped_by_a_rule_is_still_incomplete(tmp_path):
    c = results.summarize(_hand_built(tmp_path / "s", episodes=(1,), stop="model_call_limit"))["completeness"]
    assert c["incomplete"] and "gateway stop reason: model_call_limit" in c["reasons"]
    c = results.summarize(_hand_built(tmp_path / "short", episodes=(1,)))["completeness"]
    assert c["incomplete"] and any("1 of 2" in r for r in c["reasons"]), "session_over alone never makes a short study complete"


@pytest.mark.parametrize("episodes", [(1, 1), (1, 3), (2, 3)])
def test_repeated_or_missing_episode_numbers_are_not_a_complete_study(tmp_path, episodes):
    c = results.summarize(_hand_built(tmp_path / "s", episodes=episodes))["completeness"]
    assert c["incomplete"] and any("episode numbers" in r for r in c["reasons"])


LAST_TICK = {"score": 0, "fuel": 604.0, "altitude": -0.5, "gameState": 3}


@pytest.mark.parametrize("change,named", [
    ({}, None), ({"outcome": "landed_perfect"}, "outcome"), ({"outcome": None}, "outcome"), ({"frames": 901}, "frames"),
    ({"native_score": 100}, "native_score"), ({"native_message": "THE EAGLE HAS LANDED"}, "native_message"),
    ({"terminal_tick_state": {**LAST_TICK, "fuel": 1000}}, "terminal_tick_state"),
])
def test_a_receipt_that_contradicts_the_referee_log_is_reported(tmp_path, change, named):
    root = _hand_built(tmp_path / "s")
    log = [r for n in (1, 2) for r in _played(n, 900, "crashed")]
    for r in log:
        r.update(ticks=[LAST_TICK] if r["event"] == "act" else [])
    _log(root, log)
    receipt = {"outcome": "crashed", "frames": 900, "native_score": 0, "native_message": "m", "terminal_tick_state": LAST_TICK, "utc": "t"}
    (root / "referee" / "episodes.jsonl").write_text("".join(
        json.dumps({"episode": n, **receipt, **(change if n == 2 else {})}) + "\n" for n in (1, 2)), encoding="utf-8")
    s = results.summarize(root)
    assert s["integrity"]["ok"] is (named is None) and s["completeness"]["incomplete"] is (named is not None)
    assert named is None or any(f"episode 2: {named}" in r for r in s["completeness"]["reasons"]), s["completeness"]["reasons"]


def test_a_cost_that_differs_between_the_records_is_reported(tmp_path):
    s = results.summarize(_hand_built(tmp_path / "s", charged_usd="0.000001"))
    assert not s["integrity"]["ok"] and any("charged" in r for r in s["completeness"]["reasons"])


def test_a_session_whose_player_is_unknown_is_not_complete(tmp_path):
    root = _hand_built(tmp_path / "s", is_ai=True, transport_offline=False, ledger_mode="live", transport_reaches_provider=True)
    path = root / "host_session.json"
    path.write_text(json.dumps({k: v for k, v in json.loads(path.read_text(encoding="utf-8")).items() if k != "player_is_ai"}), encoding="utf-8")
    s = results.summarize(root)
    assert s["header"]["label"] == "player type unavailable" and s["completeness"]["incomplete"]


def test_token_totals_come_from_the_gateway_transcript(tmp_path):
    cost = results.summarize(_hand_built(tmp_path / "s"))["cost"]
    assert (cost["model_calls"], cost["model_calls_with_usage"], cost["input_tokens"], cost["output_tokens"]) == (3, 2, 1500, 27)


def test_a_mock_model_session_is_never_labelled_a_baseline_or_an_ai_result(tmp_path):
    s = results.summarize(_hand_built(tmp_path / "offline"))
    assert s["header"]["label"] == MOCK and s["header"]["mock_model"] is True
    assert "mock" in s["cost"]["note"].lower()
    text = results.render_text(s)
    assert MOCK in text and "BASELINE" not in text and "AI SESSION" not in text
    # the live code path against a test server records an AI player; the transport says it never reached the provider
    s = results.summarize(_hand_built(tmp_path / "server", is_ai=True, transport_offline=False, ledger_mode="live", transport_reaches_provider=False))
    assert s["header"]["label"] == MOCK
    s = results.summarize(_hand_built(tmp_path / "real", is_ai=True, transport_offline=False, ledger_mode="live", transport_reaches_provider=True))
    assert s["header"]["label"] == "AI session" and s["header"]["mock_model"] is False


def test_only_the_official_connection_counts_as_reaching_the_provider():
    from rewardbench.blindplay import live_transport as lt
    transport = lambda connect: lt.AnthropicLiveTransport(type("A", (), {"config_sha256": "0"})(), None, connect)  # noqa: E731
    assert transport(lt._https_connection).reaches_provider is True
    assert transport(lambda timeout: None).reaches_provider is False


@pytest.mark.parametrize("damage", ["missing", "unreadable"])
@pytest.mark.parametrize("is_ai", [True, False])
def test_without_a_host_record_the_player_is_unknown_never_a_baseline(tmp_path, damage, is_ai):
    root = _hand_built(tmp_path / "s", is_ai=is_ai)
    (root / "host_session.json").unlink() if damage == "missing" else (root / "host_session.json").write_text("{", encoding="utf-8")
    s = results.summarize(root)
    assert s["header"]["label"] == "player type unavailable" and s["header"]["mock_model"] == "unavailable"
    assert "BASELINE" not in results.render_text(s) and s["completeness"]["incomplete"] and not s["integrity"]["ok"]


@pytest.mark.parametrize("change,kind", [
    ({}, "scripted"), ({"config": {"mode": "model"}}, "unknown"), ({"config": {}}, "unknown"),
    ({"gateway_session": {"stop_reason": "session_over"}}, "unknown"), ({"player_is_ai": True}, "unknown"),
])
def test_only_a_confirmed_scripted_session_is_a_baseline(change, kind):
    host = {"player_is_ai": False, "config": {"mode": "scripted"}, "gateway_session": None, **change}
    assert results.player_kind(host, {"player": {"is_ai": False}}) == kind


@pytest.mark.parametrize("damage", ["deleted", "emptied", "last record lost"])
@pytest.mark.parametrize("real", [True, False])
def test_a_lost_gateway_transcript_is_neither_complete_nor_ok(tmp_path, damage, real):
    root = _hand_built(tmp_path / "s", is_ai=real, **({"transport_offline": False, "ledger_mode": "live", "transport_reaches_provider": True} if real else {}))
    assert results.summarize(root)["integrity"]["checks"]["gateway_chain_valid"] is True
    path = root / "gateway_transcript.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    path.unlink() if damage == "deleted" else path.write_text("".join(lines[:-1] if damage == "last record lost" else []), encoding="utf-8")
    s = results.summarize(root)
    assert s["completeness"]["flag"] == "INCOMPLETE" and any("gateway transcript" in r for r in s["completeness"]["reasons"])
    assert s["integrity"]["checks"]["gateway_chain_valid"] is False and not s["integrity"]["ok"]


def test_an_episode_cut_off_in_the_middle_is_reported(tmp_path):
    root = _hand_built(tmp_path / "s", episodes=(1,), stop="model_call_limit")
    _log(root, _played(1, 900, "crashed") + _played(2, 240))
    s = results.summarize(root)
    assert s["completeness"]["unfinished_episode"] == {"episode": 2, "frames_played": 240}
    assert "episode 2 was started but not finished: 240 frames played, no outcome" in results.render_text(s)
    assert [r["episode"] for r in s["episodes"]] == [1], "an unfinished episode never gets an outcome"
    _log(root, _played(1, 900, "crashed"))
    assert results.summarize(root)["completeness"]["unfinished_episode"] is None


@pytest.mark.parametrize("outcome", ["landed_perfect", "crashed", "frame_budget_exhausted"])
@pytest.mark.parametrize("kept,lost", [((1,), 2), ((2,), 1), ((), 1)])
@pytest.mark.parametrize("limit_reached", [False, True])
def test_a_lost_receipt_does_not_hide_the_outcome_the_referee_recorded(tmp_path, outcome, kept, lost, limit_reached):
    root = _hand_built(tmp_path / "s", episodes=kept)
    if limit_reached:
        path = root / "referee" / "session.json"
        path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "counts": {"requests": 1000}}), encoding="utf-8")
    _log(root, [r for n in sorted((*kept, lost)) for r in _played(n, 700 if n == lost else 900, outcome if n == lost else "crashed")])
    s = results.summarize(root)
    c = s["completeness"]
    assert c["episodes_without_receipt"] == [{"episode": lost, "outcome": outcome, "frames": 700}]
    assert c["unfinished_episode"] is None and "not finished:" not in results.render_text(s)
    assert f"episode {lost}: the referee log records {outcome} after 700 frames, but its receipt is missing" in results.render_text(s)
    assert c["incomplete"] and not s["integrity"]["ok"]
    assert [r["episode"] for r in s["episodes"]] == list(kept) and sum(s["outcome_counts"].values()) == len(kept), "never counted twice"
    if limit_reached:
        assert str(c["censoring"]["partial_episode"]).startswith("none")


def test_an_episode_with_a_receipt_is_not_reported_as_missing_one(tmp_path):
    c = results.summarize(_hand_built(tmp_path / "s"))["completeness"]
    assert c["episodes_without_receipt"] == [] and c["flag"] == "complete"


@pytest.mark.parametrize("cut", ["mid-line", "between lines", "emptied", "deleted"])
def test_a_cut_off_referee_log_is_never_complete(tmp_path, cut):
    root = _hand_built(tmp_path / "s")
    path = root / "referee" / "referee.jsonl"
    text = path.read_text(encoding="utf-8")
    if cut == "deleted":
        path.unlink()
    else:
        path.write_text({"mid-line": text[:-9], "between lines": "".join(text.splitlines(keepends=True)[:-1]), "emptied": ""}[cut], encoding="utf-8")
    s = results.summarize(root)
    assert s["completeness"]["flag"] == "INCOMPLETE" and any("referee/referee.jsonl" in r for r in s["completeness"]["reasons"])
    assert not s["integrity"]["ok"] and len(s["episodes"]) == 2


@pytest.mark.parametrize("name", ["host_transcript.jsonl", "referee/player_transcript.jsonl"])
def test_any_cut_off_transcript_is_never_complete(tmp_path, name):
    root = _hand_built(tmp_path / "s")
    (root / name).write_text('{"index": 1, "resp', encoding="utf-8")
    c = results.summarize(root)["completeness"]
    assert c["incomplete"] and any(name.split("/")[-1] in r for r in c["reasons"])


def _without_counts(root: Path) -> None:
    for path in (root / "host_session.json", root / "referee" / "session.json"):
        record = json.loads(path.read_text(encoding="utf-8"))
        del record["counts"]
        path.write_text(json.dumps(record), encoding="utf-8")


@pytest.mark.parametrize("name", ["host_transcript.jsonl", "referee/player_transcript.jsonl"])
@pytest.mark.parametrize("kept_lines,counted", [(29, True), (20, True), (0, True), (20, False), (0, False)])
def test_a_transcript_cut_at_a_line_end_or_emptied_is_never_complete(tmp_path, name, kept_lines, counted):
    root = _hand_built(tmp_path / "s")
    if not counted:
        _without_counts(root)
    path = root / name
    path.write_text("".join(path.read_text(encoding="utf-8").splitlines(keepends=True)[:kept_lines]), encoding="utf-8")
    s = results.summarize(root)
    assert s["completeness"]["flag"] == "INCOMPLETE" and any(name in r for r in s["completeness"]["reasons"])
    assert not s["integrity"]["ok"]
    if counted:
        assert f"{name} is cut off or incomplete: {kept_lines} of 30 recorded lines" in s["completeness"]["reasons"]


@pytest.mark.parametrize("damage", ["deleted", "changed", "extra"])
def test_a_damaged_screenshot_is_never_complete(tmp_path, damage):
    root = _hand_built(tmp_path / "s")
    name = "screenshots/000099.png" if damage == "extra" else "screenshots/000005.png"
    path = root / "referee" / name
    path.unlink() if damage == "deleted" else path.write_bytes(b"other")
    s = results.summarize(root)
    assert s["completeness"]["incomplete"] and any(name in r for r in s["completeness"]["reasons"]) and not s["integrity"]["ok"]


@pytest.mark.parametrize("counted", [True, False])
def test_a_whole_run_stays_complete_with_or_without_recorded_counts(tmp_path, counted):
    root = _hand_built(tmp_path / "s")
    if not counted:
        _without_counts(root)
    s = results.summarize(root)
    assert s["completeness"]["flag"] == "complete" and s["completeness"]["reasons"] == [] and s["integrity"]["ok"], s["integrity"]


def test_a_crashed_game_is_named_as_the_reason(tmp_path):
    root = _hand_built(tmp_path / "s", episodes=(1,), stop="model_call_limit")
    path = root / "referee" / "session.json"
    path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "environment_failure": "TargetClosedError: gone\nlogs"}), encoding="utf-8")
    assert "the game itself failed: TargetClosedError: gone" in results.summarize(root)["completeness"]["reasons"]


# ---------------------------------------------------------------- footage, with the browser passes replaced
@pytest.fixture
def no_browser(monkeypatch):
    Image = pytest.importorskip("PIL.Image")
    pytest.importorskip("numpy")
    buffer = io.BytesIO()
    Image.new("RGB", (footage.FRAME_W, footage.FRAME_H)).save(buffer, "PNG")
    frames = [{"kind": "tick", "png": buffer.getvalue(), "tick": i, "episode": 1} for i in range(40)]
    monkeypatch.setattr(footage.replay_mod, "replay", lambda copy: {"reproduced": True})
    monkeypatch.setattr(footage, "_capture_pass", lambda original, work, every: (frames, {"capture_pass_mismatches": []}))


def test_footage_of_a_mock_session_is_labelled_mock_from_either_folder(tmp_path, no_browser):
    root = _hand_built(tmp_path / "s")
    for number, given in enumerate((root, root / "referee")):   # the session folder the other tools take, or its referee folder
        side = footage.render(given, tmp_path / f"out{number}", every=1, fps=10)
        assert side["label"]["player_kind"] == MOCK and side["label"]["mock_model"] is True
        assert MOCK in side["label"]["label_text_line1_example"]


@pytest.mark.parametrize("name", ["session.json", "episodes.jsonl", "referee.jsonl", "player_transcript.jsonl"])
def test_a_record_cut_off_by_a_crash_is_refused_without_a_traceback(tmp_path, capsys, name):
    root = _hand_built(tmp_path / "s")
    with open(root / "referee" / name, "a", encoding="utf-8") as f:
        f.write('{"event": "a')
    assert footage.main([str(root), "--out", str(tmp_path / "clip")]) == 2
    assert name in capsys.readouterr().err and not (tmp_path / "clip").exists()
    result = _hud_check(root)
    assert result["ok"] is False and "error" in result["replay_receipt"]


def test_footage_of_a_session_that_never_started_is_refused(tmp_path, no_browser, monkeypatch):
    monkeypatch.setattr(footage, "_capture_pass", lambda original, work, every: ([], {"capture_pass_mismatches": []}))
    with pytest.raises(footage.FootageRefused, match="no game frame"):
        footage.render(_hand_built(tmp_path / "s", episodes=()), tmp_path / "out")
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("is_ai", [True, False])
def test_footage_without_a_host_record_says_the_player_is_unknown(tmp_path, no_browser, is_ai):
    root = _hand_built(tmp_path / "s", is_ai=is_ai)
    (root / "host_session.json").unlink()
    label = footage.render(root / "referee", tmp_path / "out")["label"]
    assert label["player_kind"] == UNKNOWN and label["player_is_ai"] is None and UNKNOWN in label["label_text_line1_example"]


def test_footage_does_not_hold_every_frame_in_memory(tmp_path, no_browser, monkeypatch):
    """Ten study episodes are thousands of 1280x800 frames, tens of gigabytes if they are all kept."""
    made, most, real = [], [0], footage.compose

    def counted(*args, **kwargs):
        image = real(*args, **kwargs)
        made.append(weakref.ref(image))
        gc.collect()
        most[0] = max(most[0], sum(r() is not None for r in made))
        return image

    monkeypatch.setattr(footage, "compose", counted)
    side = footage.render(_hand_built(tmp_path / "s") / "referee", tmp_path / "out", fps=5)
    assert side["frame_count"] == len(side["frame_hashes"]) >= 40 and most[0] <= 4


# ---------------------------------------------------------------- ten real episodes, real sandbox, mock model
def _act(call_id, keys=(), frames=120):
    return {"id": call_id, "name": "act", "arguments": {"keys": list(keys), "frames": frames}}


def _study(base: Path, *, max_model_calls: int = 150) -> Path:
    counter = iter(range(100000))
    script = [{"text": "looking", "tool_calls": [{"id": "o", "name": "observe", "arguments": {}}]}, mp.TransportResponse(429, {}, {"retry-after": "1"}),
              mp.TransportResponse(500, {}), {"text": "no tool"}, {"tool_calls": [{"id": "h", "name": "read_file", "arguments": {}}]},
              mp.TransportTimeout("mock"), {"tool_calls": [_act("k", ["ArrowUp"], 30)]}]
    config = mg.GatewayConfig(provider_id="offline-mock", model_id="mock-vision-0", pricing=mg.ModelPricing("0.10", "0.50", source="MOCK"),
                              session_cap_usd="0.893981", cumulative_cap_usd="1.00", max_model_calls=max_model_calls)
    provider = mp.MockVisionProvider(script, default=lambda wire: {"tool_calls": [_act(f"i{next(counter)}")]})
    ledger = sl.SpendLedger(base / "mock_ledger.jsonl", mode=sl.MODE_OFFLINE_MOCK)
    gateway = mg.VisionGateway(config, mp.MockAdapter(), mp.OfflineTransport(provider), ledger, session_id="study", sleep=lambda s: None)
    out = base / "study"
    host_mod.Host(host_mod.HostConfig(out=out, mode="model", keyset=config.keyset, max_episodes=config.max_episodes,
                                      episode_frame_budget=config.episode_frame_budget, max_wall_seconds=config.max_wall_seconds,
                                      max_requests=config.max_game_requests, player_label="rehearsal: mock provider (NOT A MODEL)"),
                  gateway=gateway).run()
    return out


@pytest.fixture(scope="module")
def study(tmp_path_factory) -> Path:
    if _REASON:
        pytest.skip(_REASON)
    return _study(tmp_path_factory.mktemp("mock-study"))


def _hud_check(session: Path) -> dict:
    path = Path(__file__).resolve().parents[2] / "scripts" / "check_hud_agreement.py"
    spec = importlib.util.spec_from_file_location("hud_for_rehearsal", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module.check(module.referee_dir(session))


def _digest(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.rglob("*")) if p.is_file()}


@needs_sandbox
def test_ten_mock_episodes_pass_verification_reporting_and_footage(study, tmp_path):
    before = _digest(study)
    s = results.summarize(study, run_replay=True)
    assert s["completeness"]["flag"] == "complete", s["completeness"]["reasons"]
    assert [r["episode"] for r in s["episodes"]] == list(range(1, 11)) and s["integrity"]["ok"], s["integrity"]
    assert s["header"]["label"] == MOCK and s["cost"]["input_tokens"] > 0
    hud = _hud_check(study)
    assert hud["ok"] and hud["episodes_checked"] == 10, hud["episodes"]
    side = footage.render(study, tmp_path / "clip", every=60, episode=3)
    assert side["label"]["player_kind"] == MOCK and side["game_frame_count"] > 5
    assert _digest(study) == before, "the recorded evidence is only read"


@needs_sandbox
def test_a_lost_episode_is_caught_by_every_check(study, tmp_path):
    copy = tmp_path / "lost"
    shutil.copytree(study, copy)
    path = copy / "referee" / "episodes.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    path.write_text("".join(lines[:4] + lines[5:]), encoding="utf-8")
    s = results.summarize(copy, run_replay=True)
    assert s["completeness"]["incomplete"] and not s["integrity"]["ok"]
    assert not _hud_check(copy)["ok"]
    with pytest.raises(footage.FootageRefused):
        footage.render(copy, tmp_path / "clip", every=60)


@needs_sandbox
def test_a_study_cut_short_mid_episode_is_reported_and_still_replays(tmp_path):
    session = _study(tmp_path, max_model_calls=24)
    s = results.summarize(session, run_replay=True)
    assert s["completeness"]["stop_reason"] == "model_call_limit" and s["completeness"]["incomplete"]
    assert 1 <= len(s["episodes"]) < 10 and s["integrity"]["ok"], s["integrity"]
    assert _hud_check(session)["ok"]
    assert footage.render(session, tmp_path / "clip", every=60)["label"]["mock_model"] is True
