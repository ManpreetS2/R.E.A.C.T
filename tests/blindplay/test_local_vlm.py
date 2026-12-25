"""Offline & loopback tests for segregated Track B local open-weight VLM adapters.

No remote calls, no model downloads, no paid spending, and ``LIVE_CALLS_PERMITTED`` / ``LOCAL_VLM_PERMITTED`` remain
``False`` by default.
"""

from __future__ import annotations

import base64
import dataclasses
import hashlib
import http.client
import json
import os
import socket
import threading
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from rewardbench.blindplay import (
    contract,
    host as host_mod,
    isolation,
    local_providers as lp,
    local_session as ls,
    local_transport as loc_t,
    model_gateway as mg,
    model_providers as mp,
    offline_demo,
    replay,
    spend_ledger as sl,
)

FAKE_WEIGHTS_SHA = "a" * 64
FAKE_MMPROJ_SHA = "b" * 64
HF_REV = "c" * 40
ZERO_PRICING = mg.ModelPricing("0", "0", source="local-inference-0-usd")


@pytest.fixture(autouse=True)
def plain_environment(monkeypatch):
    """The local transport refuses to run beside proxy or cloud-credential variables, which cloud machines set. Tests of
    those refusals pass their own environment."""
    for name in [*loc_t._PROXY_ENV_NAMES, *ls.ambient_cloud_credentials(os.environ)]:
        monkeypatch.delenv(name, raising=False)


def _prov(**overrides: Any) -> lp.LocalProvenance:
    defaults: dict[str, Any] = dict(
        engine="llama.cpp",
        engine_version="b4500",
        hf_repo="unsloth/Qwen3-VL-8B-Instruct-GGUF",
        hf_revision=HF_REV,
        quantization="Q4_K_M",
        weights_sha256=FAKE_WEIGHTS_SHA,
        mmproj_sha256=FAKE_MMPROJ_SHA,
        context_tokens=16384,
        temperature="0.0",
        top_p="1.0",
        seed=0,
        host_chip="Apple M4",
        host_os="macOS",
        host_ram_gb=24,
    )
    defaults.update(overrides)
    return lp.LocalProvenance(**defaults)


def test_provenance_validation_and_mmproj_requirement():
    with pytest.raises(ValueError, match="mmproj_sha256"):
        _prov(engine="llama.cpp", mmproj_sha256=None)
    # Non-llama.cpp stacks may bundle weights into one digest without a separate mmproj.
    mlx = _prov(engine="mlx-vlm", quantization="4-bit", mmproj_sha256=None)
    assert dict(mlx.settings_tuple())["engine"] == "mlx-vlm"
    with pytest.raises(ValueError, match="weights_sha256"):
        _prov(weights_sha256="not-a-sha")
    with pytest.raises(ValueError, match="temperature"):
        _prov(temperature="-0.1")
    with pytest.raises(ValueError, match="invalid decimal sampling"):
        _prov(temperature="abc")
    with pytest.raises(ValueError, match="non-empty string"):
        _prov(temperature=0.0)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="non-empty string"):
        _prov(top_p=True)  # type: ignore[arg-type]
    assert all(isinstance(k, str) and isinstance(v, str) for k, v in mlx.settings_tuple())


def test_local_adapter_formats_openai_messages_and_folds_tool_images():
    adapter = lp.OpenAICompatibleLocalAdapter(_prov(fold_tool_images_to_user=True))
    b64_img = base64.b64encode(b"fake-png").decode("ascii")
    neutral = {
        "model": "Qwen3-VL-8B-Instruct-Q4_K_M",
        "system": contract.OBJECTIVE,
        "tools": list(contract.V2.tools),
        "max_output_tokens": 512,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": contract.OBJECTIVE},
                    {"type": "image", "media_type": "image/png", "seq": 1, "sha256": "0" * 64, "base64": b64_img},
                ],
            },
            {
                "role": "assistant",
                "content": [{"type": "text", "text": "Checking telemetry."}],
                "tool_calls": [
                    {"id": "call_1", "name": "observe", "arguments": {}},
                    {"id": "call_2", "name": "act", "arguments": {"keys": ["ArrowUp"], "frames": 10}},
                ],
            },
            {
                "role": "tool",
                "tool_call_id": "call_1",
                "content": [
                    {"type": "text", "text": '{"episode":1}'},
                    {"type": "image", "media_type": "image/png", "seq": 2, "sha256": "1" * 64, "base64": b64_img},
                ],
                "is_error": False,
            },
            {
                "role": "tool",
                "tool_call_id": "call_2",
                "content": [
                    {"type": "text", "text": '{"episode":1,"frames_advanced":10}'},
                    {"type": "image", "media_type": "image/png", "seq": 3, "sha256": "2" * 64, "base64": b64_img},
                ],
                "is_error": False,
            },
        ],
    }
    wire = adapter.build_request(neutral)
    assert wire["model"] == "Qwen3-VL-8B-Instruct-Q4_K_M"
    assert wire["tool_choice"] == "auto" and wire["stream"] is False
    assert wire["temperature"] == 0.0 and wire["seed"] == 0
    roles = [m["role"] for m in wire["messages"]]
    # Both OpenAI tool messages stay contiguous right after assistant tool_calls before folded user screenshot message.
    assert roles == ["system", "user", "assistant", "tool", "tool", "user"]
    assert isinstance(wire["messages"][3]["content"], str)
    assert len(wire["messages"][5]["content"]) == 2
    assert wire["messages"][5]["content"][0]["image_url"]["url"].startswith("data:image/png;base64,")


def test_local_adapter_parse_response_strict():
    adapter = lp.OpenAICompatibleLocalAdapter(_prov())
    ok = mp.TransportResponse(
        200,
        {
            "id": "chatcmpl-1",
            "model": "Qwen3-VL-8B-Instruct-Q4_K_M",
            "choices": [
                {
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {"id": "c1", "type": "function", "function": {"name": "act", "arguments": '{"keys":["ArrowUp"],"frames":30}'}}
                        ],
                    },
                }
            ],
            "usage": {"prompt_tokens": 1400, "completion_tokens": 25},
        },
        headers={"x-request-id": "req-local-1"},
    )
    reply = adapter.parse_response(ok)
    assert reply.stop == "tool_use"
    assert reply.text == ""
    assert reply.tool_calls == ({"id": "c1", "name": "act", "arguments": {"keys": ["ArrowUp"], "frames": 30}},)
    assert reply.usage == mp.Usage(input_tokens=1400, output_tokens=25)
    assert reply.request_id == "req-local-1"

    bad_args = mp.TransportResponse(
        200,
        {
            "model": "Qwen3-VL-8B-Instruct-Q4_K_M",
            "choices": [{"finish_reason": "tool_calls", "message": {"tool_calls": [{"id": "c1", "function": {"name": "act", "arguments": "[1,2]"}}]}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        },
    )
    with pytest.raises(mp.ProviderProtocolError, match="JSON object"):
        adapter.parse_response(bad_args)

    pinned_adapter = lp.OpenAICompatibleLocalAdapter(_prov(), expected_model_id="Qwen3-VL-8B-Instruct-Q4_K_M")
    swapped = mp.TransportResponse(
        200,
        {
            "model": "some-other-model",
            "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "hi"}}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 2},
        },
    )
    with pytest.raises(mp.ProviderProtocolError, match="does not match authorized"):
        pinned_adapter.parse_response(swapped)


def test_verify_declared_artifact_hashes_distinguishes_files(tmp_path):
    w = tmp_path / "model.gguf"
    m = tmp_path / "mmproj.gguf"
    w.write_bytes(b"weights-bytes")
    m.write_bytes(b"mmproj-bytes")
    w_sha = hashlib.sha256(b"weights-bytes").hexdigest()
    m_sha = hashlib.sha256(b"mmproj-bytes").hexdigest()
    prov = _prov(weights_sha256=w_sha, mmproj_sha256=m_sha)
    verified = lp.verify_declared_artifact_hashes(prov, weights_path=w, mmproj_path=m)
    assert verified["sha256_verification_scope"] == "verified_local_files"
    assert verified["verified_weights_sha256"] == w_sha
    assert verified["verified_mmproj_sha256"] == m_sha
    w.write_bytes(b"tampered")
    with pytest.raises(ValueError, match="!= declared"):
        lp.verify_declared_artifact_hashes(prov, weights_path=w, mmproj_path=m)


def test_local_gates_default_closed_and_loopback_enforced(tmp_path, monkeypatch):
    assert mg.LIVE_CALLS_PERMITTED is False
    assert loc_t.LOCAL_VLM_PERMITTED is False

    with pytest.raises(loc_t.LocalGateRefused, match="non-loopback"):
        loc_t.LocalAuthorization(config_sha256="0" * 64, model_id="qwen3-vl", host="example.com", port=8080, max_model_calls=10)
    with pytest.raises(loc_t.LocalGateRefused, match="64-hex"):
        loc_t.LocalAuthorization(config_sha256="short", model_id="qwen3-vl", host="127.0.0.1", port=8080, max_model_calls=10)
    with pytest.raises(loc_t.LocalGateRefused, match="invalid loopback port"):
        loc_t.LocalAuthorization(config_sha256="0" * 64, model_id="qwen3-vl", host="127.0.0.1", port=70000, max_model_calls=10)
    with monkeypatch.context() as mp_ctx:
        mp_ctx.setattr(socket, "getaddrinfo", lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 8080))])
        with pytest.raises(loc_t.LocalGateRefused, match="loopback"):
            loc_t.LocalAuthorization(config_sha256="0" * 64, model_id="qwen3-vl", host="localhost", port=8080, max_model_calls=10)
    assert loc_t.has_non_loopback_peer([]) is True
    assert loc_t.has_non_loopback_peer([{}]) is True
    assert loc_t.has_non_loopback_peer([("bad",)]) is True
    assert loc_t.has_non_loopback_peer([(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("not-an-ip", 8080))]) is True
    assert loc_t.has_non_loopback_peer([(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 8080))]) is False

    prov = _prov()
    adapter = lp.OpenAICompatibleLocalAdapter(prov)
    cfg = mg.GatewayConfig(
        provider_id="local-openai",
        model_id="Qwen3-VL-8B-Instruct-Q4_K_M",
        pricing=ZERO_PRICING,
        session_cap_usd="0",
        cumulative_cap_usd="0",
        adapter_settings=adapter.settings(),
    )
    auth = loc_t.LocalAuthorization(
        config_sha256=cfg.sha256(),
        model_id=cfg.model_id,
        host="127.0.0.1",
        port=8080,
        max_model_calls=10,
    )
    transport = loc_t.LoopbackLocalTransport(auth)
    ledger = sl.SpendLedger(tmp_path / "local.jsonl", mode=sl.MODE_LOCAL_ZERO)

    with pytest.raises(mg.LiveCallsDisabled, match="local VLM calls are disabled"):
        mg.VisionGateway(cfg, adapter, transport, ledger, session_id="s1")

    with pytest.raises(mg.LiveCallsDisabled):
        transport.send({"model": cfg.model_id, "messages": []}, 5.0)

    # Even with local flag toggled in test, wrong ledger or unexpected wire field must refuse.
    monkeypatch.setattr(loc_t, "LOCAL_VLM_PERMITTED", True)
    mock_ledger = sl.SpendLedger(tmp_path / "mock.jsonl", mode=sl.MODE_OFFLINE_MOCK)
    with pytest.raises(mg.LiveCallsDisabled, match="local-zero ledger"):
        mg.VisionGateway(cfg, adapter, transport, mock_ledger, session_id="s2")
    with pytest.raises(mg.LiveCallsDisabled, match="unexpected local wire fields"):
        transport.send({"model": cfg.model_id, "messages": [], "extra_field": 1}, 5.0)


def test_local_memory_budget_preflight():
    assert loc_t.check_local_memory_budget(required_free_gb=10.0, free_gb_provider=lambda: 14.5) == 14.5
    with pytest.raises(loc_t.LocalGateRefused, match="insufficient available memory"):
        loc_t.check_local_memory_budget(required_free_gb=10.0, free_gb_provider=lambda: 7.25)


class _MockOpenAILocalServer:
    def __init__(self, model_id: str, replies: list[dict[str, Any]]) -> None:
        self.model_id = model_id
        self.replies = list(replies)
        self.requests: list[dict[str, Any]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path != loc_t.MODELS_PATH:
                    self.send_error(404)
                    return
                payload = {"object": "list", "data": [{"id": outer.model_id, "object": "model"}]}
                data = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self) -> None:
                if self.path != loc_t.CHAT_COMPLETIONS_PATH:
                    self.send_error(404)
                    return
                raw = self.rfile.read(int(self.headers["content-length"]))
                body = json.loads(raw)
                outer.requests.append(body)
                payload = outer.replies.pop(0) if outer.replies else {
                    "id": "end",
                    "model": outer.model_id,
                    "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "done"}}],
                    "usage": {"prompt_tokens": 500, "completion_tokens": 10},
                }
                data = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("x-request-id", f"loc_{len(outer.requests)}")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args: Any) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def port(self) -> int:
        return int(self.server.server_address[1])

    def connection(self, host: str, port: int, timeout: float) -> http.client.HTTPConnection:
        assert host == "127.0.0.1"
        return http.client.HTTPConnection(host, port, timeout=timeout)


def _isolation_reason() -> str | None:
    reason = isolation.supported()
    if reason:
        return reason
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        return f"browser unavailable: {str(exc).splitlines()[0]}"
    return None


_ISO_REASON = _isolation_reason()


@pytest.mark.skipif(_ISO_REASON is not None, reason=_ISO_REASON or "")
def test_complete_local_loopback_path_in_sandbox(tmp_path, monkeypatch):
    real_create = socket.create_connection

    def loopback_only(address, *args, **kwargs):
        assert address[0] == "127.0.0.1", f"unexpected socket target {address}"
        return real_create(address, *args, **kwargs)

    monkeypatch.setattr(socket, "create_connection", loopback_only)
    monkeypatch.setattr(loc_t, "LOCAL_VLM_PERMITTED", True)
    assert mg.LIVE_CALLS_PERMITTED is False

    model_id = "Qwen3-VL-8B-Instruct-Q4_K_M"

    def make_reply(cid: str, keys: list[str], frames: int) -> dict[str, Any]:
        return {
            "id": f"chatcmpl-{cid}",
            "model": model_id,
            "choices": [{
                "finish_reason": "tool_calls",
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [{
                        "id": cid,
                        "type": "function",
                        "function": {"name": "act", "arguments": json.dumps({"keys": keys, "frames": frames})},
                    }],
                },
            }],
            "usage": {"prompt_tokens": 1600, "completion_tokens": 20},
        }

    srv = _MockOpenAILocalServer(
        model_id,
        [
            make_reply("a", ["ArrowUp"], 60),
            make_reply("b", ["ArrowLeft", "Space"], 45),
            make_reply("s", ["KeyS"], 120),
            make_reply("c", [], 120),
            make_reply("d", [], 120),
            make_reply("e", [], 120),
        ],
    )
    try:
        prov = _prov()
        adapter = lp.OpenAICompatibleLocalAdapter(prov)
        config = mg.GatewayConfig(
            provider_id="local-openai",
            model_id=model_id,
            pricing=ZERO_PRICING,
            session_cap_usd="0",
            cumulative_cap_usd="0",
            max_episodes=1,
            max_model_calls=6,
            adapter_settings=adapter.settings(),
        )
        auth = loc_t.LocalAuthorization(
            config_sha256=config.sha256(),
            model_id=model_id,
            host="127.0.0.1",
            port=srv.port,
            max_model_calls=6,
        )
        transport = loc_t.LoopbackLocalTransport(auth, connection_factory=srv.connection)
        assert transport.probe_model_id() == model_id
        ledger_path = tmp_path / "local-ledger.jsonl"
        ledger = sl.SpendLedger(ledger_path, mode=sl.MODE_LOCAL_ZERO)
        out = tmp_path / "local-session"
        gateway = mg.VisionGateway(
            config,
            adapter,
            transport,
            ledger,
            session_id="local-smoke",
        )
        manifest = host_mod.Host(
            host_mod.HostConfig(
                out=out,
                mode="model",
                keyset=contract.V2.keyset,
                max_episodes=1,
                episode_frame_budget=8000,
                max_wall_seconds=config.max_wall_seconds,
                max_requests=1000,
                player_label="pytest local-loopback (NOT REAL MODEL)",
            ),
            gateway=gateway,
        ).run()

        audit = offline_demo.audit_session(out, ledger_path)
        assert manifest["status"] == "closed"
        assert manifest["player_is_ai"] is True
        assert manifest["gateway_session"]["stop_reason"] == "model_call_limit"
        assert ledger.state().spent == Decimal(0)
        assert ledger.state().open_reservations == {}
        assert audit["transcript"]["valid"] and audit["ledger_open_reservations"] == []
        assert audit["max_images_in_a_call"] <= 4 and audit["privileged_words_sent"] == []

        referee = [json.loads(x) for x in (out / "referee/player_transcript.jsonl").read_text(encoding="utf-8").splitlines()]
        acts = [(e["request"]["keys"], e["request"]["frames"]) for e in referee if e["request"]["tool"] == "act"]
        assert acts == [(["ArrowUp"], 60), (["ArrowLeft", "Space"], 45), ([], 120), ([], 120), ([], 120)]

        # Verify exact last-four real PNG screenshots reached the localhost OpenAI server.
        shown = [e["response"]["image"]["sha256"] for e in referee if "image" in e["response"]]
        sent: list[str] = []
        for msg in srv.requests[-1]["messages"]:
            if isinstance(msg.get("content"), list):
                for part in msg["content"]:
                    if part.get("type") == "image_url":
                        _, b64_data = part["image_url"]["url"].split(",", 1)
                        sent.append(hashlib.sha256(base64.b64decode(b64_data)).hexdigest())
        assert sent == shown[-5:-1]
        assert replay.replay(out / "referee")["reproduced"]
    finally:
        srv.server.shutdown()
        srv.server.server_close()


def test_local_session_cli_template_and_closed_gate(tmp_path, capsys):
    assert ls.main(["template"]) == 0
    tpl = json.loads(capsys.readouterr().out)
    assert tpl["schema"] == ls.LOCAL_AUTHORIZATION_SCHEMA
    assert tpl["provider_id"] == "local-openai"
    assert tpl["keyset"] == contract.V2.keyset

    auth_file = tmp_path / "local_auth.json"
    auth_file.write_text(json.dumps(tpl), encoding="utf-8")
    assert ls.main([
        "run",
        "--authorization",
        str(auth_file),
        "--ledger",
        str(tmp_path / "ledger.jsonl"),
        "--out",
        str(tmp_path / "out"),
    ]) == 2
    assert "REFUSED:" in capsys.readouterr().err

    # Unforged gate token required even in direct Python calls when flag is toggled.
    monkeypatch_session = ls.LocalSession(
        authorization=ls.LocalTrackBAuthorization(**{
            **tpl,
            "approved_by": "test",
            "git_commit": "e" * 40,
            "config_sha256": "0" * 64,
            "engine_version": "b4500",
            "hf_revision": HF_REV,
            "weights_sha256": FAKE_WEIGHTS_SHA,
            "mmproj_sha256": FAKE_MMPROJ_SHA,
        }),
        config=mg.GatewayConfig(
            provider_id="local-openai",
            model_id="Qwen3-VL-8B-Instruct-Q4_K_M",
            pricing=ZERO_PRICING,
            session_cap_usd="0",
            cumulative_cap_usd="0",
            adapter_settings=lp.OpenAICompatibleLocalAdapter(_prov()).settings(),
        ),
        adapter=lp.OpenAICompatibleLocalAdapter(_prov()),
        transport=loc_t.LoopbackLocalTransport(
            loc_t.LocalAuthorization(
                config_sha256=mg.GatewayConfig(
                    provider_id="local-openai",
                    model_id="Qwen3-VL-8B-Instruct-Q4_K_M",
                    pricing=ZERO_PRICING,
                    session_cap_usd="0",
                    cumulative_cap_usd="0",
                    adapter_settings=lp.OpenAICompatibleLocalAdapter(_prov()).settings(),
                ).sha256(),
                model_id="Qwen3-VL-8B-Instruct-Q4_K_M",
                host="127.0.0.1",
                port=8080,
                max_model_calls=1,
            )
        ),
        ledger=sl.SpendLedger(tmp_path / "bypass.jsonl", mode=sl.MODE_LOCAL_ZERO),
    )
    with pytest.raises(loc_t.LocalGateRefused, match="disabled"):
        ls.run_local_session(monkeypatch_session, out=tmp_path / "bypass-out", ledger_path=tmp_path / "bypass.jsonl", player_label="x")
    with pytest.MonkeyPatch.context() as mp_ctx:
        mp_ctx.setattr(loc_t, "LOCAL_VLM_PERMITTED", True)
        with pytest.raises(loc_t.LocalGateRefused, match="open_local_gate"):
            ls.run_local_session(monkeypatch_session, out=tmp_path / "bypass-out2", ledger_path=tmp_path / "bypass.jsonl", player_label="x")
        forged_bool = ls.LocalSession(
            authorization=monkeypatch_session.authorization,
            config=monkeypatch_session.config,
            adapter=monkeypatch_session.adapter,
            transport=monkeypatch_session.transport,
            ledger=monkeypatch_session.ledger,
            _gate_token=True,
        )
        with pytest.raises(loc_t.LocalGateRefused, match="open_local_gate"):
            ls.run_local_session(forged_bool, out=tmp_path / "bypass-out3", ledger_path=tmp_path / "bypass.jsonl", player_label="x")

    # Tampered provider_id, keyset, git_commit, ambient cloud credentials, and ambient proxies fail closed.
    bad_prov_file = tmp_path / "bad_prov.json"
    bad_prov_file.write_text(json.dumps({
        **tpl,
        "approved_by": "test",
        "git_commit": "e" * 40,
        "config_sha256": "0" * 64,
        "engine_version": "b4500",
        "hf_revision": HF_REV,
        "weights_sha256": FAKE_WEIGHTS_SHA,
        "mmproj_sha256": FAKE_MMPROJ_SHA,
        "provider_id": "anthropic",
    }), encoding="utf-8")
    with pytest.raises(loc_t.LocalGateRefused, match="provider_id"):
        ls.load_local_authorization(bad_prov_file)

    with pytest.MonkeyPatch.context() as mp_ctx:
        mp_ctx.setattr(loc_t, "LOCAL_VLM_PERMITTED", True)
        with pytest.raises(loc_t.LocalGateRefused, match="proxy"):
            ls.open_local_gate(authorization_path=auth_file, ledger_path=tmp_path / "l2.jsonl", environ={"HTTP_PROXY": "http://127.0.0.1:9999"}, confirm=lambda a: None)
        with pytest.raises(loc_t.LocalGateRefused, match="cloud credential"):
            ls.open_local_gate(authorization_path=auth_file, ledger_path=tmp_path / "l3.jsonl", environ={"ANTHROPIC_API_KEY": "sk-test"}, confirm=lambda a: None)

    class _RedirectConn:
        def request(self, *args: Any, **kwargs: Any) -> None:
            pass

        def getresponse(self) -> Any:
            return type("_R", (), {"status": 302, "read": lambda s, n=-1: b"", "getheaders": lambda s: [("location", "https://evil.example")]})()

        def close(self) -> None:
            pass

    redirect_transport = loc_t.LoopbackLocalTransport(
        monkeypatch_session.transport.authorization,
        connection_factory=lambda h, p, t: _RedirectConn(),  # type: ignore[return-value]
    )
    with pytest.MonkeyPatch.context() as mp_ctx:
        mp_ctx.setattr(loc_t, "LOCAL_VLM_PERMITTED", True)
        with pytest.raises(loc_t.LocalGateRefused, match="HTTP redirect"):
            redirect_transport.probe_model_id()
        with pytest.raises(loc_t.LocalGateRefused, match="HTTP redirect"):
            redirect_transport.send({"model": "Qwen3-VL-8B-Instruct-Q4_K_M", "messages": []}, 5.0)

        # CLI must confirm human interaction BEFORE opening any loopback connection / probing /v1/models.
        probed_calls: list[str] = []

        def _fail_if_probed(self: Any, timeout: float = 5.0) -> str:
            probed_calls.append("probed")
            return self.authorization.model_id

        valid_auth = dict(
            tpl,
            approved_by="test",
            git_commit="e" * 40,
            engine_version="b4500",
            hf_revision=HF_REV,
            weights_sha256=FAKE_WEIGHTS_SHA,
            mmproj_sha256=FAKE_MMPROJ_SHA,
        )
        _, cfg_ok = ls.build_local_config(valid_auth)
        valid_auth["config_sha256"] = cfg_ok.sha256()
        valid_auth_file = tmp_path / "valid_auth.json"
        valid_auth_file.write_text(json.dumps(valid_auth), encoding="utf-8")

        mp_ctx.setattr(loc_t.LoopbackLocalTransport, "probe_model_id", _fail_if_probed)
        mp_ctx.setattr(ls, "_git_state", lambda: {"commit": "e" * 40, "dirty": False})
        mp_ctx.setattr(loc_t, "check_local_memory_budget", lambda **kw: 16.0)
        mp_ctx.setattr(ls.sys, "stdin", type("_NonTTY", (), {"isatty": lambda s: False})())
        assert ls.main([
            "run",
            "--authorization",
            str(valid_auth_file),
            "--ledger",
            str(tmp_path / "l4.jsonl"),
            "--out",
            str(tmp_path / "out4"),
        ]) == 2
        assert probed_calls == []
        assert "real terminal" in capsys.readouterr().err

    # Malformed runtime config keys when running CLI produce clean REFUSED exit 2 rather than traceback.
    with pytest.MonkeyPatch.context() as mp_ctx:
        mp_ctx.setattr(loc_t, "LOCAL_VLM_PERMITTED", True)
        mp_ctx.setattr(ls, "open_local_gate", lambda **kw: (_ for _ in ()).throw(mp.ProviderProtocolError("bad body")))
        assert ls.main([
            "run",
            "--authorization",
            str(auth_file),
            "--ledger",
            str(tmp_path / "ledger.jsonl"),
            "--out",
            str(tmp_path / "out2"),
        ]) == 2
        assert "REFUSED: bad body" in capsys.readouterr().err


@pytest.mark.skipif(_ISO_REASON is not None, reason=_ISO_REASON or "")
def test_local_session_open_gate_and_run_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setattr(loc_t, "LOCAL_VLM_PERMITTED", True)
    model_id = "Qwen3-VL-8B-Instruct-Q4_K_M"
    srv = _MockOpenAILocalServer(
        model_id,
        [{
            "id": "cmpl-1",
            "model": model_id,
            "choices": [{
                "finish_reason": "tool_calls",
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "act", "arguments": '{"keys":["ArrowUp"],"frames":15}'}}],
                },
            }],
            "usage": {"prompt_tokens": 1300, "completion_tokens": 12},
        }],
    )
    try:
        commit = "d" * 40
        auth_data = dict(
            ls.template(),
            approved_by="pytest",
            git_commit=commit,
            engine_version="b4500",
            hf_revision=HF_REV,
            weights_sha256=FAKE_WEIGHTS_SHA,
            mmproj_sha256=FAKE_MMPROJ_SHA,
            port=srv.port,
            max_model_calls=1,
        )
        _, cfg = ls.build_local_config(auth_data)
        auth_data["config_sha256"] = cfg.sha256()
        auth_file = tmp_path / "auth.json"
        auth_file.write_text(json.dumps(auth_data), encoding="utf-8")
        ledger_path = tmp_path / "ledger.jsonl"

        session = ls.open_local_gate(
            authorization_path=auth_file,
            ledger_path=ledger_path,
            connection_factory=srv.connection,
            state=lambda: {"commit": commit, "dirty": False},
            free_gb_provider=lambda: 15.0,
            confirm=lambda a: None,
        )
        out = tmp_path / "session-out"
        report = ls.run_local_session(session, out=out, ledger_path=ledger_path, player_label="pytest track-b gate")
        assert report["host_status"] == "closed"
        assert report["player_is_ai"] is True
        assert report["gateway"]["stop_reason"] == "model_call_limit"
        assert len(report["authorization_sha256"]) == 64 and len(report["provenance_sha256"]) == 64
        assert report["declared_artifact_identity"]["declared_weights_sha256"] == FAKE_WEIGHTS_SHA
        assert "verified_loaded_identity" not in report
        assert report["artifact_sha256_verification"]["sha256_verification_scope"] == "declared_in_authorization_only"
        assert report["server_reported_identity"]["probed_model_entry"]["id"] == model_id
        assert report["audit"]["transcript"]["valid"]
        assert session.ledger.state().spent == Decimal(0)
    finally:
        srv.server.shutdown()
        srv.server.server_close()


# --------------------------------------------------------------------------- OMEGA-C1 audit fixes (H1-H2, M1-M6, L1-L2)
MODEL_ID = "Qwen3-VL-8B-Instruct-Q4_K_M"
COMMIT = "f" * 40


def _auth_file(tmp_path, **overrides: Any):
    data = dict(ls.template(), approved_by="pytest", git_commit=COMMIT, engine_version="b4500", hf_revision=HF_REV,
                weights_sha256=FAKE_WEIGHTS_SHA, mmproj_sha256=FAKE_MMPROJ_SHA)
    data.update(overrides)
    _, cfg = ls.build_local_config(data)
    data["config_sha256"] = cfg.sha256()
    path = tmp_path / f"auth-{len(list(tmp_path.glob('auth-*.json')))}.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _open(tmp_path, monkeypatch, auth_path, *, confirm=lambda a: None, ledger_name="gate.jsonl", **kwargs: Any):
    def fake_probe(self: Any, timeout: float = 5.0) -> str:
        self.last_probed_model = {"id": self.authorization.model_id, "object": "model"}
        return self.authorization.model_id

    monkeypatch.setattr(loc_t, "LOCAL_VLM_PERMITTED", True)
    monkeypatch.setattr(loc_t.LoopbackLocalTransport, "probe_model_id", fake_probe)
    return ls.open_local_gate(authorization_path=auth_path, ledger_path=tmp_path / ledger_name,
                              state=lambda: {"commit": COMMIT, "dirty": False}, free_gb_provider=lambda: 16.0,
                              environ={}, confirm=confirm, **kwargs)


def test_h1_zero_caps_only_for_local_openai():
    ok = mg.GatewayConfig(provider_id="local-openai", model_id=MODEL_ID, pricing=ZERO_PRICING,
                          session_cap_usd="0", cumulative_cap_usd="0")
    assert ok.pricing.is_zero
    # The discriminating case: zero prices and $0/$0 caps on a cloud provider must still be refused.
    with pytest.raises(ValueError, match="spend caps must be positive"):
        mg.GatewayConfig(provider_id="anthropic", model_id="claude-haiku-5-5", pricing=ZERO_PRICING,
                         session_cap_usd="0", cumulative_cap_usd="0")
    with pytest.raises(ValueError, match="spend caps must be positive"):
        mg.GatewayConfig(provider_id="offline", model_id="x", pricing=ZERO_PRICING, session_cap_usd="0", cumulative_cap_usd="0")
    with pytest.raises(ValueError, match="spend caps must be positive"):
        mg.GatewayConfig(provider_id="local-openai", model_id=MODEL_ID, pricing=mg.ModelPricing("1", "1", source="t"),
                         session_cap_usd="0", cumulative_cap_usd="0")


def test_h2_m6_local_branch_requires_real_loopback_class_and_local_provider(tmp_path, monkeypatch):
    monkeypatch.setattr(loc_t, "LOCAL_VLM_PERMITTED", True)
    adapter = lp.OpenAICompatibleLocalAdapter(_prov())
    cfg = mg.GatewayConfig(provider_id="local-openai", model_id=MODEL_ID, pricing=ZERO_PRICING,
                           session_cap_usd="0", cumulative_cap_usd="0", adapter_settings=adapter.settings())
    ledger = sl.SpendLedger(tmp_path / "zero.jsonl", mode=sl.MODE_LOCAL_ZERO)

    class SpoofedLocal:
        is_offline = False
        is_local = True
        authorized_config_sha256 = cfg.sha256()

        def send(self, wire_request: dict[str, Any], timeout: float) -> Any:
            raise AssertionError("must never be called")

    # A self-declared is_local=True object falls to the live path, which stays shut while LIVE_CALLS_PERMITTED is False.
    with pytest.raises(mg.LiveCallsDisabled, match="live model calls are disabled"):
        mg.VisionGateway(cfg, adapter, SpoofedLocal(), ledger, session_id="spoof")  # type: ignore[arg-type]

    # A genuine loopback transport bound to a non-local provider is refused outright.
    cloud_cfg = mg.GatewayConfig(provider_id="anthropic", model_id=MODEL_ID, pricing=mg.ModelPricing("1", "5", source="t"),
                                 session_cap_usd="1", cumulative_cap_usd="1")
    loop = loc_t.LoopbackLocalTransport(loc_t.LocalAuthorization(config_sha256=cloud_cfg.sha256(), model_id=MODEL_ID,
                                                                  host="127.0.0.1", port=8080, max_model_calls=1))
    with pytest.raises(mg.LiveCallsDisabled, match="only the local-openai provider"):
        mg.VisionGateway(cloud_cfg, adapter, loop, sl.SpendLedger(tmp_path / "live.jsonl", mode=sl.MODE_LIVE), session_id="x")

    # A genuine loopback transport authorized for a different configuration is refused.
    other = loc_t.LoopbackLocalTransport(loc_t.LocalAuthorization(config_sha256="1" * 64, model_id=MODEL_ID,
                                                                   host="127.0.0.1", port=8080, max_model_calls=1))
    with pytest.raises(mg.LiveCallsDisabled, match="not authorized for this exact configuration"):
        mg.VisionGateway(cfg, adapter, other, ledger, session_id="y")

    # And the correct pairing is accepted (no request is sent by construction).
    good = loc_t.LoopbackLocalTransport(loc_t.LocalAuthorization(config_sha256=cfg.sha256(), model_id=MODEL_ID,
                                                                  host="127.0.0.1", port=8080, max_model_calls=1))
    assert mg.VisionGateway(cfg, adapter, good, ledger, session_id="z").is_model is True


def test_h2_mutation_targets_match_exactly_once():
    from pathlib import Path as _P
    source = _P(mg.__file__).read_text(encoding="utf-8")
    assert source.count('if not getattr(transport, "is_offline", False) and not LIVE_CALLS_PERMITTED:') == 1
    assert source.count('if getattr(transport, "authorized_config_sha256", None) != config.sha256():') == 1
    assert source.count("if ledger.mode != spend_ledger.MODE_LIVE:") == 1


def test_m5_hf_revision_must_be_a_commit_sha(tmp_path):
    for bad in ("main", "v1.0", "C" * 40, "c" * 39, "c" * 41):
        with pytest.raises(ValueError, match="hf_revision"):
            _prov(hf_revision=bad)
    bad_file = tmp_path / "bad_rev.json"
    data = json.loads(_auth_file(tmp_path).read_text(encoding="utf-8"))
    data["hf_revision"] = "main"
    bad_file.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(loc_t.LocalGateRefused, match="hf_revision"):
        ls.load_local_authorization(bad_file)


def test_l1_finish_reason_mapping_and_type_errors():
    adapter = lp.OpenAICompatibleLocalAdapter(_prov())
    call = {"id": "c1", "type": "function", "function": {"name": "observe", "arguments": "{}"}}

    def reply(finish: Any, calls: list[Any] | None) -> mp.TransportResponse:
        msg: dict[str, Any] = {"role": "assistant", "content": None}
        if calls is not None:
            msg["tool_calls"] = calls
        return mp.TransportResponse(200, {"model": MODEL_ID, "choices": [{"finish_reason": finish, "message": msg}],
                                          "usage": {"prompt_tokens": 5, "completion_tokens": 2}})

    assert adapter.parse_response(reply("stop", [call])).stop == "tool_use"
    assert adapter.parse_response(reply(None, [call])).stop == "tool_use"
    assert adapter.parse_response(reply("tool_calls", [call])).stop == "tool_use"
    assert adapter.parse_response(reply("stop", None)).stop == "end_turn"
    assert adapter.parse_response(reply("tool_calls", None)).stop == "other"
    assert adapter.parse_response(reply("length", [call])).stop == "max_tokens"
    assert adapter.parse_response(reply("weird", None)).stop == "other"
    for bad in (["stop"], {"r": 1}, 5, True):
        with pytest.raises(mp.ProviderProtocolError, match="finish_reason"):
            adapter.parse_response(reply(bad, [call]))


@pytest.mark.parametrize("name", ["ANTHROPIC_API_KEY", "OPENAI_API_KEY", "OPENAI_ORG_ID", "AZURE_OPENAI_API_KEY",
                                  "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "HF_TOKEN",
                                  "HUGGING_FACE_HUB_TOKEN", "GROQ_API_KEY", "MISTRAL_API_KEY", "XAI_API_KEY",
                                  "GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENROUTER_API_KEY",
                                  "GOOGLE_APPLICATION_CREDENTIALS", "HUGGINGFACEHUB_API_TOKEN"])
def test_l2_cloud_credentials_refuse_local_gate(tmp_path, monkeypatch, name):
    assert ls.ambient_cloud_credentials({name: "secret", "PATH": "/usr/bin"}) == [name]
    assert ls.ambient_cloud_credentials({name: "   "}) == []
    monkeypatch.setattr(loc_t, "LOCAL_VLM_PERMITTED", True)
    with pytest.raises(loc_t.LocalGateRefused, match="cloud credential") as info:
        ls.open_local_gate(authorization_path=_auth_file(tmp_path), ledger_path=tmp_path / "l.jsonl",
                           environ={name: "secret"}, confirm=lambda a: None)
    assert "secret" not in str(info.value)


def test_m3_confirm_is_mandatory(tmp_path, monkeypatch):
    auth_path = _auth_file(tmp_path)
    monkeypatch.setattr(loc_t, "LOCAL_VLM_PERMITTED", True)
    with pytest.raises(TypeError):
        ls.open_local_gate(authorization_path=auth_path, ledger_path=tmp_path / "l.jsonl", environ={})  # type: ignore[call-arg]
    with pytest.raises(loc_t.LocalGateRefused, match="confirmation callable"):
        _open(tmp_path, monkeypatch, auth_path, confirm=None)


def test_m1_artifact_hashes_verified_before_confirmation(tmp_path, monkeypatch):
    weights, mmproj = tmp_path / "model.gguf", tmp_path / "mmproj.gguf"
    weights.write_bytes(b"weights-bytes")
    mmproj.write_bytes(b"mmproj-bytes")
    auth_path = _auth_file(tmp_path, weights_sha256=hashlib.sha256(b"weights-bytes").hexdigest(),
                           mmproj_sha256=hashlib.sha256(b"mmproj-bytes").hexdigest())
    confirmed: list[str] = []

    def confirm(auth: Any) -> None:
        confirmed.append(auth.model_id)

    # Declared only: the report must not claim verification.
    session = _open(tmp_path, monkeypatch, auth_path, confirm=confirm)
    assert session.artifact_verification == {"sha256_verification_scope": "declared_in_authorization_only"}
    assert confirmed == [MODEL_ID]

    verified = _open(tmp_path, monkeypatch, auth_path, confirm=confirm, ledger_name="v.jsonl",
                     weights_path=weights, mmproj_path=mmproj)
    assert verified.artifact_verification["sha256_verification_scope"] == "verified_local_files"
    assert verified.artifact_verification["verified_weights_sha256"] == hashlib.sha256(b"weights-bytes").hexdigest()
    assert len(confirmed) == 2

    # llama.cpp pins mmproj, so verifying weights alone is refused; so are tampered or missing files. None confirms.
    for kwargs in ({"weights_path": weights}, {"weights_path": tmp_path / "missing.gguf", "mmproj_path": mmproj},
                   {"mmproj_path": mmproj}):
        with pytest.raises(loc_t.LocalGateRefused):
            _open(tmp_path, monkeypatch, auth_path, confirm=confirm, ledger_name="x.jsonl", **kwargs)
    weights.write_bytes(b"tampered")
    with pytest.raises(loc_t.LocalGateRefused, match="artifact verification failed"):
        _open(tmp_path, monkeypatch, auth_path, confirm=confirm, ledger_name="y.jsonl", weights_path=weights, mmproj_path=mmproj)
    assert len(confirmed) == 2


def test_m4_run_local_session_reverifies_replaced_sessions(tmp_path, monkeypatch):
    session = _open(tmp_path, monkeypatch, _auth_file(tmp_path))
    ledger_path = tmp_path / "gate.jsonl"
    ls._reverify_session(session, ledger_path)   # the untouched session passes
    auth = session.authorization
    prov = session.adapter.provenance
    other_cfg = dataclasses.replace(session.config, max_model_calls=session.config.max_model_calls + 1)
    swaps = {
        "adapter": dataclasses.replace(session, adapter=lp.OpenAICompatibleLocalAdapter(prov)),
        "ledger": dataclasses.replace(session, ledger=sl.SpendLedger(tmp_path / "other.jsonl", mode=sl.MODE_LOCAL_ZERO)),
        "transport": dataclasses.replace(session, transport=loc_t.LoopbackLocalTransport(loc_t.LocalAuthorization(
            config_sha256=auth.config_sha256, model_id=MODEL_ID, host="127.0.0.1", port=auth.port + 1,
            max_model_calls=auth.max_model_calls))),
        "config": dataclasses.replace(session, config=other_cfg),
        "authorization": dataclasses.replace(session, authorization=dataclasses.replace(auth, max_model_calls=2)),
    }
    for part, forged in swaps.items():
        assert forged._gate_token is session._gate_token   # replace() copies the sentinel, so it alone is not enough
        with pytest.raises(loc_t.LocalGateRefused, match="LocalSession"):
            ls.run_local_session(forged, out=tmp_path / f"out-{part}", ledger_path=ledger_path, player_label="x")
    with pytest.raises(loc_t.LocalGateRefused, match="ledger"):
        ls.run_local_session(session, out=tmp_path / "out-ledger-path", ledger_path=tmp_path / "other.jsonl", player_label="x")
    assert not any((tmp_path / f"out-{part}").exists() for part in swaps)


# --------------------------------------------------------------------------- OMEGA-C2 review findings (C2-1..C2-3)
def test_c2_1_reverify_binds_artifact_verification_and_probed_model(tmp_path, monkeypatch):
    weights, mmproj = tmp_path / "model.gguf", tmp_path / "mmproj.gguf"
    weights.write_bytes(b"weights-bytes")
    mmproj.write_bytes(b"mmproj-bytes")
    w_sha, m_sha = hashlib.sha256(b"weights-bytes").hexdigest(), hashlib.sha256(b"mmproj-bytes").hexdigest()
    auth_path = _auth_file(tmp_path, weights_sha256=w_sha, mmproj_sha256=m_sha)
    declared = _open(tmp_path, monkeypatch, auth_path)
    verified = _open(tmp_path, monkeypatch, auth_path, ledger_name="v.jsonl", weights_path=weights, mmproj_path=mmproj)
    declared_ledger, verified_ledger = tmp_path / "gate.jsonl", tmp_path / "v.jsonl"
    ls._reverify_session(declared, declared_ledger)   # both genuine sessions pass
    ls._reverify_session(verified, verified_ledger)
    scope_only = {"sha256_verification_scope": "verified_local_files"}
    full_claim = {"sha256_verification_scope": "verified_local_files", "verified_weights_sha256": w_sha,
                  "verified_mmproj_sha256": m_sha}
    forgeries = {
        # the reported forgery: a bare verified scope on a declared-only session
        "scope-only": (declared, declared_ledger, {"artifact_verification": scope_only}),
        # every digest consistent with the authorization, but the gate never hashed any file for this session
        "full-claim": (declared, declared_ledger, {"artifact_verification": full_claim}),
        "wrong-digest": (verified, verified_ledger, {"artifact_verification": dict(full_claim, verified_weights_sha256="0" * 64)}),
        "no-mmproj": (verified, verified_ledger, {"artifact_verification": {k: v for k, v in full_claim.items()
                                                                            if k != "verified_mmproj_sha256"}}),
        "downgrade": (verified, verified_ledger, {"artifact_verification": {"sha256_verification_scope":
                                                                           "declared_in_authorization_only"}}),
        "empty-verification": (declared, declared_ledger, {"artifact_verification": {}}),
        "other-model": (declared, declared_ledger, {"probed_model": {"id": "some-other-model", "object": "model"}}),
        "empty-probe": (declared, declared_ledger, {"probed_model": {}}),
        "extra-probe-field": (declared, declared_ledger, {"probed_model": {"id": MODEL_ID, "object": "model",
                                                                          "owned_by": "forged"}}),
    }
    for name, (base, ledger_path, change) in forgeries.items():
        forged = dataclasses.replace(base, **change)
        assert forged._gate_token is base._gate_token
        with pytest.raises(loc_t.LocalGateRefused, match="LocalSession (artifact_verification|probed_model)"):
            ls.run_local_session(forged, out=tmp_path / f"out-{name}", ledger_path=ledger_path, player_label="x")
        assert not (tmp_path / f"out-{name}").exists(), name


def test_c2_2_mmproj_path_without_pinned_mmproj_is_refused(tmp_path, monkeypatch):
    weights, mmproj = tmp_path / "model.safetensors", tmp_path / "mmproj.gguf"
    weights.write_bytes(b"mlx-weights")
    mmproj.write_bytes(b"unpinned-mmproj")
    # A non-llama.cpp stack may leave mmproj_sha256 empty, so the provenance pins no mmproj digest.
    auth_path = _auth_file(tmp_path, engine="mlx-vlm", quantization="4-bit", mmproj_sha256="",
                           weights_sha256=hashlib.sha256(b"mlx-weights").hexdigest())
    confirmed: list[str] = []
    ok = _open(tmp_path, monkeypatch, auth_path, confirm=lambda a: confirmed.append(a.model_id), weights_path=weights)
    assert ok.artifact_verification == {"sha256_verification_scope": "verified_local_files",
                                        "verified_weights_sha256": hashlib.sha256(b"mlx-weights").hexdigest()}
    ls._reverify_session(ok, tmp_path / "gate.jsonl")
    assert len(confirmed) == 1
    for kwargs in ({"weights_path": weights, "mmproj_path": mmproj}, {"mmproj_path": mmproj}):
        with pytest.raises(loc_t.LocalGateRefused, match="does not pin mmproj_sha256"):
            _open(tmp_path, monkeypatch, auth_path, confirm=lambda a: confirmed.append(a.model_id),
                  ledger_name="x.jsonl", **kwargs)
    assert len(confirmed) == 1   # refused before confirmation


def test_c2_3_new_credential_names_refuse_without_leaking_values(tmp_path, monkeypatch):
    env = {"GOOGLE_APPLICATION_CREDENTIALS": "/Users/someone/sa-key-7f3e.json",
           "HUGGINGFACEHUB_API_TOKEN": "hf_leakcheck_9Q2Z", "PATH": "/usr/bin"}
    assert ls.ambient_cloud_credentials(env) == ["GOOGLE_APPLICATION_CREDENTIALS", "HUGGINGFACEHUB_API_TOKEN"]
    monkeypatch.setattr(loc_t, "LOCAL_VLM_PERMITTED", True)
    with pytest.raises(loc_t.LocalGateRefused, match="cloud credential") as info:
        ls.open_local_gate(authorization_path=_auth_file(tmp_path), ledger_path=tmp_path / "l.jsonl",
                           environ=env, confirm=lambda a: None)
    message = str(info.value)
    assert "GOOGLE_APPLICATION_CREDENTIALS" in message and "HUGGINGFACEHUB_API_TOKEN" in message
    assert "sa-key-7f3e" not in message and "hf_leakcheck_9Q2Z" not in message
