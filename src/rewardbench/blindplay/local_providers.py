"""Segregated Track B local OpenAI-compatible VLM adapter (host-side only).

OFFLINE-VERIFIED FEASIBILITY ADAPTER. Do not weaken ``model_providers.AnthropicMessagesAdapter`` or the accepted P1 v1
protocol (``docs/BLIND_PLAY_PROTOCOL_V1_CANDIDATE.md``). Any real local VLM study requires its own Track B addendum
and explicit owner authorization.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Mapping

from rewardbench.blindplay import model_providers as providers

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_HF_COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")   # an immutable Hugging Face commit, never a branch like "main"
_SUPPORTED_ENGINES = ("llama.cpp", "mlx-vlm", "ollama")
_LOCAL_STOPS = {
    "tool_calls": "tool_use",
    "stop": "end_turn",
    "length": "max_tokens",
    "content_filter": "refusal",
}


def _require_sha256(value: str, *, field: str) -> str:
    if not isinstance(value, str) or not _SHA256_RE.fullmatch(value):
        raise ValueError(f"{field} must be a lowercase 64-hex SHA-256 digest")
    return value


def file_sha256(path: Path) -> str:
    """Stream-compute lowercase 64-hex SHA-256 of a local model weight file."""
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_declared_artifact_hashes(
    provenance: LocalProvenance,
    *,
    weights_path: Path,
    mmproj_path: Path | None = None,
) -> dict[str, str]:
    """Verify local weight files on disk match declared provenance SHA-256 digests."""
    actual_weights = file_sha256(weights_path)
    if actual_weights != provenance.weights_sha256:
        raise ValueError(
            f"weights file {weights_path} sha256 {actual_weights} != declared {provenance.weights_sha256}"
        )
    out = {
        "sha256_verification_scope": "verified_local_files",
        "verified_weights_sha256": actual_weights,
    }
    if provenance.mmproj_sha256 is not None:
        if mmproj_path is None:
            raise ValueError("mmproj_path is required when provenance declares mmproj_sha256")
        actual_mmproj = file_sha256(mmproj_path)
        if actual_mmproj != provenance.mmproj_sha256:
            raise ValueError(
                f"mmproj file {mmproj_path} sha256 {actual_mmproj} != declared {provenance.mmproj_sha256}"
            )
        out["verified_mmproj_sha256"] = actual_mmproj
    return out


@dataclass(frozen=True)
class LocalProvenance:
    """Reproducibility manifest bound into ``GatewayConfig.adapter_settings`` for local open-weight models."""

    engine: str
    engine_version: str
    hf_repo: str
    hf_revision: str
    quantization: str
    weights_sha256: str
    mmproj_sha256: str | None = None
    context_tokens: int = 16384
    temperature: str = "0.0"
    top_p: str = "1.0"
    seed: int = 0
    host_chip: str = "Apple M4"
    host_os: str = "macOS"
    host_ram_gb: int = 24
    fold_tool_images_to_user: bool = True

    def __post_init__(self) -> None:
        if self.engine not in _SUPPORTED_ENGINES:
            raise ValueError(f"unsupported local engine {self.engine!r}; expected one of {_SUPPORTED_ENGINES}")
        for name in ("engine_version", "hf_repo", "hf_revision", "quantization", "host_chip", "host_os"):
            val = getattr(self, name)
            if not isinstance(val, str) or not val.strip() or any(ord(ch) < 32 for ch in val):
                raise ValueError(f"{name} must be a non-empty printable string")
        if type(self.fold_tool_images_to_user) is not bool:
            raise ValueError("fold_tool_images_to_user must be a bool")
        if not _HF_COMMIT_RE.fullmatch(self.hf_revision):
            raise ValueError("hf_revision must be a 40-hex lowercase Hugging Face commit SHA, not a branch or tag")
        _require_sha256(self.weights_sha256, field="weights_sha256")
        if self.engine == "llama.cpp":
            if self.mmproj_sha256 is None:
                raise ValueError("llama.cpp GGUF vision runs must pin mmproj_sha256")
            _require_sha256(self.mmproj_sha256, field="mmproj_sha256")
        elif self.mmproj_sha256 is not None:
            _require_sha256(self.mmproj_sha256, field="mmproj_sha256")
        for name in ("context_tokens", "host_ram_gb"):
            val = getattr(self, name)
            if type(val) is not int or val < 1:
                raise ValueError(f"{name} must be a positive integer")
        if type(self.seed) is not int or self.seed < 0:
            raise ValueError("seed must be a non-negative integer")
        for name in ("temperature", "top_p"):
            val = getattr(self, name)
            if not isinstance(val, str) or not val.strip():
                raise ValueError(f"{name} must be a non-empty string")
        try:
            temp = Decimal(self.temperature)
            top_p = Decimal(self.top_p)
        except InvalidOperation as exc:
            raise ValueError(f"invalid decimal sampling value: {exc}") from None
        if not temp.is_finite() or temp < 0 or temp > 2:
            raise ValueError("temperature must be between 0 and 2")
        if not top_p.is_finite() or top_p <= 0 or top_p > 1:
            raise ValueError("top_p must be in (0, 1]")

    def settings_tuple(self) -> tuple[tuple[str, str], ...]:
        items: list[tuple[str, str]] = [
            ("context_tokens", str(self.context_tokens)),
            ("engine", self.engine),
            ("engine_version", self.engine_version),
            ("fold_tool_images_to_user", "true" if self.fold_tool_images_to_user else "false"),
            ("hf_repo", self.hf_repo),
            ("hf_revision", self.hf_revision),
            ("host_chip", self.host_chip),
            ("host_os", self.host_os),
            ("host_ram_gb", str(self.host_ram_gb)),
            ("quantization", self.quantization),
            ("seed", str(self.seed)),
            ("temperature", self.temperature),
            ("top_p", self.top_p),
            ("weights_sha256", self.weights_sha256),
        ]
        if self.mmproj_sha256 is not None:
            items.append(("mmproj_sha256", self.mmproj_sha256))
        return tuple(sorted(items))


class OpenAICompatibleLocalAdapter:
    """``POST /v1/chat/completions`` JSON adapter for local vision-language runtimes (Ollama / llama.cpp / mlx-vlm).

    Keeps the gateway's canonical 4-screenshot window and strict tool-call contract intact while translating neutral
    messages into standard OpenAI Chat Completions format and pinning full local provenance in ``settings()``.
    """

    provider_id = "local-openai"
    wire_format = "openai.chat.completions.local.v1"
    is_model = True

    def __init__(self, provenance: LocalProvenance, *, expected_model_id: str | None = None) -> None:
        self.provenance = provenance
        if expected_model_id is not None and (not isinstance(expected_model_id, str) or not expected_model_id.strip()):
            raise ValueError("expected_model_id must be a non-empty string")
        self.expected_model_id = expected_model_id

    def settings(self) -> tuple[tuple[str, str], ...]:
        return self.provenance.settings_tuple()

    @staticmethod
    def _openai_parts(parts: list[dict[str, Any]]) -> list[dict[str, Any]]:
        blocks: list[dict[str, Any]] = []
        for part in parts:
            if part["type"] == "text":
                if part["text"].strip():
                    blocks.append({"type": "text", "text": part["text"]})
            else:
                url = f"data:{part['media_type']};base64,{part['base64']}"
                blocks.append({"type": "image_url", "image_url": {"url": url}})
        return blocks

    def build_request(self, neutral: dict[str, Any]) -> dict[str, Any]:
        messages: list[dict[str, Any]] = [{"role": "system", "content": neutral["system"]}]
        deferred_user_blocks: list[dict[str, Any]] = []

        def flush_deferred() -> None:
            if deferred_user_blocks:
                messages.append({"role": "user", "content": list(deferred_user_blocks)})
                deferred_user_blocks.clear()

        for msg in neutral["messages"]:
            role = msg["role"]
            if role == "assistant":
                flush_deferred()
                text_parts = [p["text"] for p in msg["content"] if p["type"] == "text" and p["text"].strip()]
                entry: dict[str, Any] = {
                    "role": "assistant",
                    "content": "\n".join(text_parts) if text_parts else None,
                }
                calls = msg.get("tool_calls", [])
                if calls:
                    entry["tool_calls"] = [
                        {
                            "id": call["id"],
                            "type": "function",
                            "function": {
                                "name": call["name"],
                                "arguments": json.dumps(call["arguments"], sort_keys=True, separators=(",", ":")),
                            },
                        }
                        for call in calls
                    ]
                if entry["content"] is not None or calls:
                    messages.append(entry)
            elif role == "tool":
                text_parts = [p["text"] for p in msg["content"] if p["type"] == "text" and p["text"].strip()]
                image_parts = [p for p in msg["content"] if p["type"] != "text"]
                if self.provenance.fold_tool_images_to_user:
                    tool_text = "\n".join(text_parts) or ("{\"error\":true}" if msg.get("is_error") else "{}")
                    messages.append({
                        "role": "tool",
                        "tool_call_id": msg["tool_call_id"],
                        "content": tool_text,
                    })
                    if image_parts:
                        deferred_user_blocks.extend(self._openai_parts(image_parts))
                else:
                    blocks = self._openai_parts(msg["content"])
                    messages.append({
                        "role": "tool",
                        "tool_call_id": msg["tool_call_id"],
                        "content": blocks or "",
                    })
            else:
                blocks = list(deferred_user_blocks)
                deferred_user_blocks.clear()
                blocks.extend(self._openai_parts(msg["content"]))
                if blocks:
                    messages.append({"role": "user", "content": blocks})

        flush_deferred()
        tools = [
            {
                "type": "function",
                "function": {
                    "name": tool["name"],
                    "description": tool["description"],
                    "parameters": tool["parameters"],
                },
            }
            for tool in neutral["tools"]
        ]
        return {
            "model": neutral["model"],
            "messages": messages,
            "tools": tools,
            "tool_choice": "auto",
            "max_tokens": neutral["max_output_tokens"],
            "stream": False,
            "temperature": float(self.provenance.temperature),
            "top_p": float(self.provenance.top_p),
            "seed": self.provenance.seed,
        }

    def parse_response(self, response: providers.TransportResponse) -> providers.ProviderReply:
        body = response.body
        if not isinstance(body, Mapping):
            raise providers.ProviderProtocolError("local response is not a JSON object")
        returned_model = body.get("model")
        if self.expected_model_id is not None:
            if not isinstance(returned_model, str) or returned_model != self.expected_model_id:
                raise providers.ProviderProtocolError(
                    f"local response model {returned_model!r} does not match authorized {self.expected_model_id!r}"
                )
        choices = body.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], Mapping):
            raise providers.ProviderProtocolError("local response has no choices[0]")
        choice = choices[0]
        message = choice.get("message")
        if not isinstance(message, Mapping):
            raise providers.ProviderProtocolError("local response choice has no message object")

        raw_content = message.get("content")
        if raw_content is None:
            text = ""
        elif isinstance(raw_content, str):
            text = raw_content
        elif isinstance(raw_content, list):
            parts: list[str] = []
            for part in raw_content:
                if not isinstance(part, Mapping) or part.get("type") != "text" or not isinstance(part.get("text"), str):
                    raise providers.ProviderProtocolError("local message content part must be text")
                parts.append(part["text"])
            text = "\n".join(parts)
        else:
            raise providers.ProviderProtocolError("local message content has unexpected type")

        calls: list[dict[str, Any]] = []
        raw_calls = message.get("tool_calls")
        if raw_calls is not None:
            if not isinstance(raw_calls, list):
                raise providers.ProviderProtocolError("tool_calls must be a list")
            for item in raw_calls:
                if not isinstance(item, Mapping):
                    raise providers.ProviderProtocolError("tool call entry is not an object")
                call_id = item.get("id")
                fn = item.get("function")
                if not isinstance(call_id, str) or not call_id or not isinstance(fn, Mapping):
                    raise providers.ProviderProtocolError("tool call entry missing id or function")
                name = fn.get("name")
                raw_args = fn.get("arguments")
                if not isinstance(name, str) or not isinstance(raw_args, str):
                    raise providers.ProviderProtocolError("tool call function missing name or JSON string arguments")
                try:
                    parsed_args = json.loads(raw_args)
                except ValueError as exc:
                    raise providers.ProviderProtocolError(f"tool call arguments invalid JSON: {exc}") from None
                if not isinstance(parsed_args, dict):
                    raise providers.ProviderProtocolError("tool call arguments must decode to a JSON object")
                calls.append({"id": call_id, "name": name, "arguments": parsed_args})

        finish = choice.get("finish_reason")
        if finish is not None and not isinstance(finish, str):
            raise providers.ProviderProtocolError("local finish_reason must be a string or null")
        if finish == "tool_calls" and not calls:
            stop = "other"
        elif calls and finish in (None, "stop", "tool_calls"):
            # llama.cpp and some mlx/ollama builds report "stop" even when the reply carries tool calls.
            stop = "tool_use"
        else:
            stop = _LOCAL_STOPS.get(finish, "other")

        usage = providers.parse_usage(
            body.get("usage"),
            input_key="prompt_tokens",
            output_key="completion_tokens",
        )
        headers = {k.lower(): v for k, v in response.headers.items()}
        req_id = headers.get("x-request-id") or body.get("id")
        return providers.ProviderReply(
            text=text,
            tool_calls=tuple(calls),
            stop=stop,
            usage=usage,
            request_id=req_id if isinstance(req_id, str) else None,
            model=body.get("model") if isinstance(body.get("model"), str) else None,
        )
