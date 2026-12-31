"""The study mode of the live gate, against the local mock server. **No request can leave this machine, and every model is a mock.**

The smoke test here is played through the owner's own command against the mock server. Its record then says, falsely and only inside
this test, that it reached the provider, because the gate rightly refuses a rehearsal as a smoke test.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import subprocess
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
PREREGISTERED = "c" * 40
FLAG_OFF, FLAG_ON = (f"A = 1\nLIVE_CALLS_PERMITTED = {value}\nB = 2\n" for value in (False, True))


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
            "preregistered_commit": PREREGISTERED,
            "expires_utc": (now + timedelta(days=1)).isoformat(), "pricing_verified_utc": now.isoformat()}
    owner["authorization"].write_text(json.dumps(form), encoding="utf-8")
    text = {"project": _project(form)}
    versions = {}       # of PROJECT.md in other commits. Without any, the study's commit is the one that added the record
    monkeypatch.setattr(lt, "_committed_project_file", lambda commit: text["project"] if commit == STUDY_COMMIT else
                        versions.get(commit, "# Project\n" if commit == PREREGISTERED else None))
    monkeypatch.setattr(lt, "_main_commits", lambda auth: ([*versions, STUDY_COMMIT], STUDY_COMMIT), raising=False)     # real commits: see below
    code = {"changed": {"PROJECT.md", lt.FLAG_FILE}, PREREGISTERED: FLAG_OFF, STUDY_COMMIT: FLAG_ON}
    monkeypatch.setattr(lt, "_changed_files", lambda old, new: code["changed"] if (old, new) == (PREREGISTERED, STUDY_COMMIT) else None)
    monkeypatch.setattr(lt, "_committed_file", lambda commit, name: code.get(commit) if name == lt.FLAG_FILE else None)
    return SimpleNamespace(owner=owner, smoke=smoke, form=form, text=text, code=code, versions=versions, tmp=tmp_path, api=api, monkeypatch=monkeypatch, capsys=capsys)


def _project(form):
    decided = lt.STUDY_DECISION.replace("YYYY-MM-DD", "2026-12-01")
    return (f"# Project\n\n> {decided}\n\nPre-registration: configuration {form['config_sha256']}, smoke test {form['smoke_config_sha256']} "
            f"at {form['smoke_git_commit']}\n{lt.code_line(form['preregistered_commit'])}\n")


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
    plain = {k: v for k, v in ready.form.items() if k not in ("study", "smoke_session", "smoke_git_commit", "smoke_config_sha256", "preregistered_commit")}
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
    lambda text: text.replace("> On", "> Not decided: On"), lambda text: text.replace(" It is reported too, and", "")])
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
    assert code == 3 and "not confirmed" in shown.err and "used up when its first model call" in shown.out and server.requests == []
    assert sl.SpendLedger(ready.owner["ledger"], mode=sl.MODE_LIVE).state().study_session is None


def test_a_finished_study_cannot_be_started_again_with_a_new_approval(ready):
    code, server, shown = _run(ready, ready.tmp / "study")
    assert code == 0 and len(server.requests) == 1, shown.err
    _renewed(ready)
    code, server, shown = _run(ready, ready.tmp / "study-2")
    assert code == 3 and "already been started, as study" in shown.err and "Console" not in shown.out
    assert server.requests == [] and not (ready.tmp / "study-2").exists()


def _state(ready):
    return sl.SpendLedger(ready.owner["ledger"], mode=sl.MODE_LIVE).state()


def _unused(ready, shown):
    """What must be true, and said, after a start that never reserved a call."""
    state = _state(ready)
    assert state.study_session is None and set(state.session_total) == {"smoke-1"}
    assert "not used up" in shown.err and "approval file is spent" in shown.err.lower(), shown.err
    assert "The study is over" not in shown.err and "no second one" not in shown.err


def _works_with_a_new_approval(ready):
    code, server, shown = _run(ready, ready.tmp / "again")
    assert code == 3 and "already been used" in shown.err and server.requests == [], "the old approval file is spent"
    _renewed(ready)
    code, server, shown = _run(ready, ready.tmp / "again")
    assert code == 0 and len(server.requests) == 1, shown.err
    assert _state(ready).study_session == "again"


@pytest.mark.parametrize("broken", [KeyboardInterrupt(), RuntimeError("the sandbox did not start")])
def test_a_start_that_breaks_before_the_first_call_does_not_use_the_study_up(ready, broken):
    def crash(*args, **kwargs):
        raise broken

    real = live_session.run_session
    ready.monkeypatch.setattr(live_session, "run_session", crash)
    code, server, shown = _run(ready, ready.tmp / "study")
    assert code == 4 and server.requests == []
    _unused(ready, shown)
    assert [s["aborted"] for s in _state(ready).study_starts.values()] == [f"the session broke off: {type(broken).__name__}"]
    ready.monkeypatch.setattr(live_session, "run_session", real)
    _works_with_a_new_approval(ready)
    assert live_session.main(["reconcile", "--ledger", str(ready.owner["ledger"])]) == 0
    listed = ready.capsys.readouterr().out
    assert "study start study," in listed and "ended before any model call (the session broke off" in listed
    assert "study start again," in listed and "this is the one study" in listed


def test_a_session_that_ends_without_a_call_and_without_an_error_is_recorded_too(ready):
    real = live_session.run_session
    ready.monkeypatch.setattr(live_session, "run_session", lambda *args, **kwargs: {"host_status": "aborted_player_memory_limit"})
    code, _, shown = _run(ready, ready.tmp / "study")
    assert code == 4
    _unused(ready, shown)
    assert "aborted_player_memory_limit" in next(iter(_state(ready).study_starts.values()))["aborted"]
    ready.monkeypatch.setattr(live_session, "run_session", real)
    _works_with_a_new_approval(ready)


@pytest.mark.parametrize("which", ["study", "approval"])
def test_a_marker_that_cannot_be_written_does_not_use_the_study_up(ready, private_home_note, which):
    """The reviewer's case: PermissionError on a file in the home folder."""
    name = ".react-live-study.used" if which == "study" else ".react-live-approval-"

    def refuse(real):
        def call(path, *args, **kwargs):
            if Path(path).name.startswith(name) and not str(path).endswith(".lock"):
                raise PermissionError(13, "denied")
            return real(path, *args, **kwargs)
        return call

    with ready.monkeypatch.context() as patched:
        patched.setattr("builtins.open", refuse(open))
        code, server, shown = _run(ready, ready.tmp / "study")
    assert code == 3 and server.requests == [] and "study was not started" in shown.err
    _unused(ready, shown)
    assert len(_state(ready).study_starts) == 1
    _works_with_a_new_approval(ready)


def test_a_power_cut_before_the_first_call_does_not_use_the_study_up(ready):
    """Nothing could record a reason. The ledger still proves that no call was reserved, and it lists the start."""
    session = _open(ready)
    lt.claim_approval(session, "study")
    lt.release_study(session)       # as the operating system does when the process is gone
    _works_with_a_new_approval(ready)
    assert live_session.main(["reconcile", "--ledger", str(ready.owner["ledger"])]) == 0
    assert "no reason was recorded" in ready.capsys.readouterr().out


@pytest.mark.parametrize("answer", [REJECTED, (429, {}, t.api_error("rate_limit_error", "x"))])
def test_a_rejected_first_call_uses_the_study_up(ready, answer):
    _run(ready, ready.tmp / "study", script=[answer] * 5)
    assert _state(ready).study_session == "study"
    _renewed(ready)
    code, server, shown = _run(ready, ready.tmp / "study-2")
    assert code == 3 and "already been started, as study" in shown.err and server.requests == []


def test_a_crash_right_after_the_first_reservation_uses_the_study_up(ready, private_home_note):
    def crash(session, **kwargs):
        session.ledger.reserve(session="study", call=1, worst_case="0.01", session_cap="0.5", cumulative_cap="1")
        assert json.loads(private_home_note.with_name(".react-live-study.used").read_text(encoding="utf-8"))["used"] is True
        raise RuntimeError("the machine stopped here")

    real = live_session.run_session
    ready.monkeypatch.setattr(live_session, "run_session", crash)
    code, _, shown = _run(ready, ready.tmp / "study")
    assert code == 4 and "The study is over" in shown.err and "not used up" not in shown.err
    ready.monkeypatch.setattr(live_session, "run_session", real)
    ledger = lt.open_known_ledger(ready.owner["ledger"])
    ledger.reconcile(next(iter(ledger.state().open_reservations)), charged="0", note="the Console shows nothing")
    _renewed(ready)
    code, server, shown = _run(ready, ready.tmp / "study-2")
    assert code == 3 and "already been started" in shown.err and server.requests == [], "also when the call turns out to have cost nothing"


def test_without_the_marker_no_first_call_is_made(ready):
    """The reservation is written, then the marker fails: the call is not sent, and the study is used, which is what is said."""
    real = lt._write_durably

    def fail(note, content):
        if content.get("used") is True:
            raise lt.LiveGateRefused(f"cannot write {note}: PermissionError")
        real(note, content)

    ready.monkeypatch.setattr(lt, "_write_durably", fail)
    code, server, shown = _run(ready, ready.tmp / "study")
    assert server.requests == [] and _state(ready).study_session == "study" and "not used up" not in shown.err
    ready.monkeypatch.setattr(lt, "_write_durably", real)
    _renewed(ready)
    assert _run(ready, ready.tmp / "study-2")[0] == 3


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


def test_an_older_ledger_copy_cannot_forget_the_study(ready, private_home_note):
    before = ready.owner["ledger"].read_bytes()
    assert _run(ready, ready.tmp / "study")[0] == 0
    ready.owner["ledger"].write_bytes(before)
    assert _run(ready, ready.tmp / "study-2")[0] == 3, "the ledger notes refuse the older copy"
    for note in (private_home_note, ready.owner["credential"].parent / lt.LEDGER_NOTE):     # and the marker does without them
        data = json.loads(note.read_text(encoding="utf-8"))
        note.write_text(json.dumps({**data, "tip_sha256": json.loads(before.splitlines()[-1])["sha256"]}), encoding="utf-8")
    code, server, shown = _run(ready, ready.tmp / "study-2")
    assert code == 3 and "already been started, as study" in shown.err and server.requests == []


@pytest.mark.parametrize("content", ["", "[]", "{}", '{"used": 0, "study_start": "x", "session": "s"}', '{"used": false, "study_start": "x", "session": "s"}'])
def test_a_marker_that_the_ledger_does_not_explain_refuses(ready, private_home_note, content):
    private_home_note.with_name(".react-live-study.used").write_text(content, encoding="utf-8")
    code, server, shown = _run(ready, ready.tmp / "study")
    assert code == 3 and server.requests == [] and _state(ready).study_starts == {}


def test_two_starts_at_once_make_one_study(ready):
    first, second = _open(ready), _open(ready)
    lt.claim_approval(first, "study-a")
    with pytest.raises(lt.LiveGateRefused, match="another start of the study is running"):
        lt.claim_approval(second, "study-b")
    assert [s["session"] for s in _state(ready).study_starts.values()] == ["study-a"]
    lt.release_study(first)


def test_even_without_the_lock_only_one_start_can_reserve_a_call(ready):
    first = _open(ready)
    lt.claim_approval(first, "study-a")
    lt.release_study(first)
    _renewed(ready)
    second = _open(ready)
    lt.claim_approval(second, "study-b")
    lt.release_study(second)
    amounts = {"call": 1, "worst_case": "0.01", "session_cap": "0.5", "cumulative_cap": "1"}
    second.ledger.reserve(session="study-b", **amounts)
    with pytest.raises(sl.StudyStarted):
        first.ledger.reserve(session="study-a", **amounts)
    assert _state(ready).study_session == "study-b" and not lt.note_study_abort(second, "x")


def test_no_smoke_test_after_the_study(ready):
    now = datetime.now(timezone.utc)
    smoke = t.authorization(approved_utc=(now + timedelta(seconds=0)).isoformat(), expires_utc=(now + timedelta(days=1)).isoformat(),
                            pricing_verified_utc=now.isoformat())
    session = _open(ready)
    lt.claim_approval(session, "study")
    session.ledger.reserve(session="study", call=1, worst_case="0.01", session_cap="0.5", cumulative_cap="1")
    lt.release_study(session)
    ready.owner["authorization"].write_text(json.dumps({**smoke, "approved_utc": datetime.now(timezone.utc).isoformat()}), encoding="utf-8")
    with pytest.raises(lt.LiveGateRefused, match="no further smoke test"):
        t.gate(ready.owner, now=lambda: datetime.now(timezone.utc))
    with pytest.raises(sl.StudyStarted):
        session.ledger.claim(datetime.now(timezone.utc), session="smoke-2")


# ---------------------------------------------------------------- the pre-registered code
def test_the_code_must_be_the_pre_registered_one(ready):
    ready.code["changed"] = {"PROJECT.md", lt.FLAG_FILE, "src/rewardbench/blindplay/contract.py"}
    with pytest.raises(lt.LiveGateRefused, match="1 other files changed since, first .*contract.py"):
        _open(ready)
    ready.code["changed"] = None
    with pytest.raises(lt.LiveGateRefused, match="git cannot compare"):
        _open(ready)


@pytest.mark.parametrize("before,after", [
    (None, FLAG_ON), (FLAG_OFF, None), (FLAG_OFF, FLAG_ON + "MORE = 1\n"), (FLAG_ON, FLAG_ON), (FLAG_OFF, FLAG_OFF), (FLAG_OFF * 2, FLAG_ON * 2)])
def test_only_the_flag_line_may_differ(ready, before, after):
    ready.code[PREREGISTERED], ready.code[STUDY_COMMIT] = before, after
    with pytest.raises(lt.LiveGateRefused, match="something else than the flag line"):
        _open(ready)


def test_the_pre_registered_commit_must_be_the_one_in_the_record(ready):
    for commit in ("f" * 40, "HEAD", "--output=x"):
        ready.owner["authorization"].write_text(json.dumps({**ready.form, "preregistered_commit": commit}), encoding="utf-8")
        with pytest.raises(lt.LiveGateRefused, match="does not have this line"):
            _open(ready)


RECORDED = "b" * 40


def test_the_study_decision_may_follow_the_record(ready):
    ready.versions[RECORDED] = ready.text["project"].replace(f"> {lt.STUDY_DECISION.replace('YYYY-MM-DD', '2026-12-01')}\n\n", "")
    assert ready.versions[RECORDED] != ready.text["project"]
    _open(ready)


@pytest.mark.parametrize("change", [
    lambda text: text + "\nOn 2026-12-02, I withdraw the study decision.\n", lambda text: text + "\n" + lt.code_line("e" * 40) + "\n",
    lambda text: text.replace("# Project", "# Another project"), lambda text: "Not valid any more:\n\n" + text,
    lambda text: text + "\n> " + lt.STUDY_DECISION.replace("YYYY-MM-DD", "2999-01-01") + "\n"])
def test_nothing_else_in_the_project_file_may_change_after_the_record(ready, change):
    ready.versions[RECORDED] = ready.text["project"]
    _open(ready)
    ready.text["project"] = change(ready.text["project"])
    with pytest.raises(lt.LiveGateRefused, match=f"changed after the commit that added the pre-registration, {RECORDED}"):
        _open(ready)


def test_a_record_that_names_two_commits_is_refused(ready):
    ready.text["project"] += lt.code_line("e" * 40) + "\n"
    with pytest.raises(lt.LiveGateRefused, match="names the study's code 2 times"):
        _open(ready)


def test_an_older_record_may_stay_but_only_the_newest_counts(ready):
    old = lt.code_line("e" * 40)
    ready.versions[PREREGISTERED] = f"# Project\n\n{old}\n"
    ready.text["project"] = ready.text["project"].replace("# Project\n", f"# Project\n\n{old}\n")
    _open(ready)


def test_a_record_git_cannot_find_is_refused(ready):
    ready.monkeypatch.setattr(lt, "_main_commits", lambda auth: ([], STUDY_COMMIT))
    with pytest.raises(lt.LiveGateRefused, match="does not show which commit of main added"):
        _open(ready)


def test_the_run_shows_this_computer_before_the_first_question(ready):
    ready.monkeypatch.setattr(live_session, "check_sandbox", lambda: "f" * 64)
    ready.monkeypatch.setattr(live_session, "check_browser", lambda: "160.0.1.2")
    code, server, shown = _run(ready, ready.tmp / "study", typed="stop\n")
    assert code == 3 and server.requests == []
    for wanted in (f"Runtime-image digest: {'f' * 64}", f"Platform (OS build): {live_session.platform.platform()}", "Chromium build: 160.0.1.2, Playwright "):
        assert wanted in shown.out and shown.out.index(wanted) < shown.out.index("Counted so far")


def test_the_comparison_reads_real_commits(tmp_path, monkeypatch):
    def git(*args):
        return subprocess.run(["git", "-c", "user.name=x", "-c", "user.email=x@example.com", "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false", *args], cwd=tmp_path, check=True,
                              capture_output=True, text=True).stdout.strip()

    def commit(**files):
        for name, text in files.items():
            path = tmp_path / {"flag": lt.FLAG_FILE, "project": "PROJECT.md", "other": "other.py"}[name]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")
        git("add", "-A")
        git("commit", "-q", "-m", "x")
        return git("rev-parse", "HEAD")

    git("init", "-q")
    monkeypatch.setattr(lt, "REPOSITORY", tmp_path)
    old = commit(flag=FLAG_OFF, project="a", other="1")
    check = lambda new, base=old: lt._check_code(SimpleNamespace(preregistered_commit=base, git_commit=new))  # noqa: E731
    check(commit(flag=FLAG_ON, project="b"))
    with pytest.raises(lt.LiveGateRefused, match="other.py"):
        check(commit(other="2"))
    with pytest.raises(lt.LiveGateRefused, match="git cannot compare"):
        check(old, "0" * 40)
    real = (t.PACKAGE.parents[2] / lt.FLAG_FILE).read_text(encoding="utf-8")
    assert real.count(lt.FLAG_LINE.format(False)) + real.count(lt.FLAG_LINE.format(True)) == 1


DECISION = "\n> " + lt.STUDY_DECISION.replace("YYYY-MM-DD", "2026-12-01") + "\n"


class Repo:
    """Real commits: ``main`` as on GitHub, seen as ``origin/main``, and the flag commit on its own branch."""

    def __init__(self, folder):
        self.folder = folder
        folder.mkdir()
        self.git("init", "-q", "-b", "main")
        self.commit(**{lt.FLAG_FILE: FLAG_OFF, "PROJECT.md": "# Project\n\nCap: $1.00.\n"})
        self.code = self.git("rev-parse", "HEAD")
        self.recorded = f"# Project\n\nCap: $1.00.\n\n{lt.code_line(self.code)}\n"

    def git(self, *args):
        return subprocess.run(["git", "-c", "user.name=x", "-c", "user.email=x@example.com", "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false", *args],
                              cwd=self.folder, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, **files):
        for name, text in files.items():
            path = self.folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="")
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", "x")
        return self.git("rev-parse", "HEAD")

    def project(self, text):
        return self.commit(**{"PROJECT.md": text})

    def merged(self, *texts, squash=False):
        """A pull request with one commit for each text, merged into main."""
        self.git("switch", "-q", "-C", "pr", "main")
        for text in texts:
            self.project(text)
        self.git("switch", "-q", "main")
        self.git("merge", "-q", *(["--squash"] if squash else ["--no-ff", "-m", "merge"]), "pr")
        if squash:
            self.git("commit", "-q", "-m", "squashed")

    def flag(self, start="main"):
        self.git("switch", "-q", "-C", "live", start)
        return self.commit(**{lt.FLAG_FILE: FLAG_ON})

    def check(self, new, *, code=None, fetched="main"):
        if fetched:
            self.git("update-ref", "refs/remotes/origin/main", fetched)
        auth = SimpleNamespace(preregistered_commit=code or self.code, git_commit=new)
        lt._check_code(auth)
        lt._check_record(auth, now=datetime.now(timezone.utc))


@pytest.fixture
def repo(tmp_path, monkeypatch):
    made = Repo(tmp_path / "repo")
    monkeypatch.setattr(lt, "REPOSITORY", made.folder)
    return made


@pytest.mark.parametrize("flow", ["record, then decision", "together", "squashed record, merged decision", "merged with corrections", "CRLF", "again"])
def test_the_documented_ways_to_pre_register_work(repo, flow):
    both = repo.recorded + DECISION
    code = None
    if flow == "together":
        repo.project(both)
    elif flow == "squashed record, merged decision":
        repo.merged(repo.recorded + "draft\n", repo.recorded, squash=True)
        repo.merged(both)
    elif flow == "merged with corrections":
        repo.merged(repo.recorded + "draft\n", repo.recorded)
        repo.merged(both)
    elif flow == "CRLF":
        repo.project(repo.recorded)
        repo.project(both.replace("\n", "\r\n"))
    else:
        repo.project(repo.recorded)
        repo.project(both)
    if flow == "again":     # something changed, so the owner pre-registered from the new commit and decided again
        code = repo.project(repo.recorded.replace("$1.00", "$0.90"))
        repo.project(repo.recorded.replace("$1.00", "$0.90") + "\n" + lt.code_line(code) + "\n" + DECISION)
    repo.check(repo.flag(), code=code)


@pytest.mark.parametrize("change", ["\nOn 2026-12-02, I withdraw the study decision.\n", "cap", "\n" + lt.code_line("e" * 40) + "\n", "\n## Study decision\n" + DECISION])
@pytest.mark.parametrize("merged", [False, True])
def test_a_later_change_on_main_is_refused(repo, change, merged):
    repo.project(repo.recorded)
    text = repo.recorded.replace("$1.00", "$2.00") if change == "cap" else repo.recorded + change
    repo.merged(text) if merged else repo.project(text)
    with pytest.raises(lt.LiveGateRefused, match="changed after the commit that added"):
        repo.check(repo.flag())


def test_a_change_on_main_after_the_flag_commit_is_refused_too(repo):
    repo.project(repo.recorded + DECISION)
    flag = repo.flag()
    repo.check(flag)
    repo.git("switch", "-q", "main")
    repo.project(repo.recorded + DECISION + "\nOn 2026-12-02, I withdraw this.\n")
    with pytest.raises(lt.LiveGateRefused, match="changed after the commit that added"):
        repo.check(flag)


@pytest.mark.parametrize("later", ["\nI withdraw the study decision.\n", "cap"])
def test_main_merged_into_the_flag_branch_is_refused(repo, later):
    """The reviewer's first case: seen from the flag branch, one merge added the record and its change together."""
    flag = repo.flag(repo.code)
    repo.git("switch", "-q", "main")
    repo.project(repo.recorded + DECISION)
    repo.project(repo.recorded.replace("$1.00", "$2.00") + DECISION if later == "cap" else repo.recorded + DECISION + later)
    repo.git("switch", "-q", "live")
    repo.git("merge", "-q", "--no-ff", "-m", "main", "main")
    assert repo.git("rev-parse", "HEAD~1") == flag
    with pytest.raises(lt.LiveGateRefused, match="exactly one parent"):
        repo.check(repo.git("rev-parse", "HEAD"))


def test_a_shallow_clone_is_refused(repo, tmp_path, monkeypatch):
    """The reviewer's second case: the change of the cap lies in the part of the history that is missing."""
    repo.project(repo.recorded)
    repo.project(repo.recorded.replace("$1.00", "$2.00") + DECISION)
    flag = repo.flag()
    shallow = tmp_path / "shallow"
    repo.git("clone", "-q", "--depth", "2", "--no-single-branch", repo.folder.as_uri(), str(shallow))
    repo.folder = shallow
    repo.git("fetch", "-q", "--depth", "1", "origin", repo.code)
    monkeypatch.setattr(lt, "REPOSITORY", shallow)
    with pytest.raises(lt.LiveGateRefused, match="whole history.*fresh, complete clone"):
        repo.check(flag, fetched=None)


def test_an_orphan_branch_is_refused(repo):
    repo.project(repo.recorded)
    repo.git("switch", "-q", "--orphan", "other")
    repo.commit(**{lt.FLAG_FILE: FLAG_OFF, "PROJECT.md": repo.recorded.replace("$1.00", "$2.00") + DECISION})
    with pytest.raises(lt.LiveGateRefused, match="must be a commit of main"):
        repo.check(repo.flag("other"))
    with pytest.raises(lt.LiveGateRefused, match="not a commit of main before"):    # also if somebody calls it main
        repo.check(repo.git("rev-parse", "live"), fetched="other")


@pytest.mark.parametrize("how", ["replace", "file"])
def test_a_rewritten_history_is_refused(repo, how):
    """The flag commit's real parent has a changed cap. A graft makes git show the recorded text's commit chain without that change."""
    repo.project(repo.recorded)
    changed = repo.project(repo.recorded.replace("$1.00", "$2.00") + DECISION)
    flag = repo.flag()
    if how == "replace":
        repo.git("replace", "--graft", changed, repo.code)
        why = "changed after the commit that added"
    else:
        (repo.folder / ".git" / "info").mkdir(exist_ok=True)
        (repo.folder / ".git" / "info" / "grafts").write_text(f"{changed} {repo.code}\n", encoding="utf-8")
        why = "history of this copy of the repository was altered"
    with pytest.raises(lt.LiveGateRefused, match=why):
        repo.check(flag)


def test_a_flag_commit_that_does_more_is_refused(repo):
    """What it changes is compared with its parent too, so it cannot bring the decision itself."""
    repo.project(repo.recorded)
    repo.git("switch", "-q", "-C", "live", "main")
    with pytest.raises(lt.LiveGateRefused, match="something else than the flag line"):
        repo.check(repo.commit(**{lt.FLAG_FILE: FLAG_ON, "PROJECT.md": repo.recorded + DECISION}))


def test_a_flag_branch_with_two_commits_is_refused(repo):
    repo.project(repo.recorded + DECISION)
    repo.flag()
    with pytest.raises(lt.LiveGateRefused, match="must be a commit of main"):
        repo.check(repo.commit(**{lt.FLAG_FILE: FLAG_ON}))


def test_without_a_known_main_it_is_refused(repo):
    repo.project(repo.recorded + DECISION)
    with pytest.raises(lt.LiveGateRefused, match="git fetch origin main"):
        repo.check(repo.flag(), fetched=None)


def test_the_guides_launch_steps_pass_in_a_fresh_clone(repo, tmp_path, monkeypatch):
    repo.merged(repo.recorded)
    repo.merged(repo.recorded + DECISION)
    clone = tmp_path / "clone"
    repo.git("clone", "-q", repo.folder.as_uri(), str(clone))
    repo.folder = clone
    monkeypatch.setattr(lt, "REPOSITORY", clone)
    repo.git("switch", "-q", "-c", "live/study-1")
    path = clone / lt.FLAG_FILE
    path.write_bytes(path.read_bytes().replace(b"\nLIVE_CALLS_PERMITTED = False", b"\nLIVE_CALLS_PERMITTED = True"))
    repo.git("commit", "-q", "-am", "open")
    assert lt.git_state() == {"commit": repo.git("rev-parse", "HEAD"), "dirty": False}
    repo.check(repo.git("rev-parse", "HEAD"), fetched=None)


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
