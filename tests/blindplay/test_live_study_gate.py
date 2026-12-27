"""The study mode of the live gate, against the local mock server. **No request can leave this machine, and every model is a mock.**

The smoke test here is played through the owner's own command against the mock server. Its record then says, falsely and only inside
this test, that it reached the provider, because the gate rightly refuses a rehearsal as a smoke test.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from rewardbench.blindplay import contract, live_session, live_transport as lt, model_gateway as mg, spend_ledger as sl

_spec = importlib.util.spec_from_file_location("_study_gate_helpers", Path(__file__).with_name("test_live_transport.py"))
t = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(t)
api, live_flag, loopback_only, owner = t.api, t.live_flag, t.loopback_only, t.owner      # fixtures
REJECTED = (401, {}, t.api_error("authentication_error", "x"))
SMOKE_COMMIT = t.COMMIT
STUDY_COMMIT = "d" * 40


def _edit(path, change):
    data = json.loads(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(json.dumps(data), encoding="utf-8")


def _really(host):
    host["gateway_session"]["transport_reaches_provider"] = True


@pytest.fixture
def ready(owner, api, live_flag, monkeypatch, tmp_path, capsys):
    """A finished mock smoke test, a filled-in study authorization, and the decision and pre-registration in PROJECT.md."""
    t._screen_only_host(monkeypatch, t.Game())
    monkeypatch.setattr(t, "NOW", datetime.now(timezone.utc))
    approved = (t.NOW - timedelta(minutes=1)).isoformat()
    code, server = t._command(owner, monkeypatch, tmp_path / "smoke-1", api=api, approved=approved,
                              script=[(200, {}, t.message([t.tool_use()])), REJECTED])
    assert code == 0 and len(server.requests) == 2, capsys.readouterr()
    smoke = tmp_path / "smoke-1"
    _edit(smoke / "host_session.json", _really)
    (smoke / "referee").mkdir()
    (smoke / "referee" / "session.json").write_text(json.dumps({"software": {"git": {"commit": SMOKE_COMMIT, "dirty": False}}}), encoding="utf-8")
    capsys.readouterr()
    assert live_session.main(["template", "--study", "--smoke-session", str(smoke), "--ledger", str(owner["ledger"])]) == 0
    now = datetime.now(timezone.utc)
    form = {**json.loads(capsys.readouterr().out), "approved_by": "pytest", "approved_utc": now.isoformat(), "git_commit": STUDY_COMMIT,
            "expires_utc": (now + timedelta(days=1)).isoformat(), "pricing_verified_utc": now.isoformat()}
    owner["authorization"].write_text(json.dumps(form), encoding="utf-8")
    text = {"project": _project(form)}
    monkeypatch.setattr(lt, "_committed_project_file", lambda commit: text["project"] if commit == STUDY_COMMIT else None)
    return SimpleNamespace(owner=owner, smoke=smoke, form=form, text=text, tmp=tmp_path, api=api, monkeypatch=monkeypatch, capsys=capsys)


def _project(form):
    decided = lt.STUDY_DECISION.replace("YYYY-MM-DD", "2026-12-01")
    return (f"# Project\n\n> {decided}\n\nPre-registration: configuration {form['config_sha256']}, smoke test {form['smoke_config_sha256']} "
            f"at {form['smoke_git_commit']}\n")


def _open(ready, **kwargs):
    kwargs.setdefault("smoke_session", ready.smoke)
    return t.gate(ready.owner, state=lambda: {"commit": STUDY_COMMIT, "dirty": False}, now=lambda: datetime.now(timezone.utc), **kwargs)


def _write(ready, *, hashed=True, **change):
    """The authorization with ``change``, its hash and its pre-registration made right again, so only the change itself is judged."""
    form = {**ready.form, **change}
    if hashed:
        form["config_sha256"] = lt.build_config(form).sha256()
        ready.text["project"] = _project(form)
    ready.owner["authorization"].write_text(json.dumps(form), encoding="utf-8")


def _renewed(ready):
    """A new approval, as an owner who wants another try would write it."""
    now = datetime.now(timezone.utc)
    left = Decimal("1.00") - sl.SpendLedger(ready.owner["ledger"], mode=sl.MODE_LIVE).state().committed
    _write(ready, approved_utc=now.isoformat(), expires_utc=(now + timedelta(days=1)).isoformat(), session_cap_usd=f"{left:f}")


def _run(ready, out, script=(REJECTED,), typed=None):
    form = json.loads(ready.owner["authorization"].read_text(encoding="utf-8"))
    typed = typed or f"0\nSTART THE ONLY STUDY SESSION AND SPEND UP TO {form['session_cap_usd']} USD ON claude-haiku-5-5\n"
    server, real = ready.api(script), lt.open_gate
    ready.monkeypatch.setattr(lt, "open_gate", lambda **paths: real(
        **paths, connection_factory=server.connection, state=lambda: {"commit": STUDY_COMMIT, "dirty": False}))
    ready.monkeypatch.setattr(live_session.sys, "stdin", t.Terminal(typed))
    try:
        code = live_session.main(["run", "--authorization", str(ready.owner["authorization"]), "--credential", str(ready.owner["credential"]),
                                  "--ledger", str(ready.owner["ledger"]), "--out", str(out), "--smoke-session", str(ready.smoke)])
    finally:
        ready.monkeypatch.setattr(lt, "open_gate", real)
    return code, server, ready.capsys.readouterr()


# ---------------------------------------------------------------- closed, and what opens it
def test_the_study_is_closed_with_the_flag(ready):
    ready.monkeypatch.setattr(mg, "LIVE_CALLS_PERMITTED", False)
    with pytest.raises(mg.LiveCallsDisabled):
        _open(ready)


def test_the_study_opens_with_exactly_the_protocols_limits(ready):
    session = _open(ready)
    smoke = json.loads((ready.smoke / "host_session.json").read_text(encoding="utf-8"))["gateway_session"]["config"]
    config = session.config.canonical()
    assert (config["max_episodes"], config["max_model_calls"], config["max_game_requests"], config["episode_frame_budget"]) == (10, 150, 1000, 8000)
    assert {k for k in config if config[k] != smoke[k]} == lt.STUDY_MAY_DIFFER
    left = Decimal("1.00") - session.ledger.state().committed
    assert Decimal(config["session_cap_usd"]) == left < Decimal("0.893981")


def test_the_smoke_limits_are_untouched(owner, live_flag):
    assert (lt.APPROVED_MAX_EPISODES, lt.APPROVED_MAX_MODEL_CALLS, lt.APPROVED_SESSION_CAP_USD, lt.APPROVED_CUMULATIVE_CAP_USD) == \
        (1, 30, Decimal("0.50"), Decimal("1.00"))
    for change in ({"max_episodes": 10}, {"max_model_calls": 150}, {"session_cap_usd": "0.80"}):
        owner["authorization"].write_text(json.dumps(t.authorization(**change)), encoding="utf-8")
        with pytest.raises(lt.LiveGateRefused):
            t.gate(owner)


def test_a_smoke_file_cannot_become_a_study(ready):
    for change in ({"schema": lt.AUTHORIZATION_SCHEMA}, {"study": "smoke"}, {"study": ""}):
        ready.owner["authorization"].write_text(json.dumps({**ready.form, **change}), encoding="utf-8")
        with pytest.raises(lt.LiveGateRefused):
            _open(ready)
    plain = {k: v for k, v in ready.form.items() if k not in ("study", "smoke_session", "smoke_git_commit", "smoke_config_sha256")}
    for schema, why in ((lt.STUDY_SCHEMA, "exactly the template"), (lt.AUTHORIZATION_SCHEMA, "smoke test is approved|session cap")):
        ready.owner["authorization"].write_text(json.dumps({**plain, "schema": schema}), encoding="utf-8")
        with pytest.raises(lt.LiveGateRefused, match=why):
            _open(ready)


def test_a_smoke_test_takes_no_smoke_session(owner, live_flag, tmp_path):
    with pytest.raises(lt.LiveGateRefused, match="belongs to the study"):
        t.gate(owner, smoke_session=tmp_path)


@pytest.mark.parametrize("change", [
    {"max_episodes": 9}, {"max_episodes": 11}, {"max_model_calls": 149}, {"max_model_calls": 151}, {"cumulative_cap_usd": "2.00"},
    {"effort": "high"}, {"model_id": "claude-sonnet-5-6"}, {"input_per_mtok": "0.05"}, {"session_cap_usd": "0.50"}, {"session_cap_usd": "0.90"},
    {"input_per_mtok": "0.20"}, {"pricing_source": "somewhere else"}, {"cumulative_cap_usd": "0.99"}])
def test_no_other_limit_setting_or_cap(ready, change):
    _write(ready, **change)
    with pytest.raises(lt.LiveGateRefused):
        _open(ready)


@pytest.mark.parametrize("system", ["darwin", "linux", "cygwin", ""])
def test_the_study_runs_only_on_windows_even_with_the_mac_decision(ready, system):
    ready.monkeypatch.setattr(lt, "_platform", lambda: system)
    ready.text["project"] += "\n" + lt.MAC_DECISION.replace("YYYY-MM-DD", "2026-12-01") + "\n"
    with pytest.raises(lt.LiveGateRefused, match="study may run only on Windows"):
        _open(ready)


@pytest.mark.parametrize("change", [
    lambda text: None, lambda text: "", lambda text: text.replace("2026-12-01", "YYYY-MM-DD"), lambda text: text.replace("2026-12-01", "2999-01-01"),
    lambda text: text.replace("2026-12-01", "2026-13-01"), lambda text: text.replace("$1.00", "$2.00"),
    lambda text: text.replace("> On", "> Not decided: On"), lambda text: text.replace(" The session starts once.", "")])
def test_the_study_needs_the_exact_dated_decision(ready, change):
    ready.text["project"] = change(ready.text["project"])
    with pytest.raises(lt.LiveGateRefused, match="dated decision"):
        _open(ready)


@pytest.mark.parametrize("field", ["config_sha256", "smoke_config_sha256", "smoke_git_commit"])
def test_the_study_must_be_pre_registered(ready, field):
    ready.text["project"] = ready.text["project"].replace(ready.form[field], "?")
    with pytest.raises(lt.LiveGateRefused, match="does not pre-register"):
        _open(ready)


def test_the_guide_quotes_the_decision_the_code_wants():
    guide = (t.PACKAGE.parents[2] / "docs" / "LIVE_TRANSPORT_PREPARATION.md").read_text(encoding="utf-8")
    assert lt._decided(lt.STUDY_DECISION, guide.replace("YYYY-MM-DD", "2026-12-01"), t.NOW.replace(year=2027))
    assert not lt._decided(lt.STUDY_DECISION, guide, t.NOW.replace(year=2027)), "the undated proposal decides nothing"


# ---------------------------------------------------------------- the same configuration as the smoke test
def test_the_study_needs_the_smoke_tests_records(ready):
    for folder in (None, ready.tmp / "nowhere"):
        with pytest.raises(lt.LiveGateRefused, match="smoke"):
            _open(ready, smoke_session=folder)


@pytest.mark.parametrize("field", ["smoke_session", "smoke_git_commit", "smoke_config_sha256"])
def test_the_records_must_be_the_named_ones(ready, field):
    _write(ready, **{field: "e" * 40})
    with pytest.raises(lt.LiveGateRefused, match="differ from the session"):
        _open(ready)


@pytest.mark.parametrize("change,why", [
    (lambda h: h["gateway_session"].update(transport_reaches_provider=False), "real smoke test"),
    (lambda h: h["gateway_session"].update(is_model=False), "real smoke test"),
    (lambda h: h["gateway_session"]["counts"].update(tool_calls_executed=0), "did not pass"),
    (lambda h: h["gateway_session"]["config"].update(max_output_tokens=4096), "agree with themselves"),
    (lambda h: h["gateway_session"]["contract"].update(tools_sha256="0" * 64), "agree with themselves"),
    (lambda h: h["gateway_session"].update(transcript_tip_sha256="0" * 64), "agree with themselves"),
    (lambda h: h.update(gateway_session=None), "cannot be read")])
def test_altered_or_rehearsed_smoke_records_are_refused(ready, change, why):
    _edit(ready.smoke / "host_session.json", change)
    with pytest.raises(lt.LiveGateRefused, match=why):
        _open(ready)


@pytest.mark.parametrize("name", ["max_output_tokens", "episode_frame_budget", "max_game_requests", "max_context_tokens", "provider_timeout_seconds",
                                  "keyset", "adapter_settings", "max_images_per_call"])
def test_any_other_difference_from_the_smoke_test_is_refused(ready, name):
    def change(host):
        gateway = host["gateway_session"]
        gateway["config"][name] = "other"
        gateway["config_sha256"] = hashlib.sha256(json.dumps(gateway["config"], sort_keys=True).encode()).hexdigest()
        _write(ready, smoke_config_sha256=gateway["config_sha256"])

    _edit(ready.smoke / "host_session.json", change)
    with pytest.raises(lt.LiveGateRefused, match=f"these differ: .*{name}"):
        _open(ready)


@pytest.mark.parametrize("what", ["tools", "system text"])
def test_changed_tools_or_system_text_are_refused(ready, what):
    if what == "tools":
        changed = [dict(x, description="other") for x in contract.V2.tools]
        ready.monkeypatch.setattr(lt.contract, "version_for", lambda keyset: SimpleNamespace(tools=changed))
    else:
        ready.monkeypatch.setattr(lt.contract, "OBJECTIVE", "Land it well.")
    with pytest.raises(lt.LiveGateRefused, match=f"these differ: .*{what}"):
        _open(ready)


# ---------------------------------------------------------------- the ledger and the cap
def test_the_smoke_test_must_be_in_this_ledger(ready):
    renamed = ready.tmp / "smoke-x"
    shutil.copytree(ready.smoke, renamed)
    lines = [r for r in ready.owner["ledger"].read_text(encoding="utf-8").splitlines()]
    assert any('"approval_used"' in line for line in lines)
    ready.monkeypatch.setattr(sl.SpendLedger, "state", lambda self: sl.LedgerState(spent=Decimal("0.106019"), opening=Decimal("0.106019")))
    with pytest.raises(lt.LiveGateRefused, match="no smoke test"):
        _open(ready)


def test_an_unsettled_charge_blocks_the_study(ready):
    ledger = lt.open_known_ledger(ready.owner["ledger"])
    ledger.reserve(session="smoke-1", call=9, worst_case="0.01", session_cap="0.5", cumulative_cap="1")
    with pytest.raises(lt.LiveGateRefused, match="reconcile"):
        _open(ready)


def test_money_counted_at_the_question_changes_the_cap_so_the_start_is_refused_unused(ready):
    code, server, shown = _run(ready, ready.tmp / "study", typed="0.10\nCOUNT $0.099725\n")     # the mock smoke test cost $0.000275
    assert code == 3 and "exactly what is left, 0.793981" in shown.err and server.requests == server.checks == []
    assert sl.SpendLedger(ready.owner["ledger"], mode=sl.MODE_LIVE).state().study_session is None
    _renewed(ready)
    sentence = "START THE ONLY STUDY SESSION AND SPEND UP TO 0.793981000 USD ON claude-haiku-5-5"
    assert _run(ready, ready.tmp / "study", typed=f"0.10\n{sentence}\n")[0] == 0


# ---------------------------------------------------------------- once
def test_the_study_asks_its_own_question(ready):
    code, server, shown = _run(ready, ready.tmp / "study", typed="0\n" + t.SENTENCE)
    assert code == 3 and "not confirmed" in shown.err and "started once" in shown.out and server.requests == []
    assert sl.SpendLedger(ready.owner["ledger"], mode=sl.MODE_LIVE).state().study_session is None


def test_a_finished_study_cannot_be_started_again_with_a_new_approval(ready):
    code, server, shown = _run(ready, ready.tmp / "study")
    assert code == 0 and len(server.requests) == 1, shown.err
    _renewed(ready)
    code, server, shown = _run(ready, ready.tmp / "study-2")
    assert code == 3 and "already been started, as study" in shown.err and "Console" not in shown.out
    assert server.requests == [] and not (ready.tmp / "study-2").exists()


@pytest.mark.parametrize("broken", [KeyboardInterrupt(), RuntimeError("referee closed its output")])
def test_a_crashed_study_is_over_even_without_a_single_call(ready, broken):
    def crash(*args, **kwargs):
        raise broken

    real = live_session.run_session
    ready.monkeypatch.setattr(live_session, "run_session", crash)
    code, _, shown = _run(ready, ready.tmp / "study")
    assert code == 4 and "The study is over" in shown.err and "needs a new approval" not in shown.err
    ready.monkeypatch.setattr(live_session, "run_session", real)
    _renewed(ready)
    code, server, shown = _run(ready, ready.tmp / "study")
    assert code == 3 and "already been started" in shown.err and server.requests == []


@pytest.mark.parametrize("left", ["ledger", "marker"])
def test_either_record_alone_refuses_a_second_start(ready, private_home_note, left):
    assert _run(ready, ready.tmp / "study")[0] == 0
    marker = private_home_note.with_name(".react-live-study.used")
    if left == "ledger":
        marker.unlink()
    else:
        ready.monkeypatch.setattr(sl.LedgerState, "study_session", None)
    _renewed(ready)
    code, server, shown = _run(ready, ready.tmp / "study-2")
    assert code == 3 and "already been started" in shown.err and server.requests == []


def test_two_starts_at_once_make_one_study(ready):
    first, second = _open(ready), _open(ready)
    lt.claim_approval(first, "study-a")
    with pytest.raises(lt.LiveGateRefused, match="already been started, as study-a"):
        lt.claim_approval(second, "study-b")


def test_a_failed_key_check_does_not_use_the_study_up(ready):
    server = ready.api()
    server.check = (401, {})
    ready.api = lambda script: server
    code, _, shown = _run(ready, ready.tmp / "study")
    assert code == 3 and "approval can still be used" in shown.err
    assert sl.SpendLedger(ready.owner["ledger"], mode=sl.MODE_LIVE).state().study_session is None


def test_the_transport_stops_at_150_calls(ready):
    session = _open(ready, connection=ready.api([(200, {}, {})] * 2).connection)
    session.transport.requests_sent = 149
    session.transport.send({"model": "claude-haiku-5-5"}, 5.0)
    with pytest.raises(mg.LiveCallsDisabled, match="number of model calls"):
        session.transport.send({"model": "claude-haiku-5-5"}, 5.0)


# ---------------------------------------------------------------- the template
def test_the_study_template_approves_nothing(ready):
    assert live_session.main(["template", "--study", "--smoke-session", str(ready.smoke), "--ledger", str(ready.owner["ledger"])]) == 0
    printed = json.loads(ready.capsys.readouterr().out)
    assert printed["approved_by"] == "OWNER_NAME" and printed["study"] == lt.STUDY_NAME and printed["smoke_session"] == "smoke-1"
    ready.owner["authorization"].write_text(json.dumps(printed), encoding="utf-8")
    with pytest.raises(lt.LiveGateRefused, match="filled in"):
        _open(ready)


def test_the_study_template_needs_real_records(ready):
    with pytest.raises(SystemExit):
        live_session.main(["template", "--study"])
    assert live_session.main(["template", "--study", "--smoke-session", str(ready.tmp / "no"), "--ledger", str(ready.owner["ledger"])]) == 3
    assert live_session.main(["template", "--study", "--smoke-session", str(ready.smoke), "--ledger", str(ready.tmp / "no")]) == 3
    assert not (ready.tmp / "no").exists()


# ---------------------------------------------------------------- 150 calls against the caps, with the real gateway and reservations
@pytest.mark.parametrize("text,actions,stop,calls", [(300, 1, "model_call_limit", 150), (300, 8, "context_limit", 57)])
def test_how_far_the_protocols_limits_carry_a_mock_study(ready, text, actions, stop, calls):
    """The mock bills about 3 bytes per token, 1,196 tokens per picture. The figures are in docs/LIVE_TRANSPORT_PREPARATION.md."""
    records, made = [], iter(range(10 ** 6))

    def reply():
        last = records[-1] if records else {"input_tokens_upper_bound": 0}
        usage = {"input_tokens": last["input_tokens_upper_bound"] // 3 + 1500, "output_tokens": 200}
        return 200, {}, t.message([{"type": "text", "text": "x" * text}, *(t.tool_use(f"toolu_{next(made):024d}") for _ in range(actions))], usage=usage)

    session = _open(ready, connection=ready.api([reply] * 151).connection)
    gateway = mg.VisionGateway(session.config, session.adapter, session.transport, session.ledger, session_id="study",
                               sink=lambda r: records.append(r) if r["event"] == "model_call" else None, sleep=lambda seconds: None)
    game = t.Game()
    gateway.record_game(game.observation())
    with pytest.raises(mg.GatewayStopped):
        while True:
            t.play(gateway, game, gateway.turn())
    assert gateway.stop_reason == stop and abs(gateway.counts["model_calls"] - calls) <= 1
    assert game.seq < 1000 and session.ledger.state().committed < Decimal("1.00")
