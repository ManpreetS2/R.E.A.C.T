"""Local Track B CLI & fail-closed session launcher (``template`` / ``run``).

Refuses all inference while ``local_transport.LOCAL_VLM_PERMITTED is False``. Never touches ``live_session.py`` or
the accepted Anthropic P1 v1 path.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Callable, Mapping, TextIO

from rewardbench.blindplay import (
    contract,
    host as host_mod,
    local_providers as lp,
    local_transport as lt,
    model_gateway,
    model_providers as providers,
    offline_demo,
    spend_ledger,
)

LOCAL_AUTHORIZATION_SCHEMA = "react.blindplay.track-b-local-authorization.v1"
_PLACEHOLDER = "OWNER_"
_REPOSITORY = Path(__file__).resolve().parents[3]
_GATE_TOKEN = object()
_COMMIT_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_CLOUD_CREDENTIAL_VARS = frozenset({
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "OPENAI_API_KEY",
    "OPENAI_ADMIN_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "OPENROUTER_API_KEY",
})

# PROVISIONAL Track B smoke-test template (NOT approved, NOT executed).
LOCAL_SMOKE_CANDIDATE: dict[str, Any] = {
    "provider_id": "local-openai",
    "model_id": "Qwen3-VL-8B-Instruct-Q4_K_M",
    "engine": "llama.cpp",
    "engine_version": "OWNER_FILL_ENGINE_VERSION",
    "hf_repo": "unsloth/Qwen3-VL-8B-Instruct-GGUF",
    "hf_revision": "OWNER_FILL_HF_REVISION",
    "quantization": "Q4_K_M",
    "weights_sha256": "OWNER_FILL_64_HEX_GGUF_SHA256",
    "mmproj_sha256": "OWNER_FILL_64_HEX_MMPROJ_SHA256",
    "context_tokens": 16384,
    "temperature": "0.0",
    "top_p": "1.0",
    "seed": 0,
    "host_chip": "Apple M4",
    "host_os": "macOS",
    "host_ram_gb": 24,
    "host": "127.0.0.1",
    "port": 8080,
    "required_free_gb": 10,
    "keyset": contract.V2.keyset,
    "max_episodes": 1,
    "max_model_calls": 30,
}


@dataclass(frozen=True)
class LocalTrackBAuthorization:
    """Owner-filled Track B authorization file bound to exact local model weights, git commit, and config hash."""

    schema: str
    approved_by: str
    git_commit: str
    config_sha256: str
    provider_id: str
    model_id: str
    engine: str
    engine_version: str
    hf_repo: str
    hf_revision: str
    quantization: str
    weights_sha256: str
    mmproj_sha256: str
    context_tokens: int
    temperature: str
    top_p: str
    seed: int
    host_chip: str
    host_os: str
    host_ram_gb: int
    host: str
    port: int
    required_free_gb: int
    keyset: str
    max_episodes: int
    max_model_calls: int


@dataclass(frozen=True)
class LocalSession:
    authorization: LocalTrackBAuthorization
    config: model_gateway.GatewayConfig
    adapter: lp.OpenAICompatibleLocalAdapter
    transport: lt.LoopbackLocalTransport
    ledger: spend_ledger.SpendLedger
    probed_model: Mapping[str, Any] = field(default_factory=dict)
    _gate_token: object = field(default=None, repr=False, compare=False)


def _git_state() -> dict[str, Any]:
    commit = subprocess.check_output(["git", "-C", str(_REPOSITORY), "rev-parse", "HEAD"], text=True).strip()
    dirty = bool(subprocess.check_output(["git", "-C", str(_REPOSITORY), "status", "--porcelain"], text=True).strip())
    return {"commit": commit, "dirty": dirty}


def build_local_config(raw: Mapping[str, Any]) -> tuple[lp.LocalProvenance, model_gateway.GatewayConfig]:
    prov = lp.LocalProvenance(
        engine=raw["engine"],
        engine_version=raw["engine_version"],
        hf_repo=raw["hf_repo"],
        hf_revision=raw["hf_revision"],
        quantization=raw["quantization"],
        weights_sha256=raw["weights_sha256"],
        mmproj_sha256=raw["mmproj_sha256"] or None,
        context_tokens=int(raw["context_tokens"]),
        temperature=raw["temperature"],
        top_p=raw["top_p"],
        seed=int(raw["seed"]),
        host_chip=raw["host_chip"],
        host_os=raw["host_os"],
        host_ram_gb=int(raw["host_ram_gb"]),
    )
    adapter = lp.OpenAICompatibleLocalAdapter(prov, expected_model_id=raw["model_id"])
    config = model_gateway.GatewayConfig(
        provider_id="local-openai",
        model_id=raw["model_id"],
        pricing=model_gateway.ModelPricing("0", "0", source="local-inference-0-usd"),
        session_cap_usd="0",
        cumulative_cap_usd="0",
        keyset=raw["keyset"],
        max_episodes=int(raw["max_episodes"]),
        max_model_calls=int(raw["max_model_calls"]),
        adapter_settings=adapter.settings(),
    )
    return prov, config


def load_local_authorization(path: Path) -> LocalTrackBAuthorization:
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise lt.LocalGateRefused(f"cannot read local authorization file: {type(exc).__name__}") from None
    except ValueError:
        raise lt.LocalGateRefused("local authorization file is not valid JSON") from None
    expected = {f.name for f in fields(LocalTrackBAuthorization)}
    if not isinstance(raw, dict) or set(raw) != expected:
        raise lt.LocalGateRefused("local authorization file must have exactly the template's fields")
    if raw["schema"] != LOCAL_AUTHORIZATION_SCHEMA:
        raise lt.LocalGateRefused("unknown local authorization schema")
    for f in fields(LocalTrackBAuthorization):
        wanted = int if f.type == "int" else str
        if type(raw[f.name]) is not wanted:
            raise lt.LocalGateRefused(f"local authorization field {f.name} has the wrong type")
        if wanted is str and (_PLACEHOLDER in raw[f.name] or not raw[f.name].strip()):
            if f.name == "mmproj_sha256" and raw["engine"] != "llama.cpp":
                continue
            raise lt.LocalGateRefused(f"local authorization field {f.name} has not been filled in")
    auth = LocalTrackBAuthorization(**raw)
    if auth.provider_id != "local-openai":
        raise lt.LocalGateRefused(f"local provider_id must be 'local-openai', got {auth.provider_id!r}")
    if auth.keyset != contract.V2.keyset:
        raise lt.LocalGateRefused(f"local authorization keyset must be {contract.V2.keyset!r}")
    if not _COMMIT_SHA_RE.fullmatch(auth.git_commit):
        raise lt.LocalGateRefused("local authorization git_commit must be a 40-hex lowercase SHA")
    return auth


def template() -> dict[str, Any]:
    return {
        "schema": LOCAL_AUTHORIZATION_SCHEMA,
        "approved_by": "OWNER_FILL_NAME",
        "git_commit": "OWNER_FILL_COMMIT_SHA",
        "config_sha256": "OWNER_FILL_COMPUTED_AFTER_FILLING",
        **LOCAL_SMOKE_CANDIDATE,
    }


def confirmation_sentence(auth: LocalTrackBAuthorization) -> str:
    return f"RUN LOCAL $0 {auth.model_id} @ {auth.weights_sha256[:12]}"


def require_human(auth: LocalTrackBAuthorization, *, stdin: TextIO = sys.stdin, stderr: TextIO = sys.stderr) -> None:
    if not stdin.isatty():
        raise lt.LocalGateRefused("local session confirmation requires a real terminal")
    sentence = confirmation_sentence(auth)
    stderr.write(f"Confirm local $0 run by typing verbatim:\n  {sentence}\n> ")
    stderr.flush()
    if stdin.readline().rstrip("\r\n") != sentence:
        raise lt.LocalGateRefused("local session confirmation mismatch")


def open_local_gate(
    *,
    authorization_path: Path,
    ledger_path: Path,
    connection_factory: Any = None,
    state: Callable[[], Mapping[str, Any]] | None = None,
    free_gb_provider: Callable[[], float] | None = None,
    environ: Mapping[str, str] | None = None,
    confirm: Callable[[LocalTrackBAuthorization], None] | None = None,
) -> LocalSession:
    if lt.LOCAL_VLM_PERMITTED is not True:
        raise lt.LocalGateRefused(lt.DISABLED_MESSAGE)
    env = os.environ if environ is None else environ
    lt.reject_ambient_proxies(env)
    cloud_vars = sorted(
        k
        for k in env
        if (k.startswith("ANTHROPIC_") or k in _CLOUD_CREDENTIAL_VARS) and str(env.get(k, "")).strip()
    )
    if cloud_vars:
        raise lt.LocalGateRefused(f"refusing Track B local session while cloud credential vars are set: {cloud_vars!r}")
    auth = load_local_authorization(authorization_path)
    prov, config = build_local_config({f.name: getattr(auth, f.name) for f in fields(LocalTrackBAuthorization)})
    if auth.config_sha256 != config.sha256():
        raise lt.LocalGateRefused("local authorization config_sha256 does not match settings")
    repo_state = (state or _git_state)()
    if repo_state["dirty"] is not False or repo_state["commit"] != auth.git_commit:
        raise lt.LocalGateRefused("repository must be clean and at the exact authorized git_commit")
    lt.check_local_memory_budget(required_free_gb=float(auth.required_free_gb), free_gb_provider=free_gb_provider)
    if confirm is not None:
        # Human terminal confirmation runs BEFORE any loopback socket/HTTP probe executes.
        confirm(auth)

    transport = lt.LoopbackLocalTransport(
        lt.LocalAuthorization(
            config_sha256=config.sha256(),
            model_id=auth.model_id,
            host=auth.host,
            port=auth.port,
            max_model_calls=auth.max_model_calls,
            keyset=auth.keyset,
        ),
        connection_factory=connection_factory,
    )
    transport.probe_model_id()
    ledger = spend_ledger.SpendLedger(ledger_path, mode=spend_ledger.MODE_LOCAL_ZERO)
    return LocalSession(
        authorization=auth,
        config=config,
        adapter=lp.OpenAICompatibleLocalAdapter(prov, expected_model_id=auth.model_id),
        transport=transport,
        ledger=ledger,
        probed_model=dict(transport.last_probed_model or {}),
        _gate_token=_GATE_TOKEN,
    )


def run_local_session(session: LocalSession, *, out: Path, ledger_path: Path, player_label: str) -> dict[str, Any]:
    """Run one Track B local VLM session through the isolated host (`$0`)."""
    if lt.LOCAL_VLM_PERMITTED is not True:
        raise lt.LocalGateRefused(lt.DISABLED_MESSAGE)
    if getattr(session, "_gate_token", None) is not _GATE_TOKEN:
        raise lt.LocalGateRefused("LocalSession must be created via open_local_gate()")
    config = session.config
    gateway = model_gateway.VisionGateway(
        config,
        session.adapter,
        session.transport,
        session.ledger,
        session_id=Path(out).name,
    )
    manifest = host_mod.Host(
        host_mod.HostConfig(
            out=Path(out),
            mode="model",
            keyset=config.keyset,
            max_episodes=config.max_episodes,
            episode_frame_budget=config.episode_frame_budget,
            max_wall_seconds=config.max_wall_seconds,
            max_requests=config.max_game_requests,
            player_label=player_label,
        ),
        gateway=gateway,
    ).run()
    provenance_sha256 = hashlib.sha256(
        json.dumps(session.adapter.settings(), sort_keys=True).encode("utf-8")
    ).hexdigest()
    authorization_sha256 = hashlib.sha256(
        json.dumps(asdict(session.authorization), sort_keys=True).encode("utf-8")
    ).hexdigest()
    return {
        "host_status": manifest["status"],
        "gateway": manifest["gateway_session"],
        "player_is_ai": manifest["player_is_ai"],
        "authorization_sha256": authorization_sha256,
        "provenance_sha256": provenance_sha256,
        "declared_artifact_identity": {
            "engine": session.authorization.engine,
            "engine_version": session.authorization.engine_version,
            "hf_repo": session.authorization.hf_repo,
            "hf_revision": session.authorization.hf_revision,
            "quantization": session.authorization.quantization,
            "declared_weights_sha256": session.authorization.weights_sha256,
            "declared_mmproj_sha256": session.authorization.mmproj_sha256,
        },
        "verified_loaded_identity": {
            "probe_endpoint": lt.MODELS_PATH,
            "probed_model_entry": dict(session.probed_model),
            "model_id_matched": session.authorization.model_id,
            "sha256_verification_scope": "declared_in_authorization_only",
        },
        "audit": offline_demo.audit_session(Path(out), Path(ledger_path)),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rewardbench.blindplay.local_session", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("template", help="print provisional Track B local authorization template; approves nothing")
    run = commands.add_parser("run", help="refuses while LOCAL_VLM_PERMITTED is False")
    run.add_argument("--authorization", type=Path, required=True)
    run.add_argument("--ledger", type=Path, required=True)
    run.add_argument("--out", type=Path, required=True, help="new, empty directory")
    args = parser.parse_args(argv)
    if args.command == "template":
        print(json.dumps(template(), indent=2))
        return 0
    try:
        session = open_local_gate(
            authorization_path=args.authorization,
            ledger_path=args.ledger,
            confirm=require_human,
        )
        report = run_local_session(
            session,
            out=args.out,
            ledger_path=args.ledger,
            player_label=f"track-b-local:{session.authorization.model_id}",
        )
    except (
        lt.LocalGateRefused,
        model_gateway.LiveCallsDisabled,
        providers.ProviderProtocolError,
        providers.TransportTimeout,
        spend_ledger.LedgerCorrupt,
        ValueError,
        KeyError,
        TypeError,
        OSError,
        subprocess.SubprocessError,
    ) as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
