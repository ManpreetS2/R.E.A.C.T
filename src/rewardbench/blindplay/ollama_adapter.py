"""Track B local-model adapter for Ollama on ``127.0.0.1`` (HOST SIDE; refuses everything while the gate is closed).

Implements the draft's technical-evaluation interface (``docs/BLIND_PLAY_TRACK_B_WINDOWS_OLLAMA_EVALUATION_DRAFT.md``):
the model sees screenshots and procedural counters, answers with one JSON object, and a strict validator maps that to
the existing P1 ``observe`` / ``act`` request (``track_b_schema``). It is separate from ``local_providers.py`` (the
OpenAI-compatible llama.cpp adapter) and shares no wire fields with it.

Gate (every check runs before any socket is opened, and again before every call):

1. ``local_transport.LOCAL_VLM_PERMITTED is True`` and ``model_gateway.LIVE_CALLS_PERMITTED is False``;
2. no proxy variables and no cloud credential variables in the environment;
3. an owner authorization file, exact fields, no placeholders, pinned to this module's frozen configuration hash;
4. a SEPARATE owner confirmation file bound to the authorization file's SHA-256, that configuration hash, a clean
   checkout at the authorized commit and the exact confirmation sentence.

Nothing here has ever contacted a model: tests use a fake HTTP server on loopback. Decoding options, one attempt per
decision, a 120 s total deadline and "context overflow is a failure" are frozen below; a decision never retries,
repairs, substitutes another action or advances the game on error.
"""

from __future__ import annotations

import base64
import hashlib
import http.client
import json
import re
import socket
import subprocess
import time
import weakref
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from rewardbench.blindplay import contract, local_session as ls, local_transport as lt, model_gateway, track_b_schema as tbs

SCHEMA_AUTHORIZATION = "react.blindplay.track-b-ollama-authorization.v1"
SCHEMA_CONFIRMATION = "react.blindplay.track-b-ollama-confirmation.v1"
HOST = "127.0.0.1"
CHAT_PATH, TAGS_PATH = "/api/chat", "/api/tags"
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
TIMEOUT_SECONDS = 120.0
MAX_SCREENSHOTS = 4
OMITTED_MARKER = "[earlier screenshot omitted]"
MAX_CALLS = 400
WALL_CAP_SECONDS = 7200.0
KEEP_ALIVE = "5m"

# Pins proposed by the draft (section 2). Changing one is a reviewed code change, never an authorization-file edit.
PINNED_MODEL = "qwen3.5:9b"
PINNED_MANIFEST_SHA256 = "6488c96fa5faab64bb65cbd30d4289e20e6130ef535a93ef9a49f42eda893ea7"
PINNED_MODEL_LAYER_SHA256 = "dec52a44569a2a25341c4e4d3fee25846eed4f6f0b936278e3a3c900bb99d37c"
PINNED_OLLAMA_VERSION = "0.40.24"

FROZEN_OPTIONS: dict[str, Any] = {
    "temperature": 0, "seed": 42, "num_ctx": 4096, "num_predict": 100,
    "top_p": 1, "top_k": 1, "presence_penalty": 0, "repeat_penalty": 1,
}

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
_REPOSITORY = Path(__file__).resolve().parents[3]
_GATE_TOKEN = object()
_GATE_RECORDS: "weakref.WeakKeyDictionary[Any, str]" = weakref.WeakKeyDictionary()

DISABLED_MESSAGE = (
    "the Track B Ollama adapter is disabled (local_transport.LOCAL_VLM_PERMITTED is False). Enabling it needs an "
    "owner-approved addendum, a reviewed commit, an authorization file and a separate owner confirmation file."
)


class OllamaGateRefused(lt.LocalGateRefused):
    """The gate refused before any request could run."""


# ---------------------------------------------------------------- frozen prompt layout and configuration
def system_prompt() -> str:
    """The neutral task text: the objective, the two tool descriptions and the key list. No hints, no labels."""
    tools = "\n".join(f"- {t['name']}: {t['description']}" for t in contract.V2.tools)
    return (f"{contract.OBJECTIVE}\n\nTools:\n{tools}\n\nKeys: {', '.join(contract.V2.keys)}\n"
            "Frames per act: 1 to 120.\n\n"
            'Reply with exactly one JSON object {"tool": "observe" or "act", "keys": [...], "frames": N}. '
            'For observe use "keys": [] and "frames": 1.')


def counters_text(observation: Mapping[str, Any]) -> str:
    """The only game information besides the screenshot: the procedural counters the P1 contract already exposes."""
    fields = sorted(contract.OBSERVATION_FIELDS - {"protocol", "image"})
    return json.dumps({k: observation[k] for k in fields}, sort_keys=True, separators=(",", ":"))


def layout_sha256() -> str:
    """Hash of every frozen prompt-construction constant (the prompt itself is hashed per call)."""
    parts = {"system": system_prompt(), "marker": OMITTED_MARKER, "max_screenshots": MAX_SCREENSHOTS,
             "user_turn": "counters_text + image", "assistant_turn": "previous raw response"}
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode("utf-8")).hexdigest()


def frozen_config(*, max_calls: int = MAX_CALLS, wall_cap_seconds: float = WALL_CAP_SECONDS, port: int = 11434) -> dict[str, Any]:
    return {"model": PINNED_MODEL, "manifest_sha256": PINNED_MANIFEST_SHA256, "model_layer_sha256": PINNED_MODEL_LAYER_SHA256,
            "ollama_version": PINNED_OLLAMA_VERSION, "host": HOST, "port": port, "options": FROZEN_OPTIONS, "think": False,
            "keep_alive": KEEP_ALIVE, "stream": False, "timeout_seconds": TIMEOUT_SECONDS, "attempts_per_decision": 1,
            "max_calls": max_calls, "wall_cap_seconds": wall_cap_seconds, "layout_sha256": layout_sha256(),
            "action_schema_sha256": tbs.ACTION_SCHEMA_SHA256, "observation_schema_sha256": tbs.OBSERVATION_SCHEMA_SHA256}


def config_sha256(**kwargs: Any) -> str:
    return hashlib.sha256(json.dumps(frozen_config(**kwargs), sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def confirmation_sentence(model: str, config_hash: str) -> str:
    return f"RUN LOCAL OLLAMA {model} @ {config_hash[:12]}"


# ---------------------------------------------------------------- owner files and the gate
@dataclass(frozen=True)
class OllamaAuthorization:
    schema: str
    approved_by: str
    git_commit: str
    config_sha256: str
    model: str
    manifest_sha256: str
    model_layer_sha256: str
    ollama_version: str
    host: str
    port: int
    max_calls: int
    wall_cap_seconds: float


def _read_exact(path: Path, fields: Sequence[str], what: str) -> tuple[dict[str, Any], bytes]:
    try:
        raw = Path(path).read_bytes()
        data = json.loads(raw)
    except (OSError, ValueError) as exc:
        raise OllamaGateRefused(f"cannot read the {what} file: {type(exc).__name__}") from None
    if not isinstance(data, dict) or set(data) != set(fields):
        raise OllamaGateRefused(f"the {what} file must have exactly the fields {sorted(fields)}")
    for key, value in data.items():
        if isinstance(value, str) and (not value.strip() or value.startswith("OWNER_")):
            raise OllamaGateRefused(f"{what} field {key} has not been filled in")
    return data, raw


def load_authorization(path: Path) -> tuple[OllamaAuthorization, str]:
    """Strictly parse the owner authorization file. Returns it with the SHA-256 of its bytes."""
    names = [f for f in OllamaAuthorization.__dataclass_fields__]
    data, raw = _read_exact(path, names, "authorization")
    if data["schema"] != SCHEMA_AUTHORIZATION:
        raise OllamaGateRefused("unknown authorization schema")
    for key, typ in (("port", int), ("max_calls", int)):
        if type(data[key]) is not typ:
            raise OllamaGateRefused(f"authorization field {key} has the wrong type")
    if type(data["wall_cap_seconds"]) not in (int, float) or isinstance(data["wall_cap_seconds"], bool):
        raise OllamaGateRefused("authorization field wall_cap_seconds has the wrong type")
    auth = OllamaAuthorization(**data)
    if not _COMMIT_RE.fullmatch(auth.git_commit) or not _SHA256_RE.fullmatch(auth.config_sha256):
        raise OllamaGateRefused("authorization git_commit or config_sha256 is malformed")
    if auth.host != HOST:
        raise OllamaGateRefused(f"authorization host must be exactly {HOST!r}")
    if not 1 <= auth.port <= 65535:
        raise OllamaGateRefused("authorization port is invalid")
    if not 1 <= auth.max_calls <= MAX_CALLS or not 0 < auth.wall_cap_seconds <= WALL_CAP_SECONDS:
        raise OllamaGateRefused("authorization budgets exceed the draft's technical-evaluation caps")
    pins = (auth.model, auth.manifest_sha256, auth.model_layer_sha256, auth.ollama_version)
    if pins != (PINNED_MODEL, PINNED_MANIFEST_SHA256, PINNED_MODEL_LAYER_SHA256, PINNED_OLLAMA_VERSION):
        raise OllamaGateRefused("authorization model or runtime pins differ from the frozen pins")
    expected = config_sha256(max_calls=auth.max_calls, wall_cap_seconds=float(auth.wall_cap_seconds), port=auth.port)
    if auth.config_sha256 != expected:
        raise OllamaGateRefused("authorization config_sha256 does not match the frozen configuration")
    return auth, hashlib.sha256(raw).hexdigest()


def load_confirmation(path: Path, auth: OllamaAuthorization, authorization_file_sha256: str) -> None:
    """The SEPARATE owner confirmation: bound to the authorization file's bytes, the configuration and the commit."""
    data, _ = _read_exact(path, ["schema", "authorization_sha256", "config_sha256", "git_commit", "sentence"], "confirmation")
    if data["schema"] != SCHEMA_CONFIRMATION:
        raise OllamaGateRefused("unknown confirmation schema")
    if data["authorization_sha256"] != authorization_file_sha256:
        raise OllamaGateRefused("confirmation is bound to a different authorization file")
    if data["config_sha256"] != auth.config_sha256 or data["git_commit"] != auth.git_commit:
        raise OllamaGateRefused("confirmation is bound to a different configuration or commit")
    if data["sentence"] != confirmation_sentence(auth.model, auth.config_sha256):
        raise OllamaGateRefused("confirmation sentence does not match")


def _git_state() -> dict[str, Any]:
    head = subprocess.check_output(["git", "-C", str(_REPOSITORY), "rev-parse", "HEAD"], text=True).strip()
    dirty = bool(subprocess.check_output(["git", "-C", str(_REPOSITORY), "status", "--porcelain"], text=True).strip())
    return {"commit": head, "dirty": dirty}


def _loopback_connection(host: str, port: int, timeout: float) -> http.client.HTTPConnection:
    if host != HOST:
        raise OllamaGateRefused(f"refusing host {host!r}; only {HOST} is allowed")
    return http.client.HTTPConnection(HOST, port, timeout=timeout)


ConnectionFactory = Callable[[str, int, float], http.client.HTTPConnection]


@dataclass(frozen=True, eq=False)   # identity-keyed: the gate record belongs to this exact object
class OllamaSession:
    authorization: OllamaAuthorization
    server_reported_identity: Mapping[str, Any]
    _gate_token: object = field(default=None, repr=False, compare=False)


def _require_open(environ: Mapping[str, str] | None) -> None:
    if lt.LOCAL_VLM_PERMITTED is not True:
        raise OllamaGateRefused(DISABLED_MESSAGE)
    if model_gateway.LIVE_CALLS_PERMITTED is not False:
        raise OllamaGateRefused("refusing: the live-call flag is not False; the Track B path never runs beside it")
    try:
        lt.reject_ambient_proxies(environ)
    except lt.LocalGateRefused as exc:
        raise OllamaGateRefused(str(exc)) from None
    import os
    clouds = ls.ambient_cloud_credentials(os.environ if environ is None else environ)
    if clouds:
        raise OllamaGateRefused(f"refusing while cloud credential variables are set: {clouds!r}")


def open_gate(authorization_path: Path, confirmation_path: Path, *, environ: Mapping[str, str] | None = None,
              git_state: Callable[[], Mapping[str, Any]] = _git_state,
              connection_factory: ConnectionFactory | None = None) -> OllamaSession:
    """Run every refusing check, then ask the loopback server who it is (``GET /api/tags``). The first socket is last."""
    _require_open(environ)
    auth, auth_sha = load_authorization(authorization_path)
    load_confirmation(confirmation_path, auth, auth_sha)
    state = git_state()
    if state.get("dirty") or state.get("commit") != auth.git_commit:
        raise OllamaGateRefused("the repository must be clean and at the exact authorized commit")
    factory = connection_factory or _loopback_connection
    identity = _probe_identity(auth, factory)
    session = OllamaSession(auth, identity, _gate_token=_GATE_TOKEN)
    _GATE_RECORDS[session] = auth.config_sha256
    return session


def _probe_identity(auth: OllamaAuthorization, factory: ConnectionFactory) -> dict[str, Any]:
    conn = factory(auth.host, auth.port, 5.0)
    try:
        conn.request("GET", TAGS_PATH, headers={"accept": "application/json"})
        resp = conn.getresponse()
        raw = resp.read(MAX_RESPONSE_BYTES + 1)
        status = resp.status
    except (OSError, http.client.HTTPException) as exc:
        raise OllamaGateRefused(f"identity probe failed: {type(exc).__name__}") from None
    finally:
        conn.close()
    if status != 200 or len(raw) > MAX_RESPONSE_BYTES:
        raise OllamaGateRefused(f"identity probe failed with status {status}")
    try:
        models = json.loads(raw).get("models")
    except (ValueError, AttributeError):
        raise OllamaGateRefused("identity probe returned malformed JSON") from None
    entry = next((m for m in models or [] if isinstance(m, dict) and m.get("name") == auth.model), None)
    if entry is None:
        raise OllamaGateRefused(f"model {auth.model!r} is not listed by the local server")
    if entry.get("digest") != auth.manifest_sha256:
        raise OllamaGateRefused("the server-reported manifest digest differs from the pinned digest")
    # A server-reported digest is not proof of the loaded bytes (draft section 2); the record says so.
    return {"name": entry["name"], "digest": entry["digest"], "verification_scope": "server_reported_only"}


# ---------------------------------------------------------------- one decision
@dataclass(frozen=True)
class Turn:
    """One observation the model has been shown, and (for earlier turns) what it answered."""
    observation: Mapping[str, Any]
    assistant_text: str | None = None


@dataclass(frozen=True)
class Decision:
    ok: bool
    action: tbs.ValidAction | None
    failure: str | None
    detail: str
    raw_response: str | None
    latency_seconds: float
    request_sha256: str | None
    prompt_eval_count: int | None = None
    eval_count: int | None = None
    done_reason: str | None = None

    @property
    def request(self) -> dict[str, Any] | None:
        """The P1 ``observe`` / ``act`` request this decision maps to, or None on any failure."""
        return self.action.to_p1_request() if self.ok and self.action else None


def build_messages(turns: Sequence[Turn]) -> list[dict[str, Any]]:
    """The frozen layout: system text; per turn a user message (counters + image) and the earlier assistant reply.

    Only the last ``MAX_SCREENSHOTS`` screenshots are sent; each earlier turn keeps its place as the text marker.
    Images are the independently validated PNG bytes, base64-encoded for the wire; a path is never sent.
    """
    if not turns:
        raise ValueError("at least one observation is required")
    messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt()}]
    cutoff = len(turns) - MAX_SCREENSHOTS
    for i, turn in enumerate(turns):
        if i < cutoff:
            messages.append({"role": "user", "content": OMITTED_MARKER})
        else:
            png = tbs.validate_observation(turn.observation)
            messages.append({"role": "user", "content": counters_text(turn.observation),
                             "images": [base64.b64encode(png).decode("ascii")]})
        if i < len(turns) - 1:
            messages.append({"role": "assistant", "content": turn.assistant_text or ""})
    return messages


def build_body(turns: Sequence[Turn]) -> dict[str, Any]:
    return {"model": PINNED_MODEL, "messages": build_messages(turns), "stream": False, "think": False,
            "format": tbs.ollama_format(), "keep_alive": KEEP_ALIVE, "options": dict(FROZEN_OPTIONS)}


class OllamaAdapter:
    def __init__(self, session: OllamaSession, *, connection_factory: ConnectionFactory | None = None,
                 environ: Mapping[str, str] | None = None, monotonic: Callable[[], float] = time.monotonic) -> None:
        self._environ = environ
        self._check(session)
        self.session = session
        self._connect = connection_factory or _loopback_connection
        self._monotonic = monotonic
        self._started = monotonic()
        self.calls = 0

    def _check(self, session: OllamaSession) -> None:
        _require_open(self._environ)
        if getattr(session, "_gate_token", None) is not _GATE_TOKEN or _GATE_RECORDS.get(session) != session.authorization.config_sha256:
            raise OllamaGateRefused("the session was not created by open_gate()")

    def decide(self, turns: Sequence[Turn]) -> Decision:
        """One attempt: one HTTP request, one response, strict validation. No retry, repair or fallback."""
        self._check(self.session)
        auth = self.session.authorization
        if self.calls >= auth.max_calls:
            raise OllamaGateRefused("the authorized number of model calls has been used")
        if self._monotonic() - self._started >= auth.wall_cap_seconds:
            raise OllamaGateRefused("the authorized wall-time cap was reached; the run is incomplete")
        body = json.dumps(build_body(turns), sort_keys=True, separators=(",", ":")).encode("utf-8")
        request_sha = hashlib.sha256(body).hexdigest()
        self.calls += 1
        t0 = self._monotonic()

        def fail(kind: str, detail: str, raw: str | None = None, **meta: Any) -> Decision:
            return Decision(False, None, kind, detail, raw, self._monotonic() - t0, request_sha, **meta)

        deadline = t0 + TIMEOUT_SECONDS
        try:
            conn = self._connect(auth.host, auth.port, TIMEOUT_SECONDS)
            try:
                conn.request("POST", CHAT_PATH, body=body, headers={"content-type": "application/json", "accept": "application/json"})
                resp = conn.getresponse()
                raw = self._read_with_deadline(resp, deadline)
                status = resp.status
            finally:
                conn.close()
        except (socket.timeout, TimeoutError):
            return fail(tbs.TIMEOUT, f"no complete response within {TIMEOUT_SECONDS:g} s")
        except (OSError, http.client.HTTPException) as exc:
            return fail(tbs.TRANSPORT, type(exc).__name__)
        if status != 200:
            return fail(tbs.TRANSPORT, f"HTTP status {status}", raw[:2000].decode("utf-8", "replace"))
        if len(raw) > MAX_RESPONSE_BYTES:
            return fail(tbs.TRANSPORT, "response larger than the cap")
        try:
            reply = json.loads(raw)
        except ValueError:
            return fail(tbs.TRANSPORT, "server reply is not JSON", raw[:2000].decode("utf-8", "replace"))
        if not isinstance(reply, dict) or reply.get("error"):
            return fail(tbs.TRANSPORT, "server reported an error", raw[:2000].decode("utf-8", "replace"))
        message = reply.get("message") if isinstance(reply.get("message"), dict) else {}
        text = message.get("content")
        meta = {"prompt_eval_count": reply.get("prompt_eval_count"), "eval_count": reply.get("eval_count"),
                "done_reason": reply.get("done_reason")}
        shown = text if isinstance(text, str) else None
        if message.get("refusal") or reply.get("done_reason") in ("refusal", "content_filter"):
            return fail(tbs.REFUSAL, "the model refused", shown, **meta)
        if message.get("thinking"):
            return fail(tbs.OPTION_NOT_HONORED, "think=false was not honored (a thinking trace was returned)", shown, **meta)
        prompt_n, eval_n = meta["prompt_eval_count"], meta["eval_count"]
        if not all(type(n) is int and n >= 0 for n in (prompt_n, eval_n)):
            return fail(tbs.TRANSPORT, "token counts missing, so truncation cannot be ruled out", shown, **meta)
        num_ctx = FROZEN_OPTIONS["num_ctx"]
        if prompt_n >= num_ctx or prompt_n + eval_n > num_ctx:
            return fail(tbs.CONTEXT_OVERFLOW, f"{prompt_n} prompt + {eval_n} generated tokens vs num_ctx {num_ctx}", shown, **meta)
        if reply.get("done_reason") == "length" or eval_n >= FROZEN_OPTIONS["num_predict"]:
            return fail(tbs.OUTPUT_TRUNCATED, "generation stopped at num_predict", shown, **meta)
        try:
            action = tbs.decode_action(text)
        except tbs.SchemaFailure as exc:
            return fail(exc.kind, exc.detail, shown, **meta)
        return Decision(True, action, None, "", text, self._monotonic() - t0, request_sha, **meta)

    def _read_with_deadline(self, resp: http.client.HTTPResponse, deadline: float) -> bytes:
        chunks: list[bytes] = []
        size = 0
        sock = getattr(getattr(resp, "fp", None), "raw", None)
        sock = getattr(sock, "_sock", None)
        while not resp.isclosed():
            remaining = deadline - self._monotonic()
            if remaining <= 0:
                raise TimeoutError("deadline")
            if sock is not None:
                sock.settimeout(remaining)
            chunk = resp.read1(65536)   # at most one socket read, so the deadline bounds the whole body
            if not chunk:
                return b"".join(chunks)
            chunks.append(chunk)
            size += len(chunk)
            if size > MAX_RESPONSE_BYTES:
                return b"".join(chunks)
        return b"".join(chunks)
