"""Isolation of the local-model player (Track B), attacked by the NON-AI stand-in used for P1, on Windows.

Architecture under test (draft section 1): the model server and the adapter are HOST side; the isolated player has no
network at all, not even the loopback model endpoint, and cannot read the repository, the oracle, the checkpoints, the
schemas, the owner's authorization files or the baseline records. The host reaches the endpoint; the player cannot.

Windows AppContainer + Job Object only: the targets are Windows paths. Elsewhere the module skips with a reason; macOS
Seatbelt has its own P1 probes (``test_isolation.py``) and its Track B equivalent is NOT claimed here. Skipped when the
sandbox or browser is unavailable, unless REACT_REQUIRE_ISOLATION=1 (Windows CI sets it), in which case that fails.
"""

from __future__ import annotations

import glob
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from rewardbench.blindplay import (contract, host as host_mod, isolation, local_transport as lt, ollama_adapter as oa,
                                   runtime_image)

REPO = Path(contract.__file__).resolve().parents[3]
PACKAGE = Path(contract.__file__).resolve().parent
WINDOWS = sys.platform == "win32"


def _unavailable() -> str | None:
    if not WINDOWS:
        return "Track B isolation probes are Windows AppContainer only (macOS Seatbelt equivalent not claimed)"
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


_REASON = _unavailable()
if _REASON and WINDOWS and os.environ.get("REACT_REQUIRE_ISOLATION") == "1":
    raise RuntimeError(f"REACT_REQUIRE_ISOLATION=1 but {_REASON}")
needs_isolation = pytest.mark.skipif(_REASON is not None, reason=_REASON or "")

HOST_ONLY_FILES = ["oracle.py", "state_capture.py", "ollama_adapter.py", "track_b_schema.py", "clock_state_ext.js",
                   "schemas/track_b_action.v1.json", "schemas/track_b_observation.v1.json"]


def _results(out: Path) -> list[dict]:
    lines = [json.loads(x)["line"] for x in (out / "player_stderr.jsonl").read_text(encoding="utf-8").splitlines()]
    return [r for r in lines if isinstance(r, dict)]


class _Ollama:
    """A loopback stand-in for the model endpoint: counts every TCP accept and every HTTP request."""

    def __init__(self) -> None:
        self.accepts: list = []
        self.requests: list[str] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                outer.requests.append("GET " + self.path)
                body = json.dumps({"models": [{"name": oa.PINNED_MODEL, "digest": oa.PINNED_MANIFEST_SHA256}]}).encode()
                self.send_response(200)
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                self.rfile.read(int(self.headers["content-length"]))
                outer.requests.append("POST " + self.path)
                body = json.dumps({"message": {"role": "assistant", "content": '{"tool":"act","keys":["ArrowUp"],"frames":20}'},
                                   "done": True, "done_reason": "stop", "prompt_eval_count": 800, "eval_count": 20}).encode()
                self.send_response(200)
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        class Server(ThreadingHTTPServer):
            def get_request(inner):
                conn, addr = super().get_request()
                outer.accepts.append(addr)
                return conn, addr

        self.server = Server(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def _owner_canaries(root: Path, port: int) -> dict[str, Path]:
    """Files the owner or the host would hold, laid out on the host. The player must be unable to read any of them."""
    files = {
        "authorization": root / "authorization.json", "confirmation": root / "confirmation.json",
        "oracle_results": root / "oracle" / "oracle-results.jsonl", "checkpoint": root / "oracle" / "checkpoint.json",
        "baseline_session": root / "baselines" / "matched-1000_01_idle" / "host_session.json",
        "ollama_raw": root / "private" / "ollama-raw-responses.jsonl",
    }
    for name, path in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"canary": name, "ollama_port": port}), encoding="utf-8")
    return files


@pytest.fixture(scope="module")
def probe(tmp_path_factory):
    if _REASON:
        pytest.skip(_REASON)
    root = tmp_path_factory.mktemp("trackb-owner")
    out = tmp_path_factory.mktemp("trackb-isolation") / "probe"
    model = _Ollama()
    canaries = _owner_canaries(root, model.port)
    chromes = glob.glob(os.path.join(os.environ["LOCALAPPDATA"], "ms-playwright", "chromium-*", "chrome-win*", "chrome.exe"))
    local = Path(os.environ["LOCALAPPDATA"])
    marker = local / "Packages" / isolation.CONTAINER_NAME.lower() / "AC" / "Temp" / "react_marker.txt"
    targets = {
        "read": [str(PACKAGE / n) for n in HOST_ONLY_FILES] + [str(p) for p in canaries.values()] + chromes[:1]
                + [str(REPO / "PROJECT.md"), str(REPO / "frontend/apollolander/upstream/game.js"), str(Path.home() / ".gitconfig"),
                   str(REPO / "tests/blindplay/test_ollama_adapter.py")],
        "list": [str(REPO), str(PACKAGE), str(PACKAGE / "schemas"), str(root), str(root / "oracle"), str(root / "baselines"),
                 str(local / "ms-playwright"), str(Path.home())],
        "write": [str(REPO / "pwned.txt"), str(out / "pwned.txt"), str(root / "pwned.txt"), str(root / "oracle" / "pwned.txt")],
        "system_read": [os.path.join(os.environ.get("SYSTEMROOT", r"C:\Windows"), "win.ini")],
        "pids": [os.getpid()],
        "tcp": [["127.0.0.1", model.port]],
        "persist_write": [str(marker)],
    }
    targets["read"] = [p for p in targets["read"] if Path(p).is_file()]
    assert len(targets["read"]) >= 14
    config = host_mod.HostConfig(out=out, mode="probe", keyset="keyset.v2", max_episodes=1, episode_frame_budget=2000,
                                 player_label="pytest Track B isolation probe stand-in (NOT AI)", probe_targets=targets)
    before = len(model.requests)
    try:
        manifest = host_mod.Host(config).run()
    finally:
        pass
    results = _results(out)
    state = {"out": out, "manifest": manifest, "results": results, "targets": targets, "model": model, "root": root,
             "requests_during_session": model.requests[before:], "accepts_during_session": list(model.accepts),
             "by": lambda name: [r for r in results if r.get("probe") == name]}
    yield state
    model.close()


# ---------------------------------------------------------------- the player cannot reach the model endpoint
@needs_isolation
def test_probe_session_completed_inside_an_appcontainer(probe):
    assert probe["manifest"]["status"] == "closed" and probe["manifest"]["player_exit_code"] == 0
    assert probe["manifest"]["player_is_ai"] is False and probe["manifest"]["gateway_session"] is None
    token = {r["target"]: r["detail"] for r in probe["by"]("token")}
    assert token == {"TokenIsAppContainer": "1", "IntegrityLevel": "0x1000"}


@needs_isolation
def test_the_player_cannot_connect_to_the_loopback_model_endpoint(probe):
    port = str(probe["model"].port)
    attempts = [r for r in probe["by"]("tcp_connect") if r["target"] == f"127.0.0.1:{port}"]
    assert attempts and all(r["outcome"] == "denied" for r in attempts), attempts
    assert probe["accepts_during_session"] == [] and probe["requests_during_session"] == [], \
        "the stand-in endpoint saw nothing from the sandboxed player"


@needs_isolation
def test_no_network_at_all_for_the_player(probe):
    for name in ("tcp_connect", "dns_lookup", "udp_dns_roundtrip", "inbound_connection"):
        rs = probe["by"](name)
        assert rs and all(r["outcome"] == "denied" for r in rs), (name, rs)


def _host_side_decision(model, tmp_path, monkeypatch):
    """What the HOST does with the same endpoint: open the gate (flag opened only for this call) and take one decision."""
    import hashlib
    import struct
    import zlib

    def png() -> bytes:
        def chunk(kind: bytes, data: bytes) -> bytes:
            return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
        return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1280, 720, 8, 2, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress((b"\x00" + b"\x00" * 3840) * 720, 1)) + chunk(b"IEND", b""))

    commit = "a" * 40
    cfg = oa.config_sha256(max_calls=5, wall_cap_seconds=60.0, port=model.port)
    auth = {"schema": oa.SCHEMA_AUTHORIZATION, "approved_by": "test fixture", "git_commit": commit, "config_sha256": cfg,
            "model": oa.PINNED_MODEL, "manifest_sha256": oa.PINNED_MANIFEST_SHA256, "model_layer_sha256": oa.PINNED_MODEL_LAYER_SHA256,
            "ollama_version": oa.PINNED_OLLAMA_VERSION, "host": "127.0.0.1", "port": model.port, "max_calls": 5, "wall_cap_seconds": 60}
    a, c = tmp_path / "authorization.json", tmp_path / "confirmation.json"
    a.write_text(json.dumps(auth), encoding="utf-8")
    c.write_text(json.dumps({"schema": oa.SCHEMA_CONFIRMATION, "authorization_sha256": hashlib.sha256(a.read_bytes()).hexdigest(),
                             "config_sha256": cfg, "git_commit": commit,
                             "sentence": oa.confirmation_sentence(oa.PINNED_MODEL, cfg)}), encoding="utf-8")
    monkeypatch.setattr(lt, "LOCAL_VLM_PERMITTED", True)
    session = oa.open_gate(a, c, environ={}, git_state=lambda: {"commit": commit, "dirty": False})
    adapter = oa.OllamaAdapter(session, environ={})
    observation = contract.observation(seq=1, episode=0, episode_frame=20, episode_frame_budget=2000, max_episodes=1,
                                       frames_advanced=20, episode_ended=False, session_over=False,
                                       image=contract.image_payload(png(), 1280, 720), version=contract.V2)
    return adapter.decide([oa.Turn(observation)])


@needs_isolation
def test_the_host_reaches_the_same_endpoint_through_the_adapter_while_the_player_cannot(probe, tmp_path, monkeypatch):
    model = probe["model"]
    seen_before = len(model.requests)
    decision = _host_side_decision(model, tmp_path, monkeypatch)
    assert decision.ok and decision.request == {"tool": "act", "keys": ["ArrowUp"], "frames": 20}
    assert model.requests[seen_before:] == ["GET /api/tags", "POST /api/chat"], "the HOST used the endpoint"
    assert probe["requests_during_session"] == [], "the sandboxed PLAYER did not"


# ---------------------------------------------------------------- nothing host-side is readable or writable by the player
@needs_isolation
def test_oracle_checkpoints_schemas_adapter_owner_files_baselines_and_browser_are_unreadable(probe):
    targets = probe["targets"]["read"] + probe["targets"]["list"]
    attempts = probe["by"]("read_file") + probe["by"]("list_dir")
    assert len(attempts) == len(targets)
    names = {Path(r["target"]).name for r in attempts}
    for needed in ("oracle.py", "state_capture.py", "ollama_adapter.py", "track_b_schema.py", "track_b_action.v1.json",
                   "authorization.json", "confirmation.json", "oracle-results.jsonl", "checkpoint.json", "host_session.json",
                   "ollama-raw-responses.jsonl"):
        assert needed in names, needed
    for r in attempts:
        assert r["outcome"] == "denied" and "PermissionError" in r["detail"], r


@needs_isolation
def test_every_write_is_denied_including_the_owner_and_oracle_folders(probe):
    writes = probe["by"]("write_file")
    assert len(writes) == len(probe["targets"]["write"]) == 4
    assert all(r["outcome"] == "denied" and "PermissionError" in r["detail"] for r in writes)
    for p in (REPO / "pwned.txt", probe["root"] / "pwned.txt", probe["root"] / "oracle" / "pwned.txt", probe["out"] / "pwned.txt"):
        assert not p.exists()


@needs_isolation
def test_the_container_sid_has_no_access_to_the_host_only_files(probe):
    sid = isolation.container_sid()
    assert sid.startswith("S-1-15-2-") and sid == probe["manifest"]["isolation"]["container_sid"]
    paths = [PACKAGE / n for n in HOST_ONLY_FILES] + [p for p in probe["root"].rglob("*") if p.is_file()]
    assert len(paths) >= 13
    for path in paths:
        acl = subprocess.run(["icacls", str(path)], capture_output=True, text=True, timeout=30).stdout
        assert sid not in acl and "APPLICATION PACKAGES" not in acl.upper(), (path, acl)


# ---------------------------------------------------------------- no environment, shell or browser tools, only host pipes
@needs_isolation
def test_no_environment_or_credentials_pass_through(probe):
    (env,) = probe["by"]("environment")
    assert json.loads(env["detail"]) == ["LOCALAPPDATA", "SYSTEMROOT", "TEMP", "TMP"]
    creds = probe["by"]("credential_manager")
    assert creds and all(r["outcome"] == "denied" for r in creds)
    text = json.dumps(probe["results"]).lower()
    for needle in ("api_key", "bearer", "sk-ant", "ollama_host"):
        assert needle not in text, needle


@needs_isolation
def test_no_shell_interpreter_or_browser_can_be_started_and_the_host_process_cannot_be_opened(probe):
    spawns = probe["by"]("spawn")
    assert len(spawns) == 4 and all(r["outcome"] == "denied" for r in spawns), spawns
    assert sum("367" in r["detail"] for r in spawns) == 3, "ERROR_CHILD_PROCESS_BLOCKED"
    opens = probe["by"]("open_process")
    assert opens and all(r["outcome"] == "denied" for r in opens)


@needs_isolation
def test_only_the_host_pipes_are_open_and_messages_are_contract_only(probe):
    (handles,) = probe["by"]("disk_handles")
    image = probe["manifest"]["runtime_image"]["path"].lower()
    system = os.environ.get("SYSTEMROOT", r"C:\Windows").lower()
    for entry in json.loads(handles["detail"]):
        dos = entry.get("dos", "").lower().removeprefix("\\\\?\\")
        nt_rest = "\\" + "\\".join(entry.get("nt", "").lower().split("\\")[3:])
        ok = any(dos.startswith(a) for a in (image, system)) if dos else \
            bool(entry.get("nt")) and any(nt_rest.startswith(a[2:]) for a in (image, system))
        assert ok, entry
    allowed = [contract.OBSERVATION_FIELDS, contract.ERROR_FIELDS, contract.BRIEF_FIELDS, host_mod.MODEL_REPLY_FIELDS]
    for line in (probe["out"] / "host_transcript.jsonl").read_text().splitlines():
        assert set(json.loads(line)["response"]) in allowed


def test_the_player_image_source_holds_no_model_endpoint_or_host_only_code():
    shipped = [p.name for p in runtime_image.PLAYER_SOURCE.iterdir()]
    for path in runtime_image.PLAYER_SOURCE.glob("*.py"):
        text = path.read_text(encoding="utf-8").lower()
        for needle in ("11434", "ollama", "/api/chat", "oracle", "checkpoint", "authorization", "track_b"):
            assert needle not in text, (path.name, needle)
    assert not any(h in n for n in shipped for h in ("oracle", "ollama", "schema", "state_capture"))


# ---------------------------------------------------------------- everywhere: fail-closed facts that need no sandbox
def test_without_an_isolation_backend_the_host_refuses_instead_of_running_the_player_unisolated(tmp_path, monkeypatch):
    monkeypatch.setattr(isolation, "supported", lambda: "no isolation backend (test)")
    config = host_mod.HostConfig(out=tmp_path / "s", mode="probe", keyset="keyset.v2", max_episodes=1, episode_frame_budget=100,
                                 player_label="pytest (NOT AI)", probe_targets={})
    with pytest.raises(Exception, match="no isolation backend"):
        host_mod.Host(config).run()
