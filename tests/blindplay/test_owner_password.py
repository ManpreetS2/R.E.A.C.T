"""The owner's password as the final yes. Mock API on loopback, fake key."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from rewardbench.blindplay import live_session, live_transport as lt, owner_password as op

sys.path.insert(0, str(Path(__file__).resolve().parent))     # pytest runs in importlib mode
import test_live_transport as base  # noqa: E402
from test_live_transport import api, live_flag, loopback_only, owner  # noqa: E402, F401 - fixtures

PASSWORD = "correct horse 9"


def private(path, text):
    path.write_text(text, encoding="utf-8")
    path.chmod(0o600)
    return path


@pytest.fixture
def typed(owner, tmp_path):  # noqa: F811
    op.store(PASSWORD, owner["credential"].with_name(op.FILE_NAME))
    return private(tmp_path / "typed.txt", PASSWORD + "\n")


def run(owner, monkeypatch, out, api, password_file, total="0"):  # noqa: F811
    """The run command with a password, and with an input that is no terminal."""
    main = live_session.main
    monkeypatch.setattr(live_session, "main", lambda argv: main(argv + ["--owner-password-file", str(password_file), "--console-total", total]))
    try:
        result = base._command(owner, monkeypatch, out, api=api, typed="")
    finally:
        monkeypatch.setattr(live_session, "main", main)
    return result


def test_only_a_hash_is_stored_and_it_is_never_replaced(tmp_path):
    target = tmp_path / op.FILE_NAME
    op.store(PASSWORD, target)
    before = target.read_bytes()
    assert PASSWORD.encode() not in before
    op.check(PASSWORD, target)
    with pytest.raises(lt.LiveGateRefused, match="already set"):
        op.store("another password", target)
    assert target.read_bytes() == before
    with pytest.raises(lt.LiveGateRefused, match="at least"):
        op.store("short", tmp_path / "other.json")
    with pytest.raises(lt.LiveGateRefused, match="outside the repository"):
        op.store(PASSWORD, lt.REPOSITORY / op.FILE_NAME)


@pytest.mark.parametrize("wrong", ["", "correct horse", PASSWORD.upper(), PASSWORD + " "])
def test_a_wrong_password_is_refused_without_showing_it(tmp_path, wrong):
    target = tmp_path / op.FILE_NAME
    op.store(PASSWORD, target)
    with pytest.raises(lt.LiveGateRefused, match="wrong password") as caught:
        op.check(wrong, target)
    assert not wrong or wrong not in str(caught.value)


@pytest.mark.parametrize("damage", ["", "{}", "[]", '{"schema": 1, "salt": 2, "hash": 3}'])
def test_a_damaged_hash_file_is_refused(tmp_path, damage):
    with pytest.raises(lt.LiveGateRefused, match="damaged"):
        op.check(PASSWORD, private(tmp_path / op.FILE_NAME, damage))


def test_the_password_starts_a_session_without_a_terminal(owner, api, live_flag, monkeypatch, tmp_path, capsys, typed):  # noqa: F811
    base._screen_only_host(monkeypatch, base.Game())
    code, server = run(owner, monkeypatch, tmp_path / "smoke-1", api, typed)
    shown = capsys.readouterr()
    assert code == 0 and server.requests, shown
    assert PASSWORD not in shown.out + shown.err + owner["ledger"].read_text(encoding="utf-8")
    totals = [r for r in map(json.loads, owner["ledger"].read_text(encoding="utf-8").splitlines()) if r["event"] == "console_total_confirmed"]
    assert [r["confirmed_with"] for r in totals] == ["password"]
    code, server = run(owner, monkeypatch, tmp_path / "smoke-2", api, typed)
    assert code == 3 and server.requests == [], "one approval, one session, also with the right password"


@pytest.mark.parametrize("case,why", [("wrong", "wrong password"), ("unset", "cannot read the stored password hash"), ("missing", "cannot read the password file"),
                                      ("more", "run the command at a terminal"), ("total", "not a USD amount")])
def test_nothing_starts_without_the_right_password_and_total(owner, api, live_flag, monkeypatch, tmp_path, capsys, typed, case, why):  # noqa: F811
    base._screen_only_host(monkeypatch, base.Game())
    if case == "wrong":
        private(typed, "something else")
    elif case == "unset":
        owner["credential"].with_name(op.FILE_NAME).unlink()
    elif case == "missing":
        typed.unlink()
    code, server = run(owner, monkeypatch, tmp_path / "smoke-1", api, typed, total={"more": "0.05", "total": "none"}.get(case, "0"))
    assert code == 3 and server.requests == [] and server.checks == [] and why in capsys.readouterr().err
    assert "console_total_confirmed" not in owner["ledger"].read_text(encoding="utf-8")


def test_the_two_options_belong_together(owner, tmp_path):  # noqa: F811
    files = ["run", "--authorization", "a", "--credential", "c", "--ledger", "l", "--out", "o"]
    for extra in (["--console-total", "0"], ["--owner-password-file", "p"]):
        with pytest.raises(SystemExit):
            live_session.main(files + extra)
