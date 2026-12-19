"""Track B Ollama adapter: the gate, the frozen request, one-attempt failure handling. A FAKE server on loopback only.

No model, GPU, download or paid API is involved anywhere in this file. Every test that opens the gate must first
monkeypatch ``LOCAL_VLM_PERMITTED`` to True for its own duration; the default is False and several tests prove that.
"""

from __future__ import annotations

import base64
import hashlib
import json
import socket
import struct
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from rewardbench.blindplay import contract, local_transport as lt, model_gateway, ollama_adapter as oa, track_b_schema as tbs

COMMIT = "a" * 40
NO_ENV: dict[str, str] = {}


def png(fill: int = 0, width: int = 1280, height: int = 720) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    row = b"\x00" + bytes([fill]) * (width * 3)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(row * height, 1)) + chunk(b"IEND", b""))


def obs(seq: int, fill: int | None = None) -> dict:
    return contract.observation(seq=seq, episode=0, episode_frame=seq * 20, episode_frame_budget=8000, max_episodes=1,
                                frames_advanced=20 if seq else 0, episode_ended=False, session_over=False,
                                image=contract.image_payload(png(seq if fill is None else fill), 1280, 720), version=contract.V2)


def reply(content, *, prompt=900, evals=20, done_reason="stop", **message):
    return {"model": oa.PINNED_MODEL, "message": {"role": "assistant", "content": content, **message}, "done": True,
            "done_reason": done_reason, "prompt_eval_count": prompt, "eval_count": evals}


GOOD = json.dumps({"tool": "act", "keys": ["ArrowUp"], "frames": 20})


class FakeOllama:
    """A scripted HTTP server on 127.0.0.1. ``script`` items: dict(status, body, delay, drip) consumed per POST."""

    def __init__(self, digest: str = oa.PINNED_MANIFEST_SHA256, models: list | None = None) -> None:
        self.posts: list[dict] = []
        self.gets: list[str] = []
        self.script: list[dict] = []
        outer = self
        tags = {"models": models if models is not None else [{"name": oa.PINNED_MODEL, "digest": digest}]}

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):  # noqa: D401
                pass

            def do_GET(self):
                outer.gets.append(self.path)
                body = json.dumps(tags).encode()
                self.send_response(200)
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                raw = self.rfile.read(int(self.headers["content-length"]))
                outer.posts.append({"path": self.path, "raw": raw, "body": json.loads(raw), "host": self.headers.get("host")})
                step = outer.script.pop(0) if outer.script else {"body": reply(GOOD)}
                time.sleep(step.get("delay", 0))
                body = step["body"] if isinstance(step["body"], bytes) else json.dumps(step["body"]).encode()
                self.send_response(step.get("status", 200))
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                try:
                    if step.get("drip"):
                        for i in range(0, len(body), max(1, len(body) // 4)):
                            self.wfile.write(body[i:i + max(1, len(body) // 4)])
                            self.wfile.flush()
                            time.sleep(step["drip"])
                    else:
                        self.wfile.write(body)
                except OSError:
                    pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def fake():
    server = FakeOllama()
    yield server
    server.close()


@pytest.fixture
def open_flag(monkeypatch):
    monkeypatch.setattr(lt, "LOCAL_VLM_PERMITTED", True)


def write_files(tmp_path: Path, port: int, *, max_calls: int = 400, wall: float = 7200.0, commit: str = COMMIT, **auth_over):
    cfg = oa.config_sha256(max_calls=max_calls, wall_cap_seconds=wall, port=port)
    auth = {"schema": oa.SCHEMA_AUTHORIZATION, "approved_by": "owner (test fixture)", "git_commit": commit, "config_sha256": cfg,
            "model": oa.PINNED_MODEL, "manifest_sha256": oa.PINNED_MANIFEST_SHA256, "model_layer_sha256": oa.PINNED_MODEL_LAYER_SHA256,
            "ollama_version": oa.PINNED_OLLAMA_VERSION, "host": "127.0.0.1", "port": port, "max_calls": max_calls,
            "wall_cap_seconds": wall, **auth_over}
    auth_path = tmp_path / "authorization.json"
    auth_path.write_text(json.dumps(auth), encoding="utf-8")
    confirm = {"schema": oa.SCHEMA_CONFIRMATION, "authorization_sha256": hashlib.sha256(auth_path.read_bytes()).hexdigest(),
               "config_sha256": auth["config_sha256"], "git_commit": commit,
               "sentence": oa.confirmation_sentence(oa.PINNED_MODEL, auth["config_sha256"])}
    confirm_path = tmp_path / "confirmation.json"
    confirm_path.write_text(json.dumps(confirm), encoding="utf-8")
    return auth_path, confirm_path, auth, confirm


def clean(commit: str = COMMIT):
    return lambda: {"commit": commit, "dirty": False}


def open_session(tmp_path, fake, **kw):
    a, c, *_ = write_files(tmp_path, fake.port, **kw)
    return oa.open_gate(a, c, environ=NO_ENV, git_state=clean())


@pytest.fixture
def adapter(tmp_path, fake, open_flag):
    return oa.OllamaAdapter(open_session(tmp_path, fake), environ=NO_ENV)


# ---------------------------------------------------------------- default state: closed, nothing runs
def test_the_flags_are_closed_in_the_repository():
    assert lt.LOCAL_VLM_PERMITTED is False and model_gateway.LIVE_CALLS_PERMITTED is False


def test_the_gate_refuses_while_the_flag_is_false_and_never_touches_the_network(tmp_path, fake):
    a, c, *_ = write_files(tmp_path, fake.port)
    with pytest.raises(oa.OllamaGateRefused, match="LOCAL_VLM_PERMITTED is False"):
        oa.open_gate(a, c, environ=NO_ENV, git_state=clean())
    assert fake.gets == [] and fake.posts == []


def test_a_forged_session_cannot_construct_an_adapter_even_with_the_flag_open(tmp_path, fake, open_flag):
    auth, _ = oa.load_authorization(write_files(tmp_path, fake.port)[0])
    forged = oa.OllamaSession(auth, {}, _gate_token=oa._GATE_TOKEN)           # the token alone is not enough
    with pytest.raises(oa.OllamaGateRefused, match="open_gate"):
        oa.OllamaAdapter(forged, environ=NO_ENV)
    with pytest.raises(oa.OllamaGateRefused):
        oa.OllamaAdapter(oa.OllamaSession(auth, {}), environ=NO_ENV)
    assert fake.posts == []


def test_closing_the_flag_after_the_gate_stops_the_next_call(adapter, fake, monkeypatch):
    monkeypatch.setattr(lt, "LOCAL_VLM_PERMITTED", False)
    with pytest.raises(oa.OllamaGateRefused, match="disabled"):
        adapter.decide([oa.Turn(obs(0))])
    assert fake.posts == []
    with pytest.raises(oa.OllamaGateRefused):
        oa.OllamaAdapter(adapter.session, environ=NO_ENV)


def test_nothing_in_the_module_runs_at_import_or_offers_a_cli():
    text = Path(oa.__file__).read_text(encoding="utf-8")
    assert "__main__" not in text and "argparse" not in text and "def main" not in text


# ---------------------------------------------------------------- the gate's refusals (flag open, all before any request)
@pytest.mark.parametrize("name,kwargs", [
    ("port-other", {}), ("model-other", {"model": "qwen3.5:27b"}), ("manifest-other", {"manifest_sha256": "1" * 64}),
    ("layer-other", {"model_layer_sha256": "2" * 64}), ("runtime-other", {"ollama_version": "0.40.25"}),
    ("host-localhost", {"host": "localhost"}), ("host-any", {"host": "0.0.0.0"}), ("host-lan", {"host": "192.168.1.10"}),
    ("host-ipv6", {"host": "::1"}), ("placeholder", {"approved_by": "OWNER_FILL"}), ("config-wrong", {"config_sha256": "3" * 64}),
    ("calls-over-cap", {"max_calls": 401}), ("calls-zero", {"max_calls": 0}), ("wall-over-cap", {"wall_cap_seconds": 7201}),
    ("port-string", {"port": "11434"}), ("commit-short", {"git_commit": "abc"}),
])
def test_authorization_refusals(tmp_path, fake, open_flag, name, kwargs):
    a, c, auth, _ = write_files(tmp_path, fake.port)
    auth = {**auth, **kwargs}
    if name == "port-other":
        auth["port"] = fake.port + 1
    a.write_text(json.dumps(auth), encoding="utf-8")
    with pytest.raises(oa.OllamaGateRefused):
        oa.open_gate(a, c, environ=NO_ENV, git_state=clean())
    assert fake.gets == [] and fake.posts == []


def test_authorization_must_have_exactly_the_expected_fields(tmp_path, fake, open_flag):
    a, c, auth, _ = write_files(tmp_path, fake.port)
    for broken in ({**auth, "extra": 1}, {k: v for k, v in auth.items() if k != "model"}):
        a.write_text(json.dumps(broken), encoding="utf-8")
        with pytest.raises(oa.OllamaGateRefused, match="exactly"):
            oa.open_gate(a, c, environ=NO_ENV, git_state=clean())
    a.write_text("not json", encoding="utf-8")
    with pytest.raises(oa.OllamaGateRefused):
        oa.open_gate(a, c, environ=NO_ENV, git_state=clean())
    with pytest.raises(oa.OllamaGateRefused):
        oa.open_gate(tmp_path / "missing.json", c, environ=NO_ENV, git_state=clean())
    assert fake.gets == []


@pytest.mark.parametrize("change", [
    {"authorization_sha256": "4" * 64}, {"config_sha256": "5" * 64}, {"git_commit": "b" * 40}, {"sentence": "RUN LOCAL OLLAMA"},
    {"sentence": "run local ollama qwen3.5:9b"}, {"schema": "react.blindplay.track-b-ollama-confirmation.v0"}, {"sentence": "OWNER_TYPE_HERE"},
])
def test_the_separate_confirmation_must_bind_the_authorization_configuration_and_commit(tmp_path, fake, open_flag, change):
    a, c, _, confirm = write_files(tmp_path, fake.port)
    c.write_text(json.dumps({**confirm, **change}), encoding="utf-8")
    with pytest.raises(oa.OllamaGateRefused):
        oa.open_gate(a, c, environ=NO_ENV, git_state=clean())
    assert fake.gets == []


def test_editing_the_authorization_after_confirmation_invalidates_it(tmp_path, fake, open_flag):
    a, c, auth, _ = write_files(tmp_path, fake.port)
    a.write_text(json.dumps({**auth, "approved_by": "someone else"}), encoding="utf-8")
    with pytest.raises(oa.OllamaGateRefused, match="different authorization file"):
        oa.open_gate(a, c, environ=NO_ENV, git_state=clean())


def test_a_missing_confirmation_file_refuses(tmp_path, fake, open_flag):
    a, *_ = write_files(tmp_path, fake.port)
    with pytest.raises(oa.OllamaGateRefused):
        oa.open_gate(a, tmp_path / "no-confirmation.json", environ=NO_ENV, git_state=clean())


@pytest.mark.parametrize("state", [{"commit": COMMIT, "dirty": True}, {"commit": "c" * 40, "dirty": False}])
def test_repository_must_be_clean_and_at_the_authorized_commit(tmp_path, fake, open_flag, state):
    a, c, *_ = write_files(tmp_path, fake.port)
    with pytest.raises(oa.OllamaGateRefused, match="clean"):
        oa.open_gate(a, c, environ=NO_ENV, git_state=lambda: state)
    assert fake.gets == []


@pytest.mark.parametrize("env", [{"HTTP_PROXY": "http://proxy:3128"}, {"https_proxy": "x"}, {"ALL_PROXY": "x"},
                                 {"ANTHROPIC_API_KEY": "sk-test"}, {"OPENAI_API_KEY": "x"}, {"HF_TOKEN": "x"}, {"AWS_SECRET_ACCESS_KEY": "x"}])
def test_proxies_and_cloud_credentials_in_the_environment_refuse(tmp_path, fake, open_flag, env):
    a, c, *_ = write_files(tmp_path, fake.port)
    with pytest.raises(oa.OllamaGateRefused):
        oa.open_gate(a, c, environ=env, git_state=clean())
    assert fake.gets == []


def test_the_live_call_flag_must_stay_false(tmp_path, fake, open_flag, monkeypatch):
    monkeypatch.setattr(model_gateway, "LIVE_CALLS_PERMITTED", True)
    a, c, *_ = write_files(tmp_path, fake.port)
    with pytest.raises(oa.OllamaGateRefused, match="live-call"):
        oa.open_gate(a, c, environ=NO_ENV, git_state=clean())


def test_the_server_must_report_the_pinned_digest_and_model(tmp_path, open_flag):
    for server in (FakeOllama(digest="9" * 64), FakeOllama(models=[]), FakeOllama(models=[{"name": "other:1b", "digest": oa.PINNED_MANIFEST_SHA256}])):
        try:
            a, c, *_ = write_files(tmp_path, server.port)
            with pytest.raises(oa.OllamaGateRefused):
                oa.open_gate(a, c, environ=NO_ENV, git_state=clean())
        finally:
            server.close()


def test_the_opened_session_records_that_the_identity_is_only_server_reported(tmp_path, fake, open_flag):
    session = open_session(tmp_path, fake)
    assert session.server_reported_identity == {"name": oa.PINNED_MODEL, "digest": oa.PINNED_MANIFEST_SHA256,
                                                "verification_scope": "server_reported_only"}
    assert fake.gets == ["/api/tags"] and fake.posts == []


# ---------------------------------------------------------------- the frozen request
def test_the_request_carries_exactly_the_frozen_configuration(adapter, fake):
    d = adapter.decide([oa.Turn(obs(1))])
    assert d.ok and d.request == {"tool": "act", "keys": ["ArrowUp"], "frames": 20}
    (post,) = fake.posts
    body = post["body"]
    assert post["path"] == "/api/chat" and post["host"] == f"127.0.0.1:{fake.port}"
    assert set(body) == {"model", "messages", "stream", "think", "format", "keep_alive", "options"}
    assert body["model"] == "qwen3.5:9b" and body["stream"] is False and body["think"] is False and body["keep_alive"] == "5m"
    assert body["options"] == {"temperature": 0, "seed": 42, "num_ctx": 4096, "num_predict": 100, "top_p": 1, "top_k": 1,
                               "presence_penalty": 0, "repeat_penalty": 1}
    assert all(type(v) is int for v in body["options"].values()), "explicit integers, never defaults"
    assert body["format"] == tbs.ollama_format()
    assert hashlib.sha256(post["raw"]).hexdigest() == d.request_sha256


def test_images_are_the_decoded_png_bytes_never_a_path(adapter, fake):
    turn = obs(2, fill=7)
    adapter.decide([oa.Turn(turn)])
    messages = fake.posts[0]["body"]["messages"]
    user = messages[1]
    (image,) = user["images"]
    assert base64.b64decode(image, validate=True) == png(7)
    assert hashlib.sha256(base64.b64decode(image)).hexdigest() == turn["image"]["sha256"]
    wire = fake.posts[0]["raw"].decode()
    assert ".png" not in wire.lower() and "file:" not in wire and "\\\\" not in wire and ":/" not in wire.replace("https://json-schema", "")


def test_the_prompt_is_neutral_counters_only_and_has_no_oracle_or_action_meanings(adapter, fake):
    turn = obs(1)
    adapter.decide([oa.Turn(turn)])
    system, user = fake.posts[0]["body"]["messages"]
    assert system == {"role": "system", "content": oa.system_prompt()}
    assert system["content"].startswith("Land the rocket.")
    assert json.loads(user["content"]) == {k: turn[k] for k in contract.OBSERVATION_FIELDS - {"protocol", "image"}}
    low = fake.posts[0]["raw"].decode().lower()
    for banned in ("oracle", "thrust", "gravity", "rotate", "fuel", "landing pad", "best action", "hint", "score"):
        assert banned not in low, banned


def test_the_last_four_screenshots_are_sent_in_order_with_the_omitted_marker_for_the_rest(adapter, fake):
    turns = [oa.Turn(obs(i), assistant_text=json.dumps({"tool": "act", "keys": [], "frames": i + 1})) for i in range(6)]
    adapter.decide(turns)
    messages = fake.posts[0]["body"]["messages"][1:]
    users = [m for m in messages if m["role"] == "user"]
    assert [m["content"] for m in users[:2]] == [oa.OMITTED_MARKER, oa.OMITTED_MARKER] and not any("images" in m for m in users[:2])
    sent = [base64.b64decode(m["images"][0]) for m in users[2:]]
    assert sent == [png(i) for i in (2, 3, 4, 5)], "order preserved, exactly the last four"
    assert sum("images" in m for m in messages) == 4
    assert [m["role"] for m in messages] == ["user", "assistant"] * 5 + ["user"]


def test_up_to_four_screenshots_have_no_marker(adapter, fake):
    adapter.decide([oa.Turn(obs(i), assistant_text="{}") for i in range(4)])
    assert oa.OMITTED_MARKER not in fake.posts[0]["raw"].decode()


def test_identical_inputs_give_an_identical_serialized_prompt(adapter, fake):
    a = adapter.decide([oa.Turn(obs(1))])
    b = adapter.decide([oa.Turn(obs(1))])
    assert a.request_sha256 == b.request_sha256 and fake.posts[0]["raw"] == fake.posts[1]["raw"]


def test_an_observation_with_a_bad_image_is_a_host_error_raised_before_any_request(adapter, fake):
    bad = obs(1)
    bad["image"]["sha256"] = "0" * 64
    with pytest.raises(tbs.SchemaFailure):
        adapter.decide([oa.Turn(bad)])
    assert fake.posts == [] and adapter.calls == 0


def test_every_socket_connects_only_to_127_0_0_1(adapter, fake, monkeypatch):
    peers = []
    real = socket.socket.connect
    monkeypatch.setattr(socket.socket, "connect", lambda self, addr: (peers.append(addr), real(self, addr))[1])
    adapter.decide([oa.Turn(obs(1))])
    assert peers and all(p[0] == "127.0.0.1" for p in peers)


def test_the_connection_factory_refuses_any_other_host():
    for host in ("localhost", "10.0.0.5", "0.0.0.0", "example.com", "::1"):
        with pytest.raises(oa.OllamaGateRefused):
            oa._loopback_connection(host, 11434, 1.0)


# ---------------------------------------------------------------- one attempt, no repair, every failure classified
@pytest.mark.parametrize("name,step,kind", [
    ("invalid-json", {"body": reply("move up please")}, tbs.INVALID_JSON),
    ("fenced", {"body": reply("```json\n" + GOOD + "\n```")}, tbs.INVALID_JSON),
    ("schema", {"body": reply('{"tool":"act","keys":["KeyS"],"frames":5}')}, tbs.SCHEMA),
    ("cross-field", {"body": reply('{"tool":"observe","keys":["ArrowUp"],"frames":1}')}, tbs.CROSS_FIELD),
    ("duplicate-member", {"body": reply('{"tool":"act","tool":"act","keys":[],"frames":1}')}, tbs.DUPLICATE_MEMBER),
    ("bool-frames", {"body": reply('{"tool":"act","keys":[],"frames":true}')}, tbs.SCHEMA),
    ("empty", {"body": reply("")}, tbs.EMPTY),
    ("refusal-field", {"body": reply("", refusal="I cannot help")}, tbs.REFUSAL),
    ("refusal-reason", {"body": reply(GOOD, done_reason="refusal")}, tbs.REFUSAL),
    ("thinking-returned", {"body": reply(GOOD, thinking="let me think")}, tbs.OPTION_NOT_HONORED),
    ("http-500", {"status": 500, "body": {"error": "boom"}}, tbs.TRANSPORT),
    ("http-404", {"status": 404, "body": b"not found"}, tbs.TRANSPORT),
    ("error-field", {"body": {"error": "model failed to load"}}, tbs.TRANSPORT),
    ("not-json-body", {"body": b"<html>proxy</html>"}, tbs.TRANSPORT),
    ("missing-counts", {"body": {"message": {"role": "assistant", "content": GOOD}, "done": True}}, tbs.TRANSPORT),
    ("string-counts", {"body": reply(GOOD, prompt="900")}, tbs.TRANSPORT),
    ("prompt-fills-context", {"body": reply(GOOD, prompt=4096)}, tbs.CONTEXT_OVERFLOW),
    ("prompt-plus-output-overflows", {"body": reply(GOOD, prompt=4090, evals=20)}, tbs.CONTEXT_OVERFLOW),
    ("length-stop", {"body": reply(GOOD, done_reason="length")}, tbs.OUTPUT_TRUNCATED),
    ("hit-num-predict", {"body": reply(GOOD, evals=100)}, tbs.OUTPUT_TRUNCATED),
])
def test_each_failure_is_classified_counted_and_never_retried(adapter, fake, name, step, kind):
    fake.script.append(step)
    d = adapter.decide([oa.Turn(obs(1))])
    assert not d.ok and d.failure == kind and d.request is None and d.action is None
    assert len(fake.posts) == 1, "exactly one attempt, no retry"
    assert adapter.calls == 1
    assert d.request_sha256 == hashlib.sha256(fake.posts[0]["raw"]).hexdigest()
    if name not in ("empty", "http-500", "not-json-body", "missing-counts", "error-field", "http-404") and d.raw_response is not None:
        assert d.raw_response in json.dumps(step["body"]) or d.raw_response == step["body"]["message"]["content"]


def test_the_raw_response_is_preserved_for_private_records(adapter, fake):
    fake.script.append({"body": reply("press the up arrow")})
    d = adapter.decide([oa.Turn(obs(1))])
    assert d.raw_response == "press the up arrow" and d.failure == tbs.INVALID_JSON


def test_a_success_after_a_failure_is_a_fresh_independent_call(adapter, fake):
    fake.script.append({"body": reply("nope")})
    first = adapter.decide([oa.Turn(obs(1))])
    second = adapter.decide([oa.Turn(obs(1))])
    assert not first.ok and second.ok and len(fake.posts) == 2 and adapter.calls == 2


def test_a_connection_error_is_a_transport_failure_without_a_second_attempt(tmp_path, fake, open_flag):
    adapter = oa.OllamaAdapter(open_session(tmp_path, fake), environ=NO_ENV)
    fake.close()
    d = adapter.decide([oa.Turn(obs(1))])
    assert not d.ok and d.failure == tbs.TRANSPORT and adapter.calls == 1


def test_the_per_call_timeout_is_a_failure_not_a_wait(adapter, fake, monkeypatch):
    assert oa.TIMEOUT_SECONDS == 120.0
    monkeypatch.setattr(oa, "TIMEOUT_SECONDS", 0.4)
    fake.script.append({"delay": 1.5, "body": reply(GOOD)})
    t0 = time.monotonic()
    d = adapter.decide([oa.Turn(obs(1))])
    assert not d.ok and d.failure == tbs.TIMEOUT and time.monotonic() - t0 < 1.4 and len(fake.posts) == 1


def test_the_timeout_bounds_the_whole_response_not_each_read(adapter, fake, monkeypatch):
    monkeypatch.setattr(oa, "TIMEOUT_SECONDS", 0.6)
    fake.script.append({"drip": 0.35, "body": reply(GOOD)})          # four pieces, 0.35 s apart: each read is fast, the total is not
    t0 = time.monotonic()
    d = adapter.decide([oa.Turn(obs(1))])
    assert not d.ok and d.failure == tbs.TIMEOUT and time.monotonic() - t0 < 1.3


def test_the_call_budget_is_enforced_before_a_request_is_sent(tmp_path, fake, open_flag):
    adapter = oa.OllamaAdapter(open_session(tmp_path, fake, max_calls=2), environ=NO_ENV)
    adapter.decide([oa.Turn(obs(1))])
    adapter.decide([oa.Turn(obs(1))])
    with pytest.raises(oa.OllamaGateRefused, match="number of model calls"):
        adapter.decide([oa.Turn(obs(1))])
    assert len(fake.posts) == 2


def test_the_wall_time_cap_stops_the_run_as_incomplete(tmp_path, fake, open_flag):
    now = [1000.0]
    adapter = oa.OllamaAdapter(open_session(tmp_path, fake, wall=60.0), environ=NO_ENV, monotonic=lambda: now[0])
    adapter.decide([oa.Turn(obs(1))])
    now[0] += 61
    with pytest.raises(oa.OllamaGateRefused, match="wall-time"):
        adapter.decide([oa.Turn(obs(1))])
    assert len(fake.posts) == 1


def test_observe_and_act_decisions_map_to_the_p1_requests(adapter, fake):
    fake.script += [{"body": reply('{"tool":"observe","keys":[],"frames":1}')}, {"body": reply('{"tool":"act","keys":[],"frames":120}')}]
    assert adapter.decide([oa.Turn(obs(1))]).request == {"tool": "observe"}
    assert adapter.decide([oa.Turn(obs(1))]).request == {"tool": "act", "keys": [], "frames": 120}


def test_the_frozen_configuration_hash_covers_options_schemas_layout_and_pins():
    base = oa.config_sha256()
    cfg = oa.frozen_config()
    assert cfg["options"] == oa.FROZEN_OPTIONS and cfg["action_schema_sha256"] == tbs.ACTION_SCHEMA_SHA256
    assert cfg["attempts_per_decision"] == 1 and cfg["timeout_seconds"] == 120.0 and cfg["max_calls"] == 400
    assert oa.config_sha256(max_calls=399) != base and oa.config_sha256(port=1) != base
    assert len(oa.layout_sha256()) == 64
