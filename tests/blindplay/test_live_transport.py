"""The live transport and its gate, against a local mock HTTP server. **No request can leave this machine.**

An autouse fixture makes any connection to anything but the loopback interface fail the test. The API key here is fake, and the
gate is opened only by monkeypatching the flag inside a test; a test pins the real flag as False.
"""

from __future__ import annotations

import ast
import hashlib
import http.client
import importlib.util
import io
import json
import os
import re
import socket
import struct
import subprocess
import sys
import threading
import time
import zlib
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from rewardbench.blindplay import (contract, host as host_mod, live_session, live_transport as lt, model_gateway as mg,
                                   model_providers as mp, offline_demo, spend_ledger as sl)

PACKAGE = Path(contract.__file__).resolve().parent
FAKE_KEY = "sk-ant-api03-FAKEFAKEFAKEFAKEFAKEFAKE-not-a-real-key"
NOW = datetime(2026, 10, 30, 12, 0, tzinfo=timezone.utc)
COMMIT = "a" * 40
CLEAN = lambda: {"commit": COMMIT, "dirty": False}  # noqa: E731
CHECK_BROWSER = getattr(live_session, "check_browser", None)
CHECK_SANDBOX = getattr(live_session, "check_sandbox", None)
REAL_PLATFORM = getattr(lt, "_platform", lambda: sys.platform)      # before conftest.py replaces them for the other tests


@pytest.fixture(autouse=True)
def loopback_only(monkeypatch):
    real_connect = socket.socket.connect
    real_create = socket.create_connection

    def connect(self, address):
        if self.family == socket.AF_INET and address[0] != "127.0.0.1":
            pytest.fail(f"a test tried to reach {address}")
        return real_connect(self, address)

    def create(address, *args, **kwargs):
        if address[0] != "127.0.0.1":
            pytest.fail(f"a test tried to reach {address}")
        return real_create(address, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "create_connection", create)
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL"):
        monkeypatch.delenv(name, raising=False)


def message(content, stop="tool_use", usage=None, model="claude-haiku-5-5", **extra):
    return {"id": "msg_1", "type": "message", "role": "assistant", "model": model, "content": content, "stop_reason": stop,
            "usage": usage or {"input_tokens": 2500, "output_tokens": 50}, **extra}


def tool_use(call_id="toolu_1", keys=("ArrowUp",), frames=30, name="act"):
    return {"type": "tool_use", "id": call_id, "name": name, "input": {"keys": list(keys), "frames": frames}}


class MockApi:
    """A real HTTP server on loopback that answers from a script: (status, headers, body-or-bytes), or a callable.
    ``check`` is the answer to the free key check, which is kept apart from the paid requests."""

    def __init__(self, script, check=(200, {"input_tokens": 9})):
        self.script = list(script)
        self.requests = []
        self.checks = []
        self.check = check
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["content-length"]))
                if self.path == "/v1/messages/count_tokens":
                    outer.checks.append({"headers": {k.lower(): v for k, v in self.headers.items()}, "body": json.loads(body)})
                    if callable(outer.check):
                        outer.check(self.wfile)
                        return      # the connection just closes
                    data = outer.check[1] if isinstance(outer.check[1], bytes) else json.dumps(outer.check[1]).encode()
                    self.send_response(outer.check[0])
                    self.send_header("content-length", str(len(data)))
                    self.end_headers()
                    try:
                        self.wfile.write(data)
                    except OSError:
                        pass
                    return
                outer.requests.append({"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}, "body": json.loads(body)})
                item = outer.script.pop(0) if outer.script else (200, {}, message([{"type": "text", "text": "done"}], "end_turn"))
                if callable(item):
                    item = item()
                status, headers, payload = item
                data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                self.send_response(status)
                for key, value in {"content-type": "application/json", "request-id": "req_test", **headers}.items():
                    self.send_header(key, value)
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                try:
                    self.wfile.write(data)
                except OSError:
                    pass

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def connection(self, timeout):
        return http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=timeout)

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def api():
    servers = []

    def build(script=()):
        server = MockApi(script)
        servers.append(server)
        return server
    yield build
    for server in servers:
        server.close()


def authorization(**overrides):
    settings = dict(lt.PILOT_CANDIDATE)
    settings.update({k: v for k, v in overrides.items() if k in settings})
    fields = {"schema": lt.AUTHORIZATION_SCHEMA, "approved_by": "pytest", "approved_utc": (NOW - timedelta(hours=1)).isoformat(),
              "expires_utc": (NOW + timedelta(days=1)).isoformat(), "pricing_verified_utc": NOW.isoformat(), "git_commit": COMMIT,
              "config_sha256": lt.build_config(settings).sha256(), **settings}
    fields.update(overrides)
    return fields


@pytest.fixture
def owner(tmp_path):
    """Files as the owner would create them, outside the repository."""
    credential = tmp_path / "anthropic.key"
    credential.write_text(FAKE_KEY + "\n", encoding="utf-8")
    credential.chmod(0o600)
    auth = tmp_path / "authorization.json"
    auth.write_text(json.dumps(authorization()), encoding="utf-8")
    return {"credential": credential, "authorization": auth, "ledger": tmp_path / "live_ledger.jsonl"}


@pytest.fixture
def live_flag(monkeypatch):
    monkeypatch.setattr(mg, "LIVE_CALLS_PERMITTED", True)


def gate(owner, connection=lambda timeout: pytest.fail("no connection expected"), **kwargs):
    kwargs.setdefault("state", CLEAN)
    kwargs.setdefault("now", lambda: NOW)
    return lt.open_gate(authorization_path=owner["authorization"], credential_path=owner["credential"], ledger_path=owner["ledger"],
                        connection_factory=connection, **kwargs)


# ---------------------------------------------------------------- closed by default
def test_the_real_flag_is_false():
    assert mg.LIVE_CALLS_PERMITTED is False


def test_closed_gate_looks_at_nothing(tmp_path):
    missing = tmp_path / "does-not-exist"
    with pytest.raises(mg.LiveCallsDisabled):
        lt.open_gate(authorization_path=missing, credential_path=missing, ledger_path=missing)
    assert not missing.exists(), "not even a ledger is created"


def test_closed_gate_never_reads_the_credential(owner, monkeypatch):
    monkeypatch.setattr(lt, "read_credential", lambda path: pytest.fail("the credential was read"))
    with pytest.raises(mg.LiveCallsDisabled):
        gate(owner)
    assert not owner["ledger"].exists()


def test_transport_refuses_at_send_time_if_the_flag_is_off(owner, api, live_flag, monkeypatch):
    server = api()
    session = gate(owner, connection=server.connection)
    monkeypatch.setattr(mg, "LIVE_CALLS_PERMITTED", False)
    with pytest.raises(mg.LiveCallsDisabled):
        session.transport.send({"model": "claude-haiku-5-5"}, 1.0)
    assert server.requests == []


def test_cli_refuses_with_the_gate_closed(owner, tmp_path, capsys):
    code = live_session.main(["run", "--authorization", str(owner["authorization"]), "--credential", str(owner["credential"]),
                              "--ledger", str(owner["ledger"]), "--out", str(tmp_path / "out")])
    assert code == 3 and "disabled" in capsys.readouterr().err
    assert not (tmp_path / "out").exists() and not owner["ledger"].exists()


def test_gateway_refuses_a_live_transport_while_the_flag_is_off(owner, api, live_flag, monkeypatch):
    session = gate(owner, connection=api().connection)
    monkeypatch.setattr(mg, "LIVE_CALLS_PERMITTED", False)
    with pytest.raises(mg.LiveCallsDisabled):
        mg.VisionGateway(session.config, session.adapter, session.transport, session.ledger, session_id="s")


# ---------------------------------------------------------------- only this module may touch the network
def _imports(path):
    names = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.add(node.module or "")
            names.update(f"{node.module}.{a.name}" for a in node.names)
    return names


@pytest.mark.parametrize("module", ["host.py", "model_gateway.py", "model_providers.py", "spend_ledger.py", "offline_demo.py", "session.py",
                                    "serve.py", "referee.py", "replay.py", "contract.py", "player_runtime/runtime.py", "player_runtime/probes.py"])
def test_nothing_else_imports_the_live_transport(module):
    assert not any("live_transport" in n or "live_session" in n for n in _imports(PACKAGE / module)), module


def test_the_sandbox_image_cannot_contain_the_live_transport():
    assert sorted(p.name for p in (PACKAGE / "player_runtime").glob("*.py")) == ["probes.py", "runtime.py"]


def test_live_transport_uses_no_sdk_and_reads_no_key_from_the_environment():
    names = _imports(PACKAGE / "live_transport.py")
    assert not {n.split(".")[0] for n in names} & {"anthropic", "openai", "requests", "httpx", "httpx2", "urllib", "aiohttp", "keyring"}
    text = (PACKAGE / "live_transport.py").read_text(encoding="utf-8")
    assert "os.getenv" not in text and "environ[" not in text and "environ.get" not in text
    assert re.findall(r"os\.environ", text) == ["os.environ"], "only passed to the check that refuses ambient credentials"


def test_host_is_pinned_to_tls_and_the_official_endpoint():
    conn = lt._https_connection(1.0)
    assert isinstance(conn, http.client.HTTPSConnection) and conn.host == "api.anthropic.com" and conn.port == 443
    assert conn._context.verify_mode.name == "CERT_REQUIRED" and conn._context.check_hostname is True
    assert (lt.MESSAGES_PATH, lt.ANTHROPIC_VERSION) == ("/v1/messages", "2023-06-01")


# ---------------------------------------------------------------- what opens the gate
@pytest.mark.parametrize("name", ["ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL"])
def test_a_credential_in_the_environment_is_refused_and_not_echoed(owner, live_flag, monkeypatch, name):
    monkeypatch.setenv(name, FAKE_KEY)
    with pytest.raises(lt.LiveGateRefused, match=name) as err:
        gate(owner)
    assert FAKE_KEY not in str(err.value)


@pytest.mark.parametrize("change,why", [
    ({"approved_by": "OWNER_NAME"}, "filled in"),
    ({"git_commit": "OWNER_COMMIT"}, "filled in"),
    ({"approved_by": "   "}, "filled in"),
    ({"schema": "other"}, "schema"),
    ({"extra": "field"}, "exactly"),
    ({"max_model_calls": "30"}, "wrong type"),
    ({"max_model_calls": True}, "wrong type"),
    ({"thinking": "adaptive"}, "not supported"),
    ({"provider": "openai"}, "only the anthropic"),
    ({"session_cap_usd": "5.00", "cumulative_cap_usd": "5.00", "config_sha256": "0" * 64}, "config_sha256"),
    ({"model_id": "claude-opus-5-5", "config_sha256": "0" * 64}, "config_sha256"),
    ({"expires_utc": (NOW - timedelta(minutes=1)).isoformat()}, "expired"),
    ({"expires_utc": (NOW + timedelta(days=30)).isoformat()}, "at most"),
    ({"approved_utc": (NOW + timedelta(hours=1)).isoformat()}, "future"),
    ({"approved_utc": "yesterday"}, "ISO"),
    ({"approved_utc": "2026-10-30T11:00:00"}, "time zone"),
    ({"pricing_verified_utc": (NOW - timedelta(days=8)).isoformat()}, "checked"),
    ({"git_commit": "b" * 40}, "exact authorized commit"),
    ({"session_cap_usd": "not money"}, "not valid"),
    ({"session_cap_usd": "2.00"}, "not valid"),
])
def test_authorization_problems_refuse_the_gate(owner, live_flag, change, why):
    settings = authorization()
    settings.update(change)
    if not {"config_sha256", "session_cap_usd", "provider", "model_id", "thinking"} & set(change):
        pass
    elif "config_sha256" not in change and "session_cap_usd" not in change:
        rebuilt = {k: settings[k] for k in lt.PILOT_CANDIDATE}
        settings["config_sha256"] = lt.build_config(rebuilt).sha256()
    owner["authorization"].write_text(json.dumps(settings), encoding="utf-8")
    with pytest.raises(lt.LiveGateRefused, match=why):
        gate(owner)
    assert not owner["ledger"].exists()


def test_raising_a_cap_without_a_new_hash_is_refused(owner, live_flag):
    settings = authorization()
    settings["session_cap_usd"] = "0.90"
    owner["authorization"].write_text(json.dumps(settings), encoding="utf-8")
    with pytest.raises(lt.LiveGateRefused, match="config_sha256"):
        gate(owner)


@pytest.mark.parametrize("bad", ["not json", "[]", "null"])
def test_unreadable_authorization(owner, live_flag, bad):
    owner["authorization"].write_text(bad, encoding="utf-8")
    with pytest.raises(lt.LiveGateRefused):
        gate(owner)


def test_missing_authorization(owner, live_flag):
    owner["authorization"].unlink()
    with pytest.raises(lt.LiveGateRefused, match="authorization file"):
        gate(owner)


@pytest.mark.parametrize("state", [{"commit": COMMIT, "dirty": True}, {"commit": COMMIT, "dirty": None}, {"commit": None, "dirty": None}])
def test_a_dirty_or_unknown_checkout_is_refused(owner, live_flag, state):
    with pytest.raises(lt.LiveGateRefused, match="clean"):
        gate(owner, state=lambda: state)


@pytest.mark.parametrize("content", ["", "not-a-key", "sk-other-abcdefghijklmnopqrstuvwxyz", "sk-ant-short",
                                     "sk-ant-api03-has spaces in it and more text", FAKE_KEY + "\n" + FAKE_KEY, "x" * 2000])
def test_bad_credentials_are_refused_without_being_echoed(owner, live_flag, content):
    owner["credential"].write_text(content, encoding="utf-8")
    with pytest.raises(lt.LiveGateRefused) as err:
        gate(owner)
    assert content.strip() == "" or content not in str(err.value)
    assert not owner["ledger"].exists(), "nothing is created until the credential is good"


def test_a_credential_inside_the_repository_is_refused(owner, live_flag, monkeypatch):
    monkeypatch.setattr(lt, "REPOSITORY", owner["credential"].parent)
    with pytest.raises(lt.LiveGateRefused, match="outside the repository"):
        gate(owner)


def test_missing_credential(owner, live_flag):
    owner["credential"].unlink()
    with pytest.raises(lt.LiveGateRefused, match="credential file"):
        gate(owner)


def test_a_credential_readable_by_others_is_refused(owner, live_flag, monkeypatch):
    if lt.sys.platform == "win32":
        monkeypatch.setattr(lt, "_windows_acl_is_private", lambda path: False)
    else:
        owner["credential"].chmod(0o644)
    with pytest.raises(lt.LiveGateRefused, match="(readable by other|private to your user)"):
        gate(owner)


@pytest.mark.skipif(lt.sys.platform != "win32", reason="Windows ACLs")
def test_credential_shared_with_everyone_is_refused_by_the_real_gate_without_patching(owner, live_flag):
    """No monkeypatching: grant Everyone read on the real fixture credential with icacls and run the real gate."""
    import subprocess
    assert gate(owner) is not None, "precondition: the fixture credential is accepted before the grant"
    owner["ledger"].unlink(missing_ok=True)
    done = subprocess.run(["icacls", str(owner["credential"]), "/grant", "*S-1-1-0:R"], capture_output=True, text=True)
    assert done.returncode == 0, f"icacls failed: {done.stdout!r}"
    with pytest.raises(lt.LiveGateRefused, match="readable by other"):
        gate(owner)
    assert not owner["ledger"].exists()


@pytest.mark.parametrize("sddl, private", [
    ("O:S-1-5-21-1-2-3-1001G:S-1-5-21-1-2-3-513D:PAI(A;;FA;;;S-1-5-21-1-2-3-1001)", True),
    ("O:BAD:PAI(A;;FA;;;SY)(A;;FA;;;BA)(A;;FA;;;S-1-5-21-1-2-3-1001)", True),
    ("O:BAD:PAI(A;;FR;;;WD)", False),                        # Everyone
    ("O:BAD:PAI(A;;FA;;;S-1-5-21-1-2-3-1001)(A;;0x1200a9;;;BU)", False),   # Users
    ("O:BAD:PAI(A;;FR;;;AU)", False),                        # Authenticated Users
    ("O:BAD:PAI(A;;FR;;;AC)", False),                        # ALL APPLICATION PACKAGES
    ("O:BAD:PAI(A;;FR;;;S-1-15-2-1)", False),
    ("O:BAD:PAI(A;;FR;;;S-1-15-2-2618405040-1-2-3-4-5-6)", False),   # one AppContainer package
    ("O:BAD:PAI(A;;FR;;;S-1-1-0)", False),                   # Everyone, numeric (any display language)
    ("O:BAD:PAI(D;;FR;;;WD)(A;;FA;;;SY)", True),             # a DENY for Everyone grants nothing
])
def test_sddl_trustee_check_is_language_independent(sddl, private):
    assert lt._sddl_is_private(sddl, "S-1-5-21-1-2-3-1001") is private


@pytest.mark.skipif(lt.sys.platform != "win32", reason="Windows ACLs")
def test_real_windows_acl_check_on_real_files(tmp_path):
    """The check was only ever monkeypatched before. Run it on real files with real icacls."""
    import os
    import subprocess
    user = os.environ["USERNAME"]

    def make(name, *grants):
        f = tmp_path / name
        f.write_text("x")
        done = subprocess.run(["icacls", str(f), "/inheritance:r", "/grant:r", f"{user}:F", *grants], capture_output=True)
        assert done.returncode == 0, f"icacls failed for {grants}: {done.stdout!r}"   # fail, never pass vacuously
        return f

    mine = make("mine.key")
    assert lt._windows_acl_is_private(mine) is True, (lt._file_owner_and_dacl_sddl(mine), lt._current_user_sid())
    assert lt._windows_acl_is_private(make("everyone.key", "/grant", "*S-1-1-0:R")) is False
    assert lt._windows_acl_is_private(make("users.key", "/grant", "*S-1-5-32-545:R")) is False
    assert lt._windows_acl_is_private(make("auth.key", "/grant", "*S-1-5-11:R")) is False
    assert lt._windows_acl_is_private(make("allpkg.key", "/grant", "*S-1-15-2-1:R")) is False
    assert lt._windows_acl_is_private(tmp_path / "missing.key") is False   # unreadable ACL: refuse


def test_a_linked_credential_is_refused(owner, live_flag, tmp_path):
    link = tmp_path / "link.key"
    try:
        link.symlink_to(owner["credential"])
    except OSError:
        pytest.skip("this account may not create symbolic links")
    owner["credential"] = link
    with pytest.raises(lt.LiveGateRefused, match="regular file"):
        gate(owner)


def test_a_valid_gate_opens_and_hides_the_key(owner, live_flag):
    session = gate(owner)
    assert session.config.model_id == "claude-haiku-5-5" and session.config.max_model_calls == 30
    assert session.adapter.settings() == (("effort", "low"), ("thinking", "disabled"))
    for shown in (repr(session.transport), str(session.transport._secret), repr(session.transport._secret), f"{session.transport._secret}", repr(session)):
        assert FAKE_KEY not in shown
    with pytest.raises(TypeError):
        import pickle
        pickle.dumps(session.transport._secret)


def test_new_ledger_includes_historical_spending_and_is_live(owner, live_flag):
    session = gate(owner)
    assert session.ledger.mode == sl.MODE_LIVE and session.ledger.state().spent == Decimal("0.106019")
    gate(owner)   # reopening adds nothing
    assert session.ledger.state().spent == Decimal("0.106019")


def test_an_existing_ledger_without_the_balance_is_refused(owner, live_flag):
    sl.SpendLedger(owner["ledger"], mode=sl.MODE_LIVE)
    with pytest.raises(lt.LiveGateRefused, match="opening balance"):
        gate(owner)


def test_a_mock_ledger_cannot_become_a_live_one(owner, live_flag):
    sl.SpendLedger(owner["ledger"], mode=sl.MODE_OFFLINE_MOCK)
    with pytest.raises(sl.LedgerCorrupt):
        gate(owner)


def test_gateway_binds_the_transport_to_the_exact_configuration(owner, live_flag):
    session = gate(owner)
    other = lt.build_config({**lt.PILOT_CANDIDATE, "max_model_calls": 29})
    with pytest.raises(mg.LiveCallsDisabled, match="not authorized"):
        mg.VisionGateway(other, session.adapter, session.transport, session.ledger, session_id="s")
    mock_ledger = sl.SpendLedger(owner["ledger"].with_name("mock.jsonl"), mode=sl.MODE_OFFLINE_MOCK)
    with pytest.raises(mg.LiveCallsDisabled, match="live ledger"):
        mg.VisionGateway(session.config, session.adapter, session.transport, mock_ledger, session_id="s")
    with pytest.raises(ValueError, match="disagree"):
        mg.VisionGateway(session.config, mp.AnthropicMessagesAdapter(effort="low"), session.transport, session.ledger, session_id="s")


# ---------------------------------------------------------------- the human step
class Terminal(io.StringIO):
    def __init__(self, text, tty=True):
        super().__init__(text)
        self._tty = tty

    def isatty(self):
        return self._tty


def test_a_person_must_type_the_exact_sentence_at_a_terminal():
    auth = lt.LiveAuthorization(**authorization())
    sentence = "SPEND UP TO 0.50 USD ON claude-haiku-5-5"
    assert live_session.confirmation_sentence(auth) == sentence
    live_session.require_human(auth, stdin=Terminal(sentence + "\n"), stdout=io.StringIO())
    for typed in ("yes\n", sentence.lower() + "\n", "\n", ""):
        with pytest.raises(lt.LiveGateRefused, match="not confirmed"):
            live_session.require_human(auth, stdin=Terminal(typed), stdout=io.StringIO())
    with pytest.raises(lt.LiveGateRefused, match="real terminal"):
        live_session.require_human(auth, stdin=Terminal(sentence + "\n", tty=False), stdout=io.StringIO())


def test_template_approves_nothing_and_is_refused_until_filled_in(owner, live_flag, capsys):
    assert live_session.main(["template"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["approved_by"] == "OWNER_NAME" and printed["model_id"] == "claude-haiku-5-5"
    assert (printed["max_episodes"], printed["max_model_calls"], printed["session_cap_usd"], printed["cumulative_cap_usd"]) == (1, 30, "0.50", "1.00")
    assert printed["opening_balance_usd"] == "0.106019" and printed["thinking"] == "disabled" and printed["effort"] == "low"
    owner["authorization"].write_text(json.dumps(printed), encoding="utf-8")
    with pytest.raises(lt.LiveGateRefused, match="filled in"):
        gate(owner)


# ---------------------------------------------------------------- whole request/response flow
def png(tag):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (mg.PNG_SIGNATURE + chunk(b"IHDR", struct.pack(">IIBBBBB", 1280, 720, 8, 2, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(tag.to_bytes(4, "big"))) + chunk(b"IEND", b""))


class Game:
    def __init__(self):
        self.seq = 0
        self.frame = 0

    def observation(self, frames=0):
        self.seq += 1
        self.frame += frames
        return contract.observation(seq=self.seq, episode=1, episode_frame=self.frame, episode_frame_budget=8000, max_episodes=1,
                                    frames_advanced=frames, episode_ended=False, session_over=False,
                                    image=contract.image_payload(png(self.seq), 1280, 720), version=contract.V2)


def build(owner, server, sink=None, **kwargs):
    session = gate(owner, connection=server.connection, **kwargs)
    records = [] if sink is None else sink
    gateway = mg.VisionGateway(session.config, session.adapter, session.transport, session.ledger, session_id="s",
                               sink=records.append, sleep=lambda seconds: None)
    game = Game()
    gateway.record_game(game.observation())
    return session, gateway, game, records


def play(gateway, game, reply):
    for call in reply["tool_calls"]:
        request = {"tool": call["name"], **call["arguments"]}
        tool, act = contract.parse_request(request, contract.V2)
        gateway.authorize_game(tool, act)
        gateway.record_game(game.observation(call["arguments"].get("frames", 0)))


def test_request_on_the_wire_is_exactly_the_documented_shape(owner, api, live_flag):
    server = api([(200, {}, message([{"type": "text", "text": "Trying."}, tool_use()]))])
    _, gateway, _, _ = build(owner, server)
    reply = gateway.turn()
    assert reply["tool_calls"][0]["arguments"] == {"keys": ["ArrowUp"], "frames": 30}
    (sent,) = server.requests
    assert sent["path"] == "/v1/messages"
    headers = sent["headers"]
    assert headers["authorization"] == f"Bearer {FAKE_KEY}" and headers["anthropic-version"] == "2023-06-01"
    assert headers["content-type"] == "application/json"
    assert "x-api-key" not in headers and "anthropic-beta" not in headers and "anthropic-workspace-id" not in headers
    body = sent["body"]
    assert set(body) == {"model", "max_tokens", "system", "tools", "tool_choice", "messages", "output_config", "thinking"}
    assert body["model"] == "claude-haiku-5-5" and body["max_tokens"] == 2048 and body["system"] == "Land the rocket."
    assert body["thinking"] == {"type": "disabled"} and body["output_config"] == {"effort": "low"} and body["tool_choice"] == {"type": "auto"}
    assert FAKE_KEY not in json.dumps(body)
    assert [t["name"] for t in body["tools"]] == ["observe", "act"]
    assert body["tools"][1]["input_schema"]["properties"]["keys"]["items"]["enum"] == list(contract.V2.keys)
    assert "KeyS" not in json.dumps(body["tools"])


def test_screenshot_bytes_arrive_intact_as_documented_image_blocks(owner, api, live_flag):
    import base64
    server = api([(200, {}, message([tool_use("a")])), (200, {}, message([tool_use("b")]))])
    _, gateway, game, _ = build(owner, server)
    play(gateway, game, gateway.turn())
    gateway.turn()
    opening, assistant, results = server.requests[1]["body"]["messages"]
    block = opening["content"][1]
    assert opening["content"][0] == {"type": "text", "text": "Land the rocket."}
    assert block["type"] == "image" and block["source"]["type"] == "base64" and block["source"]["media_type"] == "image/png"
    assert base64.b64decode(block["source"]["data"]) == png(1)
    assert assistant["content"] == [{"type": "tool_use", "id": "a", "name": "act", "input": {"keys": ["ArrowUp"], "frames": 30}}]
    result = results["content"][0]
    assert (result["type"], result["tool_use_id"], result["is_error"]) == ("tool_result", "a", False)
    assert base64.b64decode(result["content"][1]["source"]["data"]) == png(2)
    assert set(json.loads(result["content"][0]["text"])) == set(mg.TOOL_RESULT_COUNTERS)


def test_every_request_follows_the_documented_conversation_rules(owner, api, live_flag):
    """Starts with user, alternates, ends with user (no prefill), tool results first in their turn, every tool_use answered, at most
    4 images, no empty text. Includes the awkward replies: no tool, whitespace only, bad tool, oversized batch."""
    script = [(200, {}, message([tool_use("a")])),
              (200, {}, message([{"type": "text", "text": "  \n"}], "end_turn")),
              (200, {}, message([{"type": "tool_use", "id": "h", "name": "read file!", "input": {}}])),
              (200, {}, message([], "end_turn")),
              (200, {}, message([tool_use(f"b{i}", frames=5) for i in range(10)])),
              (200, {}, message([{"type": "text", "text": "next"}, tool_use("c")]))]
    server = api(script)
    _, gateway, game, _ = build(owner, server)
    for _ in range(6):
        play(gateway, game, gateway.turn())
    gateway.turn()
    assert len(server.requests) == 7

    def images(messages):
        count = 0
        for m in messages:
            for block in m["content"]:
                count += block["type"] == "image"
                if block["type"] == "tool_result":
                    count += sum(sub["type"] == "image" for sub in block["content"])
        return count

    for sent in server.requests:
        messages = sent["body"]["messages"]
        roles = [m["role"] for m in messages]
        assert roles[0] == "user" and roles[-1] == "user"
        assert all(a != b for a, b in zip(roles, roles[1:])), roles
        assert images(messages) <= 4
        for i, m in enumerate(messages):
            assert m["content"], "no empty turn"
            kinds = [b["type"] for b in m["content"]]
            if "tool_result" in kinds:
                assert kinds == sorted(kinds, key=lambda k: k != "tool_result"), "tool results come first"
            for block in m["content"]:
                if block["type"] == "text":
                    assert block["text"].strip()
                if block["type"] == "tool_use":
                    assert re.fullmatch(r"[A-Za-z0-9_-]{1,64}", block["name"]) and isinstance(block["input"], dict)
            if m["role"] == "assistant":
                wanted = [b["id"] for b in m["content"] if b["type"] == "tool_use"]
                if wanted:
                    answered = [b["tool_use_id"] for b in messages[i + 1]["content"] if b["type"] == "tool_result"]
                    assert answered == wanted, "every call answered, immediately, in order"


def test_usage_accounting_is_exact_and_recorded(owner, api, live_flag):
    usage = {"input_tokens": 1500, "output_tokens": 400, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0,
             "output_tokens_details": {"thinking_tokens": 0}}
    server = api([(200, {"request-id": "req_abc"}, message([tool_use()], usage=usage))])
    session, gateway, _, records = build(owner, server)
    gateway.turn()
    (call,) = [r for r in records if r["event"] == "model_call"]
    expected = Decimal("0.00015") + Decimal("0.0002")   # 1,500 x $0.10 + 400 x $0.50, per million tokens
    assert Decimal(call["outcome"]["charged_usd"]) == expected
    assert call["outcome"]["usage"]["input_tokens"] == 1500 and call["outcome"]["thinking_tokens"] == 0
    assert call["outcome"]["request_id"] == "req_abc" and call["outcome"]["provider_model"] == "claude-haiku-5-5"
    assert session.ledger.state().spent == Decimal("0.106019") + expected
    assert Decimal(call["worst_case_usd"]) >= expected


def test_real_screenshot_token_cost_is_inside_the_estimate():
    assert (1280 + 27) // 28 * ((720 + 27) // 28) == 1196   # documented: ceil(w/28) x ceil(h/28) visual tokens
    assert mg.GatewayConfig.image_tokens_upper_bound >= 1196


def test_pilot_worst_case_cannot_reach_the_session_cap_inside_the_call_limit():
    config = lt.build_config(lt.PILOT_CANDIDATE)
    one_call = config.pricing.cost(mp.Usage(config.max_context_tokens, config.max_output_tokens))
    assert one_call <= Decimal("0.0101")
    assert one_call * config.max_model_calls < Decimal("0.50") and config.max_context_tokens < 100000


def test_the_price_threshold_is_the_documented_one():
    config = lt.build_config(lt.PILOT_CANDIDATE)
    assert config.pricing.cost(mp.Usage(1_000_000, 0)) > 0 and config.pricing.threshold_input_tokens == 100000
    assert config.pricing.cost(mp.Usage(100000, 1_000_000)) == Decimal("0.51")
    assert config.pricing.cost(mp.Usage(100001, 1_000_000)) == Decimal("2.5500005")


# ---------------------------------------------------------------- thinking and output limits
def test_thinking_is_requested_off_and_a_returned_block_is_still_never_replayed(owner, api, live_flag):
    thinking = {"type": "thinking", "thinking": "SECRET-REASONING", "signature": "SIG"}
    usage = {"input_tokens": 100, "output_tokens": 900, "output_tokens_details": {"thinking_tokens": 850}}
    server = api([(200, {}, message([thinking, {"type": "redacted_thinking", "data": "X"}, tool_use("a")], usage=usage)),
                  (200, {}, message([tool_use("b")]))])
    _, gateway, game, records = build(owner, server)
    play(gateway, game, gateway.turn())
    gateway.turn()
    assert server.requests[0]["body"]["thinking"] == {"type": "disabled"}
    text = json.dumps(server.requests[1]["body"])
    assert "SECRET-REASONING" not in text and "SIG" not in text and '"redacted_thinking"' not in text
    first = [r for r in records if r["event"] == "model_call"][0]["outcome"]
    assert first["thinking_tokens"] == 850 and first["discarded_blocks"] == ["thinking", "redacted_thinking"]
    assert "SECRET-REASONING" not in json.dumps(records)


def test_reply_cut_off_at_the_output_limit_is_charged_and_not_executed(owner, api, live_flag):
    usage = {"input_tokens": 100, "output_tokens": 2048}
    server = api([(200, {}, message([tool_use("a")], "max_tokens", usage=usage))])
    session, gateway, _, records = build(owner, server)
    assert gateway.turn()["tool_calls"] == []
    assert session.ledger.state().spent == Decimal("0.106019") + Decimal("0.001034")
    assert any("cut off" in r.get("reason", "") for r in records)


def test_reply_spent_entirely_on_thinking_counts_as_no_valid_call(owner, api, live_flag):
    server = api([(200, {}, message([{"type": "thinking", "thinking": "", "signature": "s"}], "max_tokens", usage={"input_tokens": 10, "output_tokens": 2048}))])
    _, gateway, _, _ = build(owner, server)
    assert gateway.turn()["tool_calls"] == [] and gateway.counts["invalid_replies"] == 1


@pytest.mark.parametrize("stop", ["model_context_window_exceeded", "pause_turn", "something_new"])
def test_unexpected_stop_reasons_are_never_executed(owner, api, live_flag, stop):
    server = api([(200, {}, message([tool_use("a")], stop))])
    _, gateway, _, records = build(owner, server)
    assert gateway.turn()["tool_calls"] == []
    assert any("stopped early" in r.get("reason", "") for r in records)


def test_more_output_than_requested_ends_the_session(owner, api, live_flag):
    server = api([(200, {}, message([tool_use("a")], usage={"input_tokens": 1, "output_tokens": 2049}))])
    _, gateway, _, _ = build(owner, server)
    with pytest.raises(mg.GatewayStopped):
        gateway.turn()
    assert gateway.stop_reason == "output_limit_violated"


def test_refusal_is_charged_and_ends_the_session(owner, api, live_flag):
    server = api([(200, {}, message([], "refusal", stop_details={"type": "refusal", "category": "general_harms"}))])
    session, gateway, _, records = build(owner, server)
    with pytest.raises(mg.GatewayStopped):
        gateway.turn()
    assert gateway.stop_reason == "provider_refusal" and session.ledger.state().spent > Decimal("0.106019")
    assert [r for r in records if r["event"] == "model_call"][0]["outcome"]["refusal_category"] == "general_harms"


def test_a_different_model_answering_ends_the_session(owner, api, live_flag):
    server = api([(200, {}, message([tool_use()], model="claude-opus-5-5"))])
    _, gateway, _, _ = build(owner, server)
    with pytest.raises(mg.GatewayStopped):
        gateway.turn()
    assert gateway.stop_reason == "model_mismatch"


# ---------------------------------------------------------------- errors
def api_error(kind, text, **details):
    return {"type": "error", "error": {"type": kind, "message": text, **({"details": details} if details else {})}, "request_id": "req_e"}


@pytest.mark.parametrize("status,kind", [(401, "authentication_error"), (402, "billing_error"), (403, "permission_error"),
                                         (404, "not_found_error"), (413, "request_too_large"), (400, "invalid_request_error")])
def test_authentication_and_request_failures_stop_at_once_with_no_charge_or_retry(owner, api, live_flag, status, kind):
    server = api([(status, {}, api_error(kind, "refused")), (200, {}, message([tool_use()]))])
    session, gateway, _, records = build(owner, server)
    with pytest.raises(mg.GatewayStopped):
        gateway.turn()
    assert gateway.stop_reason == f"provider_rejected_{status}" and len(server.requests) == 1
    assert session.ledger.state().spent == Decimal("0.106019") and session.ledger.state().open_reservations == {}
    assert FAKE_KEY not in json.dumps(records)


def test_an_error_body_quoting_the_key_is_redacted(owner, api, live_flag):
    server = api([(401, {}, api_error("authentication_error", f"bad key {FAKE_KEY}"))])
    _, gateway, _, records = build(owner, server)
    with pytest.raises(mg.GatewayStopped):
        gateway.turn()
    assert FAKE_KEY not in json.dumps(records) and FAKE_KEY not in json.dumps(gateway.manifest())


def test_own_spend_limit_stops_the_session(owner, api, live_flag):
    server = api([(400, {}, api_error("invalid_request_error", "You have reached your specified API usage limits."))])
    _, gateway, _, _ = build(owner, server)
    with pytest.raises(mg.GatewayStopped):
        gateway.turn()
    assert gateway.stop_reason == "provider_rejected_400" and len(server.requests) == 1


def test_tier_spend_cap_is_not_retried(owner, api, live_flag):
    body = api_error("rate_limit_error", "You have reached your API usage limits", error_code="enforced_spend_limit_reached")
    server = api([(429, {}, body), (200, {}, message([tool_use()]))])
    session, gateway, _, _ = build(owner, server)
    with pytest.raises(mg.GatewayStopped):
        gateway.turn()
    assert gateway.stop_reason == "provider_spend_cap" and len(server.requests) == 1
    assert session.ledger.state().open_reservations == {}


def test_rate_limit_honours_retry_after_with_no_charge(owner, api, live_flag):
    waits = []
    server = api([(429, {"retry-after": "7"}, api_error("rate_limit_error", "slow")), (200, {}, message([tool_use()]))])
    session = gate(owner, connection=server.connection)
    gateway = mg.VisionGateway(session.config, session.adapter, session.transport, session.ledger, session_id="s", sleep=waits.append)
    gateway.record_game(Game().observation())
    assert gateway.turn()["tool_calls"]
    assert waits == [7.0] and gateway.counts["model_calls"] == 2


@pytest.mark.parametrize("status", [500, 504, 529])
def test_server_errors_stay_charged_at_worst_case(owner, api, live_flag, status):
    server = api([(status, {}, api_error("api_error", "boom")), (200, {}, message([tool_use()]))])
    session, gateway, _, records = build(owner, server)
    gateway.turn()
    first = [r for r in records if r["event"] == "model_call"][0]
    assert first["outcome"]["charged_usd"] == first["worst_case_usd"]
    assert first["outcome"]["kind"] == "server_error"


def test_a_redirect_is_never_followed(owner, api, live_flag):
    server = api([(302, {"location": "https://elsewhere.example/steal"}, b"")])
    _, gateway, _, _ = build(owner, server)
    with pytest.raises(mg.GatewayStopped):
        gateway.turn()
    assert gateway.stop_reason == "provider_rejected_302" and len(server.requests) == 1


@pytest.mark.parametrize("payload", [b"<html>bad gateway</html>", b"", b"\xff\xfe", b"[]", b'{"type":"message"}'])
def test_a_malformed_200_is_charged_and_never_interpreted(owner, api, live_flag, payload):
    server = api([(200, {}, payload), (200, {}, message([tool_use()]))])
    _, gateway, game, records = build(owner, server)
    gateway.turn()
    first = [r for r in records if r["event"] == "model_call"][0]
    assert first["outcome"]["kind"] == "malformed_reply" and first["outcome"]["charged_usd"] == first["worst_case_usd"]


def test_an_oversized_response_is_treated_as_malformed(owner, api, live_flag, monkeypatch):
    monkeypatch.setattr(lt, "MAX_RESPONSE_BYTES", 1000)
    server = api([(200, {}, json.dumps(message([{"type": "text", "text": "x" * 5000}])).encode()), (200, {}, message([tool_use()]))])
    _, gateway, _, records = build(owner, server)
    gateway.turn()
    assert [r for r in records if r["event"] == "model_call"][0]["outcome"]["kind"] == "malformed_reply"


def test_a_real_socket_timeout_is_charged_and_bounded(owner, api, live_flag, monkeypatch):
    release = threading.Event()

    def hang():
        release.wait(20)
        return 200, {}, message([tool_use()])

    server = api([hang])
    session = gate(owner, connection=lambda timeout: server.connection(0.2))
    config = session.config
    gateway = mg.VisionGateway(config, session.adapter, session.transport, session.ledger, session_id="s", sleep=lambda s: None)
    gateway.record_game(Game().observation())
    started = time.monotonic()
    server.script.extend([(200, {}, message([tool_use()]))])
    reply = gateway.turn()
    release.set()
    assert time.monotonic() - started < 15 and reply["tool_calls"]
    assert gateway.counts["provider_errors"] == 1 and session.ledger.state().open_reservations == {}


def test_connection_refused_is_retried_then_stops_with_no_secret_logged(owner, live_flag):
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    session = gate(owner, connection=lambda timeout: http.client.HTTPConnection("127.0.0.1", port, timeout=timeout))
    records = []
    gateway = mg.VisionGateway(session.config, session.adapter, session.transport, session.ledger, session_id="s",
                               sink=records.append, sleep=lambda s: None)
    gateway.record_game(Game().observation())
    with pytest.raises(mg.GatewayStopped):
        gateway.turn()
    assert gateway.stop_reason == "consecutive_provider_errors"
    assert FAKE_KEY not in json.dumps(records) and session.ledger.state().open_reservations == {}


# ---------------------------------------------------------------- budget
def test_budget_exhaustion_stops_before_any_http_request(owner, api, live_flag):
    settings = authorization(session_cap_usd="0.0001", cumulative_cap_usd="1.00")
    settings["config_sha256"] = lt.build_config({k: settings[k] for k in lt.PILOT_CANDIDATE}).sha256()
    owner["authorization"].write_text(json.dumps(settings), encoding="utf-8")
    server = api()
    session, gateway, _, records = build(owner, server)
    with pytest.raises(mg.GatewayStopped):
        gateway.turn()
    assert gateway.stop_reason == "budget_exhausted_session" and server.requests == [] and session.transport.requests_sent == 0
    assert records[-2]["outcome"]["kind"] == "refused_before_call"


def test_historical_spending_counts_toward_the_cumulative_cap(owner, api, live_flag):
    settings = authorization(session_cap_usd="0.1065", cumulative_cap_usd="0.1065")   # $0.106019 is already spent
    settings["config_sha256"] = lt.build_config({k: settings[k] for k in lt.PILOT_CANDIDATE}).sha256()
    owner["authorization"].write_text(json.dumps(settings), encoding="utf-8")
    server = api()
    _, gateway, _, _ = build(owner, server)
    with pytest.raises(mg.GatewayStopped):
        gateway.turn()
    assert gateway.stop_reason == "budget_exhausted_cumulative" and server.requests == []


def test_session_runs_until_budget_and_never_overspends(owner, api, live_flag):
    settings = authorization(session_cap_usd="0.008", cumulative_cap_usd="1.00")
    settings["config_sha256"] = lt.build_config({k: settings[k] for k in lt.PILOT_CANDIDATE}).sha256()
    owner["authorization"].write_text(json.dumps(settings), encoding="utf-8")
    counter = iter(range(1000))
    server = api([lambda: (200, {}, message([tool_use(f"c{next(counter)}")], usage={"input_tokens": 3000, "output_tokens": 500})) for _ in range(40)])
    session, gateway, game, _ = build(owner, server)
    with pytest.raises(mg.GatewayStopped):
        for _ in range(40):
            play(gateway, game, gateway.turn())
    assert gateway.stop_reason == "budget_exhausted_session"
    state = session.ledger.state()
    assert state.session_total["s"] <= Decimal("0.008") and state.open_reservations == {} and len(server.requests) > 2


def test_transport_has_its_own_call_limit_and_field_checks(owner, api, live_flag):
    server = api()
    session = gate(owner, connection=server.connection)
    base = {"model": "claude-haiku-5-5", "max_tokens": 1, "messages": []}
    for bad in ({**base, "fallbacks": "default"}, {**base, "betas": ["x"]}, {**base, "tools": [], "stream": True}, {**base, "metadata": {}}):
        with pytest.raises(mg.LiveCallsDisabled, match="unexpected"):
            session.transport.send(bad, 1.0)
    with pytest.raises(mg.LiveCallsDisabled, match="not authorized"):
        session.transport.send({**base, "model": "claude-fable-5-1"}, 1.0)
    assert server.requests == []
    session.transport.requests_sent = 30
    with pytest.raises(mg.LiveCallsDisabled, match="number of model calls"):
        session.transport.send(base, 1.0)
    assert server.requests == []


def test_the_transcript_chain_and_ledger_agree_after_a_live_shaped_session(owner, api, live_flag):
    server = api([(200, {}, message([tool_use(f"c{i}")])) for i in range(5)])
    session, gateway, game, records = build(owner, server)
    for _ in range(5):
        play(gateway, game, gateway.turn())
    check = mg.verify_transcript(records)
    assert check["valid"]
    assert session.ledger.state().spent - Decimal("0.106019") == Decimal(check["charged_usd"])
    assert hashlib.sha256(FAKE_KEY.encode()).hexdigest() not in json.dumps(records) and FAKE_KEY not in json.dumps(records)
    assert gateway.manifest()["is_model"] is True and gateway.manifest()["transport_offline"] is False


# ---------------------------------------------------------------- M1 rehearsal: the owner's own command, mock API, no sandbox
def _screen_only_host(monkeypatch, game):
    """The real host broker and the real player loop, with a fake referee and no sandbox, so this runs on every platform."""
    monkeypatch.setattr(host_mod.isolation, "supported", lambda: None)
    monkeypatch.setattr(host_mod.isolation, "exposed_user_environment_secrets", lambda: [])
    monkeypatch.setattr(live_session, "check_browser", lambda: None, raising=False)
    monkeypatch.setattr(live_session, "check_sandbox", lambda: None, raising=False)

    def run(self):
        self.started = "test"
        self._referee_call = lambda request: json.dumps(
            contract.brief(episode_frame_budget=8000, max_episodes=1, version=contract.V2) if request["tool"] == "brief"
            else game.observation(request.get("frames", 0))).encode() + b"\n"
        spec = importlib.util.spec_from_file_location("player_runtime_rehearsal", PACKAGE / "player_runtime" / "runtime.py")
        runtime = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runtime)
        runtime.report = lambda **fields: None
        pipe = runtime.Host.__new__(runtime.Host)
        pipe.raw = lambda line: json.loads(self._handle_line(line.rstrip(b"\n"), False)[0])
        runtime.run_model_session(pipe)
        self.status = "closed"
        self._write_manifest()
        for f in self._files.values():
            f.close()
        return self._manifest()

    monkeypatch.setattr(host_mod.Host, "run", run)


def _rehearse(owner, server, monkeypatch, out):
    session = gate(owner, connection=server.connection)
    _screen_only_host(monkeypatch, Game())
    return session, live_session.run_session(session, out=out, ledger_path=owner["ledger"], player_label="pytest mock API (NOT A MODEL)")


def test_the_audit_of_a_clean_live_session_agrees_with_a_ledger_that_opened_with_earlier_spending(owner, api, live_flag, monkeypatch, tmp_path):
    server = api([lambda i=i: (200, {}, message([tool_use(f"c{i}")])) for i in range(30)])
    session, report = _rehearse(owner, server, monkeypatch, tmp_path / "first")
    assert report["gateway"]["stop_reason"] == "model_call_limit" and len(server.requests) == 30
    audit = report["audit"]
    assert audit["ledger_matches_transcript"] is True
    assert Decimal(audit["session_charged_usd"]) == Decimal(report["gateway"]["charged_usd"]) == 30 * Decimal("0.000275")
    assert Decimal(audit["ledger_committed_usd"]) == Decimal("0.106019") + 30 * Decimal("0.000275")
    # a second session in the same ledger is compared with its own charges, not with everything spent so far
    _, second = _rehearse(owner, api([(200, {}, message([tool_use("d0")])), (401, {}, api_error("authentication_error", "x"))]),
                          monkeypatch, tmp_path / "second")
    assert second["gateway"]["stop_reason"] == "provider_rejected_401" and second["audit"]["ledger_matches_transcript"] is True


def test_the_audit_still_reports_a_charge_the_transcript_does_not_have(owner, api, live_flag, monkeypatch, tmp_path):
    session, _ = _rehearse(owner, api([(401, {}, api_error("authentication_error", "x"))]), monkeypatch, tmp_path / "s")
    extra = session.ledger.reserve(session="s", call=99, worst_case="0.01", session_cap="1", cumulative_cap="1")
    session.ledger.settle(extra, charged="0.01", basis="test")
    assert offline_demo.audit_session(tmp_path / "s", owner["ledger"])["ledger_matches_transcript"] is False


def test_the_audit_works_after_a_crash_cut_the_last_transcript_line(owner, api, live_flag, monkeypatch, tmp_path):
    session, _ = _rehearse(owner, api([(200, {}, message([tool_use()])), (401, {}, api_error("authentication_error", "x"))]),
                           monkeypatch, tmp_path / "s")
    session.ledger.reserve(session="s", call=3, worst_case="0.01", session_cap="1", cumulative_cap="1")   # in flight at the crash
    with open(tmp_path / "s" / "gateway_transcript.jsonl", "a", encoding="utf-8") as f:
        f.write('{"event": "model_call", "call": 3, "mess')
    audit = offline_demo.audit_session(tmp_path / "s", owner["ledger"])
    assert audit["ledger_matches_transcript"] is False, "an unsettled session is never reported as matching"
    assert audit["unreadable_transcript_lines"] == 1 and len(audit["ledger_open_reservations"]) == 1
    assert Decimal(audit["ledger_committed_usd"]) == Decimal("0.106019") + Decimal("0.000275") + Decimal("0.01")


@pytest.mark.parametrize("damage", ["open charge", "unreadable line"])
def test_the_audit_never_says_match_while_anything_is_unsettled(owner, api, live_flag, monkeypatch, tmp_path, damage):
    session, report = _rehearse(owner, api([(200, {}, message([tool_use()])), (401, {}, api_error("authentication_error", "x"))]),
                                monkeypatch, tmp_path / "s")
    assert report["audit"]["ledger_matches_transcript"] is True
    if damage == "open charge":
        session.ledger.reserve(session="s", call=3, worst_case="0.01", session_cap="1", cumulative_cap="1")
    else:
        with open(tmp_path / "s" / "gateway_transcript.jsonl", "a", encoding="utf-8") as f:
            f.write('{"event": "mo')
    assert offline_demo.audit_session(tmp_path / "s", owner["ledger"])["ledger_matches_transcript"] is False


def test_a_models_own_words_are_not_reported_as_a_leak(owner, api, live_flag, monkeypatch, tmp_path):
    server = api([(200, {}, message([{"type": "text", "text": "Fuel 950, altitude low."}, tool_use("a")])),
                  (200, {}, message([tool_use("b")])), (401, {}, api_error("authentication_error", "x"))])
    _, report = _rehearse(owner, server, monkeypatch, tmp_path / "s")
    assert report["audit"]["model_call_records"] == 3 and report["audit"]["privileged_words_sent"] == []


def test_a_second_attempt_cannot_start_a_fresh_ledger_and_forget_the_first(owner, api, live_flag, tmp_path):
    _, gateway, _, _ = build(owner, api([(500, {}, api_error("api_error", "boom")), (200, {}, message([tool_use()]))]))
    gateway.turn()
    first = sl.SpendLedger(owner["ledger"], mode=sl.MODE_LIVE).state().committed
    assert first > Decimal("0.106019")
    # a new approval, as the protocol requires for a second attempt, but the documented "new file" for the ledger
    owner["authorization"].write_text(json.dumps(authorization(approved_by="pytest, attempt 2")), encoding="utf-8")
    fresh = {**owner, "ledger": tmp_path / "ledger_2.jsonl"}
    with pytest.raises(lt.LiveGateRefused, match="live_ledger.jsonl"):
        gate(fresh)
    assert not fresh["ledger"].exists()
    assert gate(owner).ledger.state().committed == first, "the same ledger carries the first attempt's spending on"


def test_a_lost_ledger_is_refused_not_recreated(owner, live_flag):
    gate(owner)
    owner["ledger"].unlink()
    with pytest.raises(lt.LiveGateRefused, match="missing"):
        gate(owner)
    assert not owner["ledger"].exists()


@pytest.mark.parametrize("damage", ["", "not json", "[]", '{"ledger": 7}'])
def test_an_unreadable_ledger_note_is_refused(owner, live_flag, damage):
    gate(owner)
    (owner["credential"].parent / lt.LEDGER_NOTE).write_text(damage, encoding="utf-8")
    with pytest.raises(lt.LiveGateRefused, match=lt.LEDGER_NOTE):
        gate(owner)


def _spend(ledger, amount="0.40"):
    reservation = ledger.reserve(session="earlier", call=1, worst_case=amount, session_cap="0.50", cumulative_cap="1.00")
    ledger.settle(reservation, charged=amount, basis="test")


def test_a_new_key_folder_with_a_new_ledger_does_not_forget_earlier_spending(owner, live_flag, tmp_path):
    _spend(gate(owner).ledger)
    folder = tmp_path / "new-secrets"
    folder.mkdir()
    credential = folder / "anthropic.key"
    credential.write_text(FAKE_KEY, encoding="utf-8")
    credential.chmod(0o600)
    with pytest.raises(lt.LiveGateRefused, match="live_ledger.jsonl"):
        gate({**owner, "credential": credential, "ledger": folder / "ledger.jsonl"})
    assert not (folder / "ledger.jsonl").exists()


def test_a_ledger_deleted_with_its_note_is_refused_and_the_known_spending_is_named(owner, live_flag):
    _spend(gate(owner).ledger)
    owner["ledger"].unlink()
    (owner["credential"].parent / lt.LEDGER_NOTE).unlink()
    with pytest.raises(lt.LiveGateRefused, match="missing.*0.506019"):
        gate(owner)
    assert not owner["ledger"].exists()


def test_an_older_copy_of_the_ledger_is_refused(owner, live_flag):
    gate(owner)
    old = owner["ledger"].read_bytes()
    _spend(gate(owner).ledger)
    newest = owner["ledger"].read_bytes()
    owner["ledger"].write_bytes(old)
    with pytest.raises(lt.LiveGateRefused, match="older"):
        gate(owner)
    assert owner["ledger"].read_bytes() == old, "a refused ledger is not written to"
    owner["ledger"].write_bytes(newest)
    assert gate(owner).ledger.state().spent == Decimal("0.506019")


def test_a_ledger_that_ran_ahead_of_its_notes_in_a_crash_is_accepted(owner, live_flag, private_home_note):
    session = gate(owner)
    notes = {p: p.read_bytes() for p in (private_home_note, owner["credential"].parent / lt.LEDGER_NOTE)}
    _spend(session.ledger)
    for path, data in notes.items():
        path.write_bytes(data)
    assert gate(owner).ledger.state().spent == Decimal("0.506019")


def test_no_call_is_made_when_the_note_cannot_be_updated(owner, api, live_flag, monkeypatch):
    server = api([(200, {}, message([tool_use()]))])
    session, gateway, _, _ = build(owner, server)
    monkeypatch.setattr(lt.os, "replace", lambda *a: (_ for _ in ()).throw(PermissionError("locked")))
    with pytest.raises(sl.LedgerCorrupt):
        gateway.turn()
    assert server.requests == [] and len(session.ledger.state().open_reservations) == 1


@pytest.mark.parametrize("change,why", [
    ({"opening_balance_usd": "0"}, "opening balance"), ({"opening_balance_usd": "0.106018"}, "opening balance"),
    ({"session_cap_usd": "0.51"}, "session cap"), ({"cumulative_cap_usd": "1.01"}, "cumulative cap"),
    ({"session_cap_usd": "50", "cumulative_cap_usd": "90"}, "cap"),
])
def test_limits_beyond_what_the_owner_approved_are_refused(owner, live_flag, change, why):
    owner["authorization"].write_text(json.dumps(authorization(**change)), encoding="utf-8")
    with pytest.raises(lt.LiveGateRefused, match=why):
        gate(owner)
    assert not owner["ledger"].exists()


def _state_total(session, typed):
    out = io.StringIO()
    live_session.confirm_console_total(session, stdin=Terminal(typed), stdout=out)
    return out.getvalue()


def test_the_first_session_starts_with_the_recorded_spending_and_the_agreed_remainder(owner, live_flag):
    """Issue #42: $0.893981 of the $1.00 remains, because $0.106019 is already recorded as spent."""
    session = gate(owner)
    shown = _state_total(session, "0\n")
    assert "$0.106019" in shown and "$0.893981" in shown and "$1.00" in shown and "$0.00" in shown and "E-" not in shown
    state = session.ledger.state()
    assert state.committed == Decimal("0.106019") and Decimal("1.00") - state.committed == Decimal("0.893981")


def test_the_owner_states_the_console_total_before_a_session(owner, live_flag):
    session = gate(owner)
    _spend(session.ledger, "0.0294")
    for typed in ("0.0294\n", "0.03\n", "$0.02\n"):     # the Console shows rounded cents, and may lag behind
        _state_total(session, typed)
    for typed, why in (("0.43\n", "not counted"), ("0.43\nCOUNT $0.43\n", "not counted"), ("0.43\nyes\n", "not counted"),
                       ("\n", "not a USD amount"), ("yes\n", "not a USD amount"), ("-1\n", "not a USD amount"), ("nan\n", "not a USD amount")):
        with pytest.raises(lt.LiveGateRefused, match=why):
            _state_total(session, typed)
    with pytest.raises(lt.LiveGateRefused, match="real terminal"):
        live_session.confirm_console_total(session, stdin=Terminal("0.03\n", tty=False), stdout=io.StringIO())
    assert '"console_total_confirmed"' in owner["ledger"].read_text(encoding="utf-8")
    assert session.ledger.state().spent == Decimal("0.135419"), "stating a total charges nothing"


def test_money_already_spent_at_the_provider_is_counted_once_and_the_session_can_start(owner, live_flag):
    session = gate(owner)
    shown = _state_total(session, "0.02\nCOUNT $0.02\n")
    assert "react-smoke" in shown and "$0.873981" in shown
    assert session.ledger.state().spent == Decimal("0.126019") and not session.ledger.state().open_reservations
    again = gate(owner)   # the next start knows it: nothing more to count
    _state_total(again, "0.02\n")
    assert again.ledger.state().spent == Decimal("0.126019")


def test_a_higher_opening_balance_is_not_counted_a_second_time(owner, live_flag):
    owner["authorization"].write_text(json.dumps(authorization(opening_balance_usd="0.126019")), encoding="utf-8")
    session = gate(owner)
    _state_total(session, "0.02\n")
    assert session.ledger.state().spent == Decimal("0.126019")


def test_a_total_that_does_not_fit_under_the_cap_is_refused_and_not_recorded(owner, live_flag):
    session = gate(owner)
    before = owner["ledger"].read_bytes()
    with pytest.raises(lt.LiveGateRefused, match=r"\$1\.00"):
        _state_total(session, "0.90\nCOUNT $0.90\n")
    assert owner["ledger"].read_bytes() == before


def _reconcile(monkeypatch, owner, *more, typed=""):
    monkeypatch.setattr(live_session.sys, "stdin", Terminal(typed))
    return live_session.main(["reconcile", "--ledger", str(owner["ledger"]), *more])


def test_reconcile_lists_and_corrects_a_charge(owner, live_flag, monkeypatch, capsys):
    session = gate(owner)
    charge = session.ledger.reserve(session="smoke-1", call=7, worst_case="0.0105", session_cap="0.50", cumulative_cap="1.00")
    monkeypatch.setattr(mg, "LIVE_CALLS_PERMITTED", False)   # correcting the books sends nothing, so it needs no open gate
    assert _reconcile(monkeypatch, owner) == 0
    shown = capsys.readouterr().out
    assert charge in shown and "OPEN" in shown and "$0.0105" in shown and "smoke-1" in shown
    fix = ("--charge", charge, "--amount", "0.0012", "--note", "Console, Cost page")
    assert _reconcile(monkeypatch, owner, *fix, typed="no\n") == 3 and session.ledger.state().open_reservations
    assert _reconcile(monkeypatch, owner, *fix, typed=f"SET {charge} TO $0.0012\n") == 0
    assert "$0.0012" in capsys.readouterr().out
    state = session.ledger.state()
    assert not state.open_reservations and state.spent == Decimal("0.107219")
    monkeypatch.setattr(mg, "LIVE_CALLS_PERMITTED", True)
    assert gate(owner).ledger.state().spent == Decimal("0.107219")


def test_an_unrelated_amount_counted_by_mistake_can_be_taken_back(owner, live_flag, monkeypatch, capsys):
    shown = _state_total(gate(owner), "0.40\nCOUNT $0.40\n")
    (charge,) = gate(owner).ledger.state().settled_reservations
    assert charge in shown
    assert _reconcile(monkeypatch, owner, "--charge", charge, "--amount", "0", "--note", "other project", typed=f"SET {charge} TO $0.00\n") == 0
    assert gate(owner).ledger.state().spent == Decimal("0.106019")


@pytest.mark.parametrize("change", ["unknown charge", "bad amount", "no note", "no amount", "missing ledger", "older ledger", "no home note"])
def test_reconcile_refuses_what_it_cannot_trust(owner, live_flag, monkeypatch, capsys, change, private_home_note):
    session = gate(owner)
    old = owner["ledger"].read_bytes()
    charge = session.ledger.reserve(session="s", call=1, worst_case="0.01", session_cap="0.50", cumulative_cap="1.00")
    args = {"--charge": charge, "--amount": "0.001", "--note": "x"}
    if change == "unknown charge":
        args["--charge"] = charge = "0" * 24
    elif change == "bad amount":
        args["--amount"] = "lots"
    elif change in ("no note", "no amount"):
        del args["--" + change[3:]]
    elif change == "missing ledger":
        owner["ledger"].unlink()
    elif change == "older ledger":
        owner["ledger"].write_bytes(old)
    else:
        private_home_note.unlink()
    before = owner["ledger"].read_bytes() if owner["ledger"].exists() else None
    assert _reconcile(monkeypatch, owner, *(x for pair in args.items() for x in pair), typed=f"SET {charge} TO $0.001\n") == 3
    assert "REFUSED" in capsys.readouterr().err
    assert (owner["ledger"].read_bytes() if owner["ledger"].exists() else None) == before


def test_the_command_asks_for_the_console_total_and_then_the_sentence(owner, api, live_flag, monkeypatch, tmp_path, capsys):
    session = gate(owner, connection=api([(401, {}, api_error("authentication_error", "x"))]).connection)
    _screen_only_host(monkeypatch, Game())
    monkeypatch.setattr(lt, "open_gate", lambda **kwargs: session)
    command = ["run", "--authorization", "a", "--credential", "c", "--ledger", str(owner["ledger"]), "--out"]
    monkeypatch.setattr(live_session.sys, "stdin", Terminal("0.40\nSPEND UP TO 0.50 USD ON claude-haiku-5-5\n"))
    assert live_session.main([*command, str(tmp_path / "no")]) == 3 and not (tmp_path / "no").exists()
    monkeypatch.setattr(live_session.sys, "stdin", Terminal("0\nSPEND UP TO 0.50 USD ON claude-haiku-5-5\n"))
    assert live_session.main([*command, str(tmp_path / "yes")]) == 0 and session.transport.requests_sent == 1
    capsys.readouterr()


def test_a_damaged_ledger_is_refused_by_the_command_without_a_traceback(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(lt, "open_gate", lambda **kwargs: (_ for _ in ()).throw(sl.LedgerCorrupt("line 2 is damaged")))
    assert live_session.main(["run", "--authorization", "a", "--credential", "c", "--ledger", "l", "--out", str(tmp_path / "o")]) == 3
    assert "line 2 is damaged" in capsys.readouterr().err


# ---------------------------------------------------------------- M1 rehearsal: every way the owner's command can end early
SENTENCE = "SPEND UP TO 0.50 USD ON claude-haiku-5-5\n"


def _command(owner, monkeypatch, out, *, script=(), api=None, typed="0\n" + SENTENCE, approved=None):
    """The owner's ``run`` command with their own files, a mock API and no sandbox. Returns the exit code and the API."""
    server = api(script)
    if approved is not None:
        owner["authorization"].write_text(json.dumps(authorization(approved_utc=approved)), encoding="utf-8")
    real = lt.open_gate
    monkeypatch.setattr(lt, "open_gate", lambda **paths: real(**paths, connection_factory=server.connection, state=CLEAN, now=lambda: NOW))
    monkeypatch.setattr(live_session.sys, "stdin", Terminal(typed))
    try:
        code = live_session.main(["run", "--authorization", str(owner["authorization"]), "--credential", str(owner["credential"]),
                                  "--ledger", str(owner["ledger"]), "--out", str(out)])
    finally:
        monkeypatch.setattr(lt, "open_gate", real)
    return code, server


def _refused_before_the_questions(capsys, code, server, why):
    shown = capsys.readouterr()
    assert code == 3 and server.requests == [] and why in shown.err and "Console" not in shown.out, shown


def test_a_used_output_folder_is_refused_before_the_questions(owner, api, live_flag, monkeypatch, tmp_path, capsys):
    _screen_only_host(monkeypatch, Game())
    (tmp_path / "smoke-1").mkdir()
    (tmp_path / "smoke-1" / "host_session.json").write_text("{}", encoding="utf-8")
    code, server = _command(owner, monkeypatch, tmp_path / "smoke-1", api=api)
    _refused_before_the_questions(capsys, code, server, "already holds records")


def test_a_credential_the_sandbox_could_read_is_refused_before_the_questions(owner, api, live_flag, monkeypatch, tmp_path, capsys):
    _screen_only_host(monkeypatch, Game())
    monkeypatch.setattr(host_mod.isolation, "exposed_user_environment_secrets", lambda: ["OPENAI_API_KEY"])
    code, server = _command(owner, monkeypatch, tmp_path / "o", api=api)
    _refused_before_the_questions(capsys, code, server, "OPENAI_API_KEY")


def test_a_missing_browser_is_refused_before_the_questions(owner, api, live_flag, monkeypatch, tmp_path, capsys):
    from rewardbench.blindplay import referee

    _screen_only_host(monkeypatch, Game())
    monkeypatch.setattr(live_session, "check_browser", CHECK_BROWSER)
    monkeypatch.setattr(referee.Referee, "start", lambda self: (_ for _ in ()).throw(RuntimeError("Executable doesn't exist")))
    code, server = _command(owner, monkeypatch, tmp_path / "o", api=api)
    _refused_before_the_questions(capsys, code, server, "playwright install chromium")


def test_one_authorization_allows_one_attempt(owner, api, live_flag, monkeypatch, tmp_path, capsys):
    """Protocol: a separate approval for every attempt."""
    _screen_only_host(monkeypatch, Game())
    rejected = [(401, {}, api_error("authentication_error", "x"))]
    before = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    monkeypatch.setitem(globals(), "NOW", datetime.now(timezone.utc))
    assert _command(owner, monkeypatch, tmp_path / "smoke-1", api=api, script=rejected, approved=before)[0] == 0
    capsys.readouterr()
    code, server = _command(owner, monkeypatch, tmp_path / "smoke-2", api=api)
    _refused_before_the_questions(capsys, code, server, "already been used")
    after = datetime.now(timezone.utc)
    monkeypatch.setitem(globals(), "NOW", after + timedelta(seconds=1))
    code, server = _command(owner, monkeypatch, tmp_path / "smoke-2", api=api, script=rejected, approved=after.isoformat())
    assert code == 0 and len(server.requests) == 1, "a fresh approval starts again with the same ledger"


@pytest.mark.parametrize("broken", [KeyboardInterrupt(), RuntimeError(f"referee closed its output {FAKE_KEY}")])
def test_a_session_that_breaks_off_says_what_counts_and_what_to_do(owner, api, live_flag, monkeypatch, tmp_path, capsys, broken):
    _screen_only_host(monkeypatch, Game())

    def send(self, wire):
        raise broken

    if isinstance(broken, KeyboardInterrupt):
        monkeypatch.setattr(mg.VisionGateway, "_send", send)      # Ctrl+C while waiting for an answer
    else:
        monkeypatch.setattr(host_mod.Host, "run", lambda self: (_ for _ in ()).throw(broken))
    code, _ = _command(owner, monkeypatch, tmp_path / "smoke-1", api=api)
    shown = capsys.readouterr().err
    assert code == 4 and "STOPPED" in shown and type(broken).__name__ in shown and str(tmp_path / "smoke-1") in shown
    assert "Counted in total" in shown and "new approval" in shown and FAKE_KEY not in shown
    during_a_call = isinstance(broken, KeyboardInterrupt)
    assert ("1 charge is still open" in shown) is ("reconcile" in shown) is during_a_call
    assert ("nothing was spent" in shown) is not during_a_call


# ---------------------------------------------------------------- one approval pays for one attempt, whatever happens
_ONE_START = """
import io, sys, time
from pathlib import Path
sys.path[:0] = [{tests!r}, {src!r}]
import pytest
import test_live_transport as t
base, name, other = Path({base!r}), sys.argv[1], sys.argv[2]
patch = pytest.MonkeyPatch()
patch.setattr(t.mg, "LIVE_CALLS_PERMITTED", True)
patch.setattr(t.lt, "_home_note", lambda: base / "home-note.json")
patch.setattr(t.lt, "_platform", lambda: "win32")
t._screen_only_host(patch, t.Game())
servers = []

class BothAtTheLastQuestion(t.Terminal):
    def readline(self, *args):
        line = super().readline(*args)
        if line == t.SENTENCE:      # both starts have passed every earlier check before either goes on
            (base / (name + ".ready")).touch()
            deadline = time.monotonic() + 60
            while not (base / (other + ".ready")).exists():
                assert time.monotonic() < deadline, "the other start never got here"
                time.sleep(0.005)
        return line

def api(script):
    servers.append(t.MockApi(script))
    return servers[0]

t.Terminal = BothAtTheLastQuestion
owner = {{"credential": base / "anthropic.key", "authorization": base / "authorization.json", "ledger": base / "live_ledger.jsonl"}}
code, server = t._command(owner, patch, base / name, api=api, script=[(401, {{}}, t.api_error("authentication_error", "x"))])
print("CALLS", len(server.requests))
sys.exit(code)
"""


def test_two_starts_at_once_with_one_approval_make_one_attempt(owner, live_flag, tmp_path, private_home_note):
    """Two real processes: both pass every check and both get the typed sentence at the same moment."""
    gate(owner)     # the ledger exists already, as it does for a second attempt
    (tmp_path / "home-note.json").write_bytes(private_home_note.read_bytes())
    script = _ONE_START.format(tests=str(Path(__file__).parent), src=str(PACKAGE.parents[1]), base=str(tmp_path))
    starts = [subprocess.Popen([sys.executable, "-c", script, *names], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
              for names in (("first", "second"), ("second", "first"))]
    ended = [(p.communicate(timeout=120), p.returncode) for p in starts]
    assert sorted(code for _, code in ended) == [0, 3], ended
    assert sum(int(re.search(r"CALLS (\d+)", out)[1]) for (out, _), _ in ended) == 1
    assert "already been used" in next(err for (_, err), code in ended if code == 3)


SPELLINGS = ["console-total", "Console-Total", "console-total/", "x/../console-total", "console/total", "console-total/new/.."]


@pytest.mark.parametrize("spelled", SPELLINGS)
def test_no_output_path_hides_a_used_approval(owner, api, live_flag, monkeypatch, tmp_path, capsys, spelled):
    _screen_only_host(monkeypatch, Game())
    rejected = [(401, {}, api_error("authentication_error", "x"))]
    (tmp_path / "x").mkdir()
    out = f"{tmp_path}/{spelled}"
    code, server = _command(owner, monkeypatch, out, api=api, script=rejected)
    assert code == 0 and len(server.requests) == 1, capsys.readouterr()
    capsys.readouterr()
    code, server = _command(owner, monkeypatch, tmp_path / "smoke-2", api=api, script=rejected)
    _refused_before_the_questions(capsys, code, server, "already been used")


def test_a_link_as_output_path_hides_no_charge(owner, api, live_flag, monkeypatch, tmp_path, capsys):
    _screen_only_host(monkeypatch, Game())
    (tmp_path / "console-total").mkdir()
    try:
        (tmp_path / "link").symlink_to(tmp_path / "console-total", target_is_directory=True)
    except OSError:
        pytest.skip("this account may not make links")
    assert _command(owner, monkeypatch, tmp_path / "link", api=api, script=[(401, {}, api_error("authentication_error", "x"))])[0] == 0
    capsys.readouterr()
    code, server = _command(owner, monkeypatch, tmp_path / "smoke-2", api=api)
    _refused_before_the_questions(capsys, code, server, "already been used")


def test_a_charge_is_found_even_without_a_claim_and_under_any_session_name(owner, api, live_flag, monkeypatch, tmp_path, capsys):
    _screen_only_host(monkeypatch, Game())
    gate(owner).ledger.reserve(session="console-total", call=1, worst_case="0.01", session_cap="0.50", cumulative_cap="1.00")
    code, server = _command(owner, monkeypatch, tmp_path / "smoke-2", api=api)
    _refused_before_the_questions(capsys, code, server, "already been used")


def test_money_counted_from_the_console_is_not_an_attempt(owner, api, live_flag, monkeypatch, tmp_path, capsys):
    _screen_only_host(monkeypatch, Game())
    assert _command(owner, monkeypatch, tmp_path / "o", api=api, typed="0.05\nCOUNT $0.05\nno\n")[0] == 3
    code, server = _command(owner, monkeypatch, tmp_path / "o", api=api, typed="0.05\n" + SENTENCE)
    assert code == 0 and server.requests, capsys.readouterr()


def test_ctrl_c_before_the_first_charge_uses_up_the_approval(owner, api, live_flag, monkeypatch, tmp_path, capsys):
    _screen_only_host(monkeypatch, Game())
    run = host_mod.Host.run
    monkeypatch.setattr(host_mod.Host, "run", lambda self: (_ for _ in ()).throw(KeyboardInterrupt()))
    code, server = _command(owner, monkeypatch, tmp_path / "smoke-1", api=api)
    shown = capsys.readouterr().err
    assert code == 4 and server.requests == [] and "nothing was spent" in shown and "new approval" in shown
    monkeypatch.setattr(host_mod.Host, "run", run)
    code, server = _command(owner, monkeypatch, tmp_path / "smoke-2", api=api)
    _refused_before_the_questions(capsys, code, server, "already been used")


def test_ctrl_c_at_the_questions_leaves_the_approval_unused(owner, api, live_flag, monkeypatch, tmp_path, capsys):
    _screen_only_host(monkeypatch, Game())
    human = live_session.require_human
    monkeypatch.setattr(live_session, "require_human", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()))
    code, server = _command(owner, monkeypatch, tmp_path / "smoke-1", api=api)
    assert code == 3 and server.requests == [] and "can still be used" in capsys.readouterr().err
    monkeypatch.setattr(live_session, "require_human", human)
    assert _command(owner, monkeypatch, tmp_path / "smoke-1", api=api)[0] == 0


@pytest.mark.parametrize("broken", ["ledger", "claim", "marker", "note"])
def test_an_approval_that_cannot_be_claimed_starts_nothing(owner, api, live_flag, monkeypatch, tmp_path, capsys, broken):
    _screen_only_host(monkeypatch, Game())
    human, append, note = live_session.require_human, sl.SpendLedger._write_line, lt._write_ledger_note

    def confirmed(*args, **kwargs):
        human(*args, **kwargs)
        if broken == "ledger":
            monkeypatch.setattr(sl.SpendLedger, "_write_line", lambda *a, **k: (_ for _ in ()).throw(PermissionError("read-only")))
        elif broken == "claim":
            monkeypatch.setattr(sl.SpendLedger, "claim", lambda *a, **k: (_ for _ in ()).throw(PermissionError("read-only")))
        elif broken == "marker":
            marker = lt._home_note().parent
            monkeypatch.setattr(lt, "_home_note", lambda: marker / "missing" / "note.json")
        else:
            monkeypatch.setattr(lt, "_write_ledger_note", lambda *a: (_ for _ in ()).throw(lt.LiveGateRefused("cannot write the note")))

    monkeypatch.setattr(live_session, "require_human", confirmed)
    code, server = _command(owner, monkeypatch, tmp_path / "smoke-1", api=api)
    shown = capsys.readouterr().err
    assert code == 3 and server.requests == [] and "REFUSED" in shown and not (tmp_path / "smoke-1").exists()
    assert "could not be read or written" in shown if broken == "ledger" else "cannot" in shown
    assert len(server.checks) == (0 if broken in ("ledger", "note") else 1), "a check that cannot be logged is not sent"


def test_a_copy_of_the_ledger_does_not_renew_an_approval(owner, live_flag):
    first = gate(owner)
    lt.claim_approval(first, "smoke-1")
    records = [json.loads(x) for x in owner["ledger"].read_text(encoding="utf-8").splitlines()]
    assert [r["session"] for r in records if r["event"] == "approval_used"] == ["smoke-1"]
    fresh = sl.SpendLedger(owner["ledger"].with_name("copy.jsonl"), mode=sl.MODE_LIVE)
    other = lt.LiveSession(first.authorization, first.config, first.adapter, first.transport, fresh)
    with pytest.raises(lt.LiveGateRefused, match="already been used"):
        lt.claim_approval(other, "smoke-2")


# ---------------------------------------------------------------- Mac rehearsal: what would only have failed after the approval was used
def test_a_sandbox_that_cannot_be_built_is_refused_before_the_questions(owner, api, live_flag, monkeypatch, tmp_path, capsys):
    """For example a Python from uv or pyenv on a Mac, whose interpreter links a relative library."""
    from rewardbench.blindplay import runtime_image

    _screen_only_host(monkeypatch, Game())
    monkeypatch.setattr(live_session, "check_sandbox", CHECK_SANDBOX)
    monkeypatch.setattr(runtime_image, "build", lambda root=None: (_ for _ in ()).throw(
        host_mod.isolation.IsolationUnavailable("interpreter links a relative library (@executable_path/x); use another Python build")))
    code, server = _command(owner, monkeypatch, tmp_path / "o", api=api)
    _refused_before_the_questions(capsys, code, server, "use another Python build")


def test_a_player_that_does_not_run_in_the_sandbox_is_refused_before_the_questions(owner, api, live_flag, monkeypatch, tmp_path, capsys):
    from rewardbench.blindplay import runtime_image

    class Dead:
        stdin, stdout, stderr = io.BytesIO(), io.BytesIO(), io.BytesIO(b"sandbox-exec: refused\n")
        wait = lambda self, timeout=None: 71  # noqa: E731
        close = lambda self: None  # noqa: E731

    _screen_only_host(monkeypatch, Game())
    monkeypatch.setattr(live_session, "check_sandbox", CHECK_SANDBOX)
    monkeypatch.setattr(runtime_image, "build", lambda root=None: tmp_path)
    monkeypatch.setattr(runtime_image, "python_executable", lambda image: tmp_path / "python")
    monkeypatch.setattr(runtime_image, "external_libraries", lambda image: ())
    monkeypatch.setattr(host_mod.isolation, "reset_profile", lambda *a: None)
    monkeypatch.setattr(host_mod.isolation, "launch", lambda *a, **k: Dead())
    code, server = _command(owner, monkeypatch, tmp_path / "o", api=api)
    _refused_before_the_questions(capsys, code, server, "sandbox-exec: refused")


def test_a_python_without_certificates_is_refused_before_the_questions(owner, api, live_flag, monkeypatch, tmp_path, capsys):
    """Python from python.org on a Mac trusts nobody until "Install Certificates.command" was run once: every call would fail,
    be counted at its worst case, and use up the attempt."""
    _screen_only_host(monkeypatch, Game())
    empty = lt.ssl.SSLContext(lt.ssl.PROTOCOL_TLS_CLIENT)
    monkeypatch.setattr(lt.ssl, "create_default_context", lambda *a, **k: empty)
    monkeypatch.setattr(lt.ssl, "get_default_verify_paths", lambda: lt.ssl.DefaultVerifyPaths(None, None, "", "", "", ""))
    code, server = _command(owner, monkeypatch, tmp_path / "o", api=api)
    _refused_before_the_questions(capsys, code, server, "Install Certificates.command")


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file permissions")
def test_the_mac_key_steps_make_a_file_the_gate_accepts(tmp_path):
    """The commands of the Mac steps, with a fake key on standard input."""
    guide = (PACKAGE.parents[2] / "docs" / "LIVE_TRANSPORT_PREPARATION.md").read_text(encoding="utf-8")
    steps = guide.split("<!-- mac-key-steps -->")[1].split("```")[1].removeprefix("bash\n")
    assert FAKE_KEY not in steps and "echo" not in steps
    shell = subprocess.run(["bash", "-c", "umask 022\n" + steps], input=FAKE_KEY + "\n", text=True, capture_output=True,
                           env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"})
    key = tmp_path / ".react-secrets" / "anthropic-smoke.key"
    assert key.stat().st_mode & 0o777 == 0o600 and key.parent.stat().st_mode & 0o777 == 0o700, shell.stderr
    assert lt.read_credential(key).header() == f"Bearer {FAKE_KEY}" and FAKE_KEY not in shell.stdout + shell.stderr


# ---------------------------------------------------------------- only Windows, until the owner decides otherwise in PROJECT.md
def _mac_wording() -> str:
    """The proposed decision, as a reader of the document would copy it."""
    guide = (PACKAGE.parents[2] / "docs" / "LIVE_TRANSPORT_PREPARATION.md").read_text(encoding="utf-8")
    quote = guide.split("### The same steps on a Mac")[1].split("Proposed wording:")[1].split("**What a Mac run shows")[0]
    return quote.strip() + "\n"


def _refused_untouched(owner, monkeypatch, tmp_path, api, capsys, why):
    """``run`` stops with nothing asked, read, claimed or written."""
    monkeypatch.setattr(lt, "read_credential", lambda path: pytest.fail("the key was read"))
    monkeypatch.setattr(lt, "claim_approval", lambda *a, **k: pytest.fail("the approval was used"))
    before = sorted(tmp_path.rglob("*"))
    code, server = _command(owner, monkeypatch, tmp_path / "o", api=api)
    _refused_before_the_questions(capsys, code, server, why)
    assert sorted(tmp_path.rglob("*")) == before


def test_run_on_this_very_system_is_refused_unless_it_is_windows(owner, api, live_flag, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(lt, "_platform", REAL_PLATFORM, raising=False)
    if sys.platform == "win32":
        assert gate(owner).authorization.git_commit == COMMIT
    else:
        _refused_untouched(owner, monkeypatch, tmp_path, api, capsys, "only on Windows")


@pytest.mark.parametrize("system", ["linux", "darwin", "cygwin", "freebsd14", "", "Windows"])
def test_run_is_refused_on_anything_but_windows(owner, api, live_flag, monkeypatch, tmp_path, capsys, system):
    monkeypatch.setattr(lt, "_platform", lambda: system, raising=False)
    monkeypatch.setattr(lt, "_committed_project_file", lambda commit: "# R.E.A.C.T.\n", raising=False)
    _refused_untouched(owner, monkeypatch, tmp_path, api, capsys, "only on Windows")


@pytest.mark.parametrize("system", ["linux", "cygwin"])
def test_the_mac_decision_opens_no_other_system(owner, api, live_flag, monkeypatch, tmp_path, capsys, system):
    monkeypatch.setattr(lt, "_platform", lambda: system, raising=False)
    monkeypatch.setattr(lt, "_committed_project_file", lambda commit: _mac_wording().replace("YYYY-MM-DD", "2026-10-30"), raising=False)
    _refused_untouched(owner, monkeypatch, tmp_path, api, capsys, "only on Windows")


@pytest.mark.parametrize("change", [
    lambda text: text,                                                              # the undated proposal
    lambda text: text.replace("YYYY-MM-DD", "2026-13-40"),
    lambda text: text.replace("YYYY-MM-DD", "2027-10-30"),                          # not made yet
    lambda text: text.replace("YYYY-MM-DD", "2026-10-30").replace("$1.00", "$5.00"),
    lambda text: text.replace("YYYY-MM-DD", "2026-10-30").replace("> On ", "> Rejected: On "),
    lambda text: text.replace("YYYY-MM-DD", "2026-10-30").split("It stays excluded")[0],
    lambda text: None,                                                              # PROJECT.md cannot be read
])
def test_a_mac_needs_the_exact_dated_decision(owner, api, live_flag, monkeypatch, tmp_path, capsys, change):
    monkeypatch.setattr(lt, "_platform", lambda: "darwin", raising=False)
    monkeypatch.setattr(lt, "_committed_project_file", lambda commit: change(_mac_wording()), raising=False)
    _refused_untouched(owner, monkeypatch, tmp_path, api, capsys, "only on Windows")


def test_the_dated_decision_opens_the_mac_for_the_smoke_test_only(owner, live_flag, monkeypatch):
    asked = []
    text = "# R.E.A.C.T.\n\nOwner:\n\n" + _mac_wording().replace("YYYY-MM-DD", "2026-10-29") + "\n## Next\n"
    monkeypatch.setattr(lt, "_platform", lambda: "darwin")
    monkeypatch.setattr(lt, "_committed_project_file", lambda commit: asked.append(commit) or text)
    assert gate(owner).authorization.git_commit == COMMIT and asked == [COMMIT]
    larger = authorization(max_episodes=10, max_model_calls=150)
    owner["authorization"].write_text(json.dumps(larger), encoding="utf-8")
    with pytest.raises(lt.LiveGateRefused, match="smoke test"):
        gate(owner)


def test_the_decision_counts_only_once_it_is_in_the_authorized_commit(monkeypatch, tmp_path):
    def git(*args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", *args],
                              cwd=tmp_path, check=True, capture_output=True, text=True).stdout.strip()

    monkeypatch.setattr(lt, "REPOSITORY", tmp_path)
    decided = _mac_wording().replace("YYYY-MM-DD", "2026-10-29")
    git("init", "-q")
    (tmp_path / "PROJECT.md").write_text("# Project\n", encoding="utf-8")
    git("add", "PROJECT.md")
    git("commit", "-qm", "one")
    first = git("rev-parse", "HEAD")
    (tmp_path / "PROJECT.md").write_text("# Project\n\n" + decided, encoding="utf-8")
    assert not lt._mac_decided(lt._committed_project_file(first), NOW)
    git("commit", "-qam", "two")
    assert not lt._mac_decided(lt._committed_project_file(first), NOW)
    assert lt._mac_decided(lt._committed_project_file(git("rev-parse", "HEAD")), NOW)
    assert lt._committed_project_file("b" * 40) is None


def test_the_undated_proposal_is_not_a_decision():
    assert not lt._mac_decided(_mac_wording(), NOW)


# ---------------------------------------------------------------- the key is checked for free before the approval is used
def _checked(owner, monkeypatch, tmp_path, answer, *, typed="0\n" + SENTENCE, script=()):
    _screen_only_host(monkeypatch, Game())
    server = MockApi(script, answer)
    try:
        code, _ = _command(owner, monkeypatch, tmp_path / "o", api=lambda _script: server, typed=typed)
    finally:
        server.close()
    return code, server


def _approval_unused(owner, private_home_note):
    return '"approval_used"' not in owner["ledger"].read_text(encoding="utf-8") and not list(private_home_note.parent.glob("*.used"))


@pytest.mark.parametrize("status", [400, 401, 402, 403, 404])
def test_a_rejected_key_is_noticed_for_free_and_uses_nothing_up(owner, live_flag, monkeypatch, tmp_path, capsys, private_home_note, status):
    before = Decimal("0.106019")
    code, server = _checked(owner, monkeypatch, tmp_path, (status, api_error("authentication_error", f"bad key {FAKE_KEY}")))
    shown = capsys.readouterr()
    assert code == 3 and "REFUSED" in shown.err and "approval can still be used" in shown.err and str(status) in shown.err
    assert len(server.checks) == 1 and server.requests == [] and not (tmp_path / "o").exists()
    assert _approval_unused(owner, private_home_note)
    log = owner["ledger"].read_text(encoding="utf-8")
    assert '"key_check"' in log and FAKE_KEY not in log + shown.out + shown.err
    assert sl.SpendLedger(owner["ledger"], mode=sl.MODE_LIVE).state().committed == before


def _hang_up(wfile):
    pass


@pytest.mark.parametrize("answer", [(429, {}), (500, {}), (529, {}), (302, {}), (201, {}), (200, {}), (200, {"input_tokens": "9"}), (200, []), _hang_up])
def test_a_key_check_without_a_clear_yes_starts_nothing_and_is_not_repeated(owner, live_flag, monkeypatch, tmp_path, capsys, private_home_note, answer):
    code, server = _checked(owner, monkeypatch, tmp_path, answer)
    shown = capsys.readouterr().err
    assert code == 3 and "could not be checked" in shown and "approval can still be used" in shown
    assert len(server.checks) == 1 and server.requests == [] and _approval_unused(owner, private_home_note)


def test_a_good_key_is_checked_once_between_the_confirmation_and_the_claim(owner, live_flag, monkeypatch, tmp_path):
    order = []
    claim, human, check = lt.claim_approval, live_session.require_human, lt.AnthropicLiveTransport.check_key
    monkeypatch.setattr(live_session, "require_human", lambda *a, **k: (human(*a, **k), order.append("confirmed")))
    monkeypatch.setattr(lt.AnthropicLiveTransport, "check_key", lambda self, *a: (order.append("checked"), check(self, *a))[1])
    monkeypatch.setattr(lt, "claim_approval", lambda *a, **k: (order.append("claimed"), claim(*a, **k)))
    code, server = _checked(owner, monkeypatch, tmp_path, (200, {"input_tokens": 9}),
                            script=[(401, {}, api_error("authentication_error", "x"))])
    assert code == 0 and order == ["confirmed", "checked", "claimed"] and len(server.checks) == len(server.requests) == 1
    (sent,) = server.checks
    assert set(sent["body"]) == {"model", "messages"} and sent["body"]["model"] == "claude-haiku-5-5"
    assert sent["headers"]["authorization"] == f"Bearer {FAKE_KEY}"


def test_the_key_check_needs_the_confirmation_and_the_flag(owner, live_flag, monkeypatch, tmp_path):
    code, server = _checked(owner, monkeypatch, tmp_path, (200, {"input_tokens": 9}), typed="0\nyes\n")
    assert code == 3 and server.checks == server.requests == []
    session = gate(owner)
    monkeypatch.setattr(mg, "LIVE_CALLS_PERMITTED", False)
    with pytest.raises(mg.LiveCallsDisabled):
        session.transport.check_key()


def test_an_old_key_file_gets_a_warning_with_its_age_and_is_not_refused(owner, live_flag, monkeypatch, tmp_path, capsys):
    rejected = [(401, {}, api_error("authentication_error", "x"))]
    old = NOW.timestamp() - 90 * 86400
    os.utime(owner["credential"], (old, old))
    code, _ = _checked(owner, monkeypatch, tmp_path, (200, {"input_tokens": 9}), script=rejected)
    assert code == 0 and "WARNING: the key file is 90 days old" in capsys.readouterr().err


def test_a_new_key_file_gets_no_warning(owner, live_flag, monkeypatch, tmp_path, capsys):
    os.utime(owner["credential"], (NOW.timestamp() - 23 * 3600,) * 2)
    _checked(owner, monkeypatch, tmp_path, (401, {}))
    assert "WARNING" not in capsys.readouterr().err


# ---------------------------------------------------------------- one episode and 30 calls, whatever the authorization says
@pytest.mark.parametrize("change", [{"max_model_calls": 31}, {"max_model_calls": 150}, {"max_episodes": 2}])
def test_more_than_the_smoke_test_is_refused_even_with_a_recomputed_hash(owner, live_flag, monkeypatch, change):
    monkeypatch.setattr(lt, "read_credential", lambda path: pytest.fail("the key was read"))
    owner["authorization"].write_text(json.dumps(authorization(**change)), encoding="utf-8")
    with pytest.raises(lt.LiveGateRefused, match="smoke test"):
        gate(owner)


def test_a_smaller_smoke_test_is_allowed_and_kept(owner, api, live_flag, monkeypatch, tmp_path):
    owner["authorization"].write_text(json.dumps(authorization(max_model_calls=3)), encoding="utf-8")
    server = api([(200, {}, message([tool_use(f"c{i}")])) for i in range(9)])
    _, report = _rehearse(owner, server, monkeypatch, tmp_path / "s")
    assert report["gateway"]["stop_reason"] == "model_call_limit" and len(server.requests) == 3


def test_the_transport_itself_never_sends_more_than_30(owner, api, live_flag):
    server = api([(200, {}, message([tool_use(f"c{i}")])) for i in range(40)])
    session = gate(owner, connection=server.connection)
    object.__setattr__(session.authorization, "max_model_calls", 1000)
    with pytest.raises(mg.LiveCallsDisabled):
        for _ in range(40):
            session.transport.send({"model": "claude-haiku-5-5"}, 5.0)
    assert len(server.requests) == 30


# ---------------------------------------------------------------- the reservation is an upper bound for any tokenizer
def _calls(records):
    return [r for r in records if r["event"] == "model_call"]


def test_a_live_call_reserves_a_token_per_byte_at_the_dearest_input_price(owner, api, live_flag):
    server = api([(200, {}, message([{"type": "text", "text": "\u5b57\U0001f680" * 200}, tool_use(f"c{i}")])) for i in range(3)])
    session, gateway, game, records = build(owner, server)
    for _ in range(3):
        play(gateway, game, gateway.turn())
    price = session.config.pricing
    for sent, call in zip(server.requests, _calls(records), strict=True):
        images = re.findall(r'"data": "([^"]+)"', json.dumps(sent["body"]))
        text = json.dumps(sent["body"], ensure_ascii=False).encode("utf-8")
        bound = len(text) - sum(map(len, images)) + 1196 * len(images) + 286
        assert images and call["input_tokens_upper_bound"] >= bound
        dearest = (Decimal(call["input_tokens_upper_bound"]) * price.input_per_mtok * 2 + 2048 * price.output_per_mtok) / 1_000_000
        assert Decimal(call["worst_case_usd"]) == dearest
    assert session.ledger.state().open_reservations == {}


@pytest.mark.parametrize("usage", [{"input_tokens": 60000, "output_tokens": 50},
                                   {"input_tokens": 10, "output_tokens": 50, "cache_creation_input_tokens": 60000}])
def test_a_report_above_the_reservation_stops_the_run_at_once(owner, api, live_flag, usage):
    server = api([(200, {}, message([tool_use(f"c{i}")], usage=usage)) for i in range(5)])
    session, gateway, _, records = build(owner, server)
    with pytest.raises(mg.GatewayStopped):
        gateway.turn()
    assert gateway.stop_reason == "charge_above_reservation" and len(server.requests) == 1
    assert Decimal(_calls(records)[0]["outcome"]["charged_usd"]) == session.config.pricing.cost(mp.parse_usage(usage))


@pytest.mark.parametrize("scope,left", [("session", "0.02"), ("cumulative", "0.02")])
def test_no_total_passes_a_cap_when_every_call_costs_all_it_reserved(owner, api, live_flag, scope, left):
    if scope == "session":
        owner["authorization"].write_text(json.dumps(authorization(session_cap_usd=left)), encoding="utf-8")
    server = api()
    session = gate(owner, connection=server.connection)
    if scope == "cumulative":
        rid = session.ledger.reserve(session="earlier", call=1, worst_case="0.873981", session_cap="1", cumulative_cap="1")
        session.ledger.settle(rid, charged="0.873981", basis="test")
    start = session.ledger.state().committed
    records = []
    gateway = mg.VisionGateway(session.config, session.adapter, session.transport, session.ledger, session_id="s", sink=records.append)
    game = Game()
    gateway.record_game(game.observation())
    reserve = session.ledger.reserve

    def dearest(**kwargs):      # the provider reports exactly the bound, all of it as cache writes
        bound = kwargs["detail"]["input_tokens_upper_bound"]
        server.script.append((200, {}, message([tool_use(f"c{kwargs['call']}")], usage={
            "input_tokens": 0, "output_tokens": 2048, "cache_creation_input_tokens": bound})))
        return reserve(**kwargs)

    session.ledger.reserve = dearest
    with pytest.raises(mg.GatewayStopped):
        while True:
            play(gateway, game, gateway.turn())
    spent = session.ledger.state().committed - start
    assert gateway.stop_reason == f"budget_exhausted_{scope}" and len(server.requests) > 2
    assert spent <= Decimal(left) and session.ledger.state().committed <= 1
    assert all(Decimal(c["outcome"]["charged_usd"]) == Decimal(c["worst_case_usd"]) for c in _calls(records)[:-1])


def test_a_normal_episode_keeps_all_30_calls(owner, api, live_flag):
    """300 characters with every move, and even if every call cost all it reserved."""
    server = api([(200, {}, message([{"type": "text", "text": "x" * 300}, tool_use(f"c{i}")])) for i in range(30)])
    _, gateway, game, records = build(owner, server)
    with pytest.raises(mg.GatewayStopped):
        while True:
            play(gateway, game, gateway.turn())
    assert gateway.stop_reason == "model_call_limit" and len(server.requests) == 30
    assert sum(Decimal(c["worst_case_usd"]) for c in _calls(records)) < Decimal("0.20")


def test_offline_accounting_keeps_the_protocols_estimate(tmp_path):
    """The protocol describes the estimate; only a transport that spends real money reserves more."""
    config = mg.GatewayConfig(provider_id="offline-mock", model_id="mock-vision-0", pricing=mg.ModelPricing("0.10", "0.50", source="test"),
                              session_cap_usd="1", cumulative_cap_usd="1")
    records = []
    gateway = mg.VisionGateway(config, mp.MockAdapter(), mp.OfflineTransport(mp.MockVisionProvider([])),
                               sl.SpendLedger(tmp_path / "mock.jsonl", mode=sl.MODE_OFFLINE_MOCK), session_id="s", sink=records.append)
    gateway.record_game(Game().observation())
    gateway.turn()
    (call,) = _calls(records)
    assert "input_tokens_upper_bound" not in call
    assert Decimal(call["worst_case_usd"]) == config.pricing.cost(mp.Usage(call["estimated_input_tokens"], config.max_output_tokens))


# ---------------------------------------------------------------- model, effort and prices are pinned in code, not in the file
LIST_PRICES = {"input_per_mtok": "0.10", "output_per_mtok": "0.50", "over_threshold_input_per_mtok": "0.50", "over_threshold_output_per_mtok": "2.50"}


def _written(owner, monkeypatch, **change):
    owner["authorization"].write_text(json.dumps(authorization(**change)), encoding="utf-8")     # with a recomputed hash
    monkeypatch.setattr(lt, "read_credential", lambda path: pytest.fail("the key was read"))


@pytest.mark.parametrize("change", [{"model_id": "claude-opus-5-6"}, {"model_id": "claude-haiku-4-5"}, {"model_id": "claude-haiku-5-5 "},
                                    {"model_id": "claude-haiku-5-5-fast"}, {"effort": "high"}, {"effort": "medium"}])
def test_only_the_approved_model_and_effort_open_the_gate(owner, live_flag, monkeypatch, change):
    _written(owner, monkeypatch, **change)
    with pytest.raises(lt.LiveGateRefused, match="only claude-haiku-5-5 at effort low"):
        gate(owner)
    assert not owner["ledger"].exists()


@pytest.mark.parametrize("change", [{name: value} for name, listed in LIST_PRICES.items() for value in ("0", str(Decimal(listed) - Decimal("0.001")))]
                         + [dict.fromkeys(LIST_PRICES, "0"), {"threshold_input_tokens": 100001}, {"threshold_input_tokens": 10**9}])
def test_prices_below_the_list_are_refused(owner, live_flag, monkeypatch, change):
    _written(owner, monkeypatch, **change)
    with pytest.raises(lt.LiveGateRefused, match="list price"):
        gate(owner)
    assert not owner["ledger"].exists()


def test_a_forged_authorization_asks_nothing_and_uses_nothing(owner, live_flag, monkeypatch, tmp_path, capsys, private_home_note):
    owner["authorization"].write_text(json.dumps(authorization(model_id="claude-opus-5-6")), encoding="utf-8")
    code, server = _checked(owner, monkeypatch, tmp_path, (200, {"input_tokens": 9}))
    assert code == 3 and "REFUSED" in capsys.readouterr().err and server.checks == server.requests == []
    assert not owner["ledger"].exists() and not list(private_home_note.parent.glob("*.used"))


def test_higher_prices_are_allowed(owner, live_flag):
    owner["authorization"].write_text(json.dumps(authorization(input_per_mtok="0.11", threshold_input_tokens=90000)), encoding="utf-8")
    assert gate(owner).config.pricing.input_per_mtok == Decimal("0.11")


@pytest.mark.parametrize("over", [False, True])
def test_every_kind_of_token_is_booked_at_its_list_price_or_more(owner, live_flag, over):
    """The price page read on 2026-12-26: input, 5-minute and 1-hour cache writes, cache reads, output."""
    listed = {"input": "0.10", "write": "0.20", "read": "0.01", "output": "0.50"}
    if over:
        listed = {k: Decimal(v) * 5 for k, v in listed.items()}
    count, price = (100_001 if over else 100_000), gate(owner).config.pricing
    for kind, usage in {"input": mp.Usage(count, 0), "write": mp.Usage(0, 0, cache_write_tokens=count), "read": mp.Usage(0, 0, cache_read_tokens=count)}.items():
        assert price.cost(usage) >= Decimal(listed[kind]) * count / 1_000_000, kind
    prompt = mp.Usage(count, 0)
    assert price.cost(mp.Usage(count, 2048)) - price.cost(prompt) >= Decimal(listed["output"]) * 2048 / 1_000_000


def test_the_transport_itself_sends_only_to_the_approved_model(owner, api, live_flag):
    server = api()
    session = gate(owner, connection=server.connection)
    object.__setattr__(session.authorization, "model_id", "claude-opus-5-6")
    with pytest.raises(mg.LiveCallsDisabled):
        session.transport.send({"model": "claude-opus-5-6"}, 5.0)
    with pytest.raises(mg.LiveCallsDisabled):
        session.transport.check_key()
    assert server.requests == server.checks == []


@pytest.mark.parametrize("model", ["claude-opus-5-6", None, "", "claude-haiku-5-5-20261007"])
@pytest.mark.parametrize("usage", [{"input_tokens": 2500, "output_tokens": 50}, {"input_tokens": 60000, "output_tokens": 2000}])
def test_a_reply_from_another_model_keeps_the_whole_reservation(owner, api, live_flag, model, usage):
    server = api([(200, {}, message([tool_use()], model=model, usage=usage))])
    session, gateway, _, records = build(owner, server)
    with pytest.raises(mg.GatewayStopped):
        gateway.turn()
    (call,) = _calls(records)
    listed = session.config.pricing.cost(mp.parse_usage(usage))
    assert gateway.stop_reason == "model_mismatch" and len(server.requests) == 1
    assert Decimal(call["outcome"]["charged_usd"]) == max(Decimal(call["worst_case_usd"]), listed)
    state = session.ledger.state()
    assert state.spent - state.opening == Decimal(call["outcome"]["charged_usd"]) and not state.open_reservations


@pytest.mark.parametrize("geo,full", [("us", True), ("somewhere", True), (7, True), ("global", False), ("not_available", False), (None, False)])
def test_a_reply_billed_above_the_list_price_keeps_the_whole_reservation(owner, api, live_flag, geo, full):
    """A workspace can default to US-only inference, which costs 1.1 times the list price."""
    usage = {"input_tokens": 2500, "output_tokens": 50, "inference_geo": geo}
    session, gateway, _, records = build(owner, api([(200, {}, message([tool_use()], usage=usage))]))
    assert gateway.turn()["tool_calls"]
    (call,) = _calls(records)
    assert (Decimal(call["outcome"]["charged_usd"]) == Decimal(call["worst_case_usd"])) is full
    assert session.ledger.state().session_total["s"] == Decimal(call["outcome"]["charged_usd"])


# ---------------------------------------------------------------- the key check ends in time, with a small answer
def _drip(part):
    def answer(wfile):
        try:
            wfile.write(b"HTTP/1.1 200 OK\r\n" + (b"" if part == "headers" else b"content-length: 100000\r\n\r\n"))
            for i in range(60):
                wfile.write(b"x-a%d: b\r\n" % i if part == "headers" else b" ")
                wfile.flush()
                time.sleep(0.2)
        except OSError:
            pass
    return answer


@pytest.mark.parametrize("part", ["headers", "body"])
def test_the_key_check_has_one_deadline_however_slowly_the_answer_drips(owner, live_flag, monkeypatch, tmp_path, capsys, private_home_note, part):
    check = lt.AnthropicLiveTransport.check_key
    took = []

    def timed(self):
        started = time.monotonic()
        try:
            return check(self, 1.0)
        finally:
            took.append(time.monotonic() - started)

    monkeypatch.setattr(lt.AnthropicLiveTransport, "check_key", timed)
    code, server = _checked(owner, monkeypatch, tmp_path, _drip(part))
    shown = capsys.readouterr().err
    assert took[0] < 4, took
    assert code == 3 and "could not be checked" in shown and "approval can still be used" in shown
    assert len(server.checks) == 1 and server.requests == [] and _approval_unused(owner, private_home_note)


NESTED = b"[" * 200_000 + b"]" * 200_000


@pytest.mark.parametrize("body", [b'{"input_tokens": 9, "x": "' + b"y" * 70_000 + b'"}', b'{"input_tokens": 9, "x": ' + b"[" * 25_000 + b"]" * 25_000 + b"}",
                                  NESTED, b'{"input_tokens": 9, "x": ' + b"[" * 500 + b"]" * 500 + b"}"])
def test_a_huge_or_deeply_nested_key_check_answer_is_a_failed_check(owner, live_flag, monkeypatch, tmp_path, capsys, private_home_note, body):
    code, server = _checked(owner, monkeypatch, tmp_path, (200, body))
    shown = capsys.readouterr().err
    assert code == 3 and "could not be checked" in shown and "approval can still be used" in shown
    assert len(server.checks) == 1 and server.requests == [] and _approval_unused(owner, private_home_note)


@pytest.mark.parametrize("depth", [90, 300, 600, 900, 5000, 200_000])
@pytest.mark.parametrize("status", [200, 400, 500])
def test_a_deeply_nested_paid_answer_is_booked_and_never_breaks_the_run(owner, api, live_flag, depth, status):
    nest = b"[" * depth + b"]" * depth
    good = json.dumps(message([tool_use("deep")])).encode()
    server = api([(status, {}, good.replace(b'["ArrowUp"]', nest)), (200, {}, message([tool_use("next")]))])
    session, gateway, _, records = build(owner, server)
    if status == 400:
        with pytest.raises(mg.GatewayStopped):
            gateway.turn()
    else:
        assert gateway.turn()["tool_calls"][0]["id"] == "next"
        assert Decimal(_calls(records)[0]["outcome"]["charged_usd"]) == Decimal(_calls(records)[0]["worst_case_usd"])
    assert not session.ledger.state().open_reservations


def test_an_absurd_token_count_is_not_a_count(owner, api, live_flag):
    server = api([(200, {}, message([tool_use()], usage={"input_tokens": 10**40, "output_tokens": 50}))])
    session, gateway, _, records = build(owner, server)
    with pytest.raises(mg.GatewayStopped):
        gateway.turn()
    assert gateway.stop_reason == "usage_missing" and not session.ledger.state().open_reservations
    assert Decimal(_calls(records)[0]["outcome"]["charged_usd"]) == Decimal(_calls(records)[0]["worst_case_usd"])


def test_a_deeply_nested_authorization_is_refused(owner, live_flag):
    owner["authorization"].write_bytes(NESTED)
    with pytest.raises(lt.LiveGateRefused, match="not valid JSON"):
        gate(owner)
