"""Track B action and observation schemas and their strict host-side validators (HOST SIDE).

The two JSON Schema files in ``schemas/`` are the draft's, verbatim (``docs/BLIND_PLAY_TRACK_B_WINDOWS_OLLAMA_
EVALUATION_DRAFT.md`` section 3). They are versioned: a change is a new file and a new version string.

Two layers, deliberately separate:

* ``validate_structure`` is what the schema file says. ``schema_errors`` interprets the file itself (the JSON Schema
  subset it uses), so a test can prove that the ``format`` object sent to Ollama and the host's validator agree.
* ``validate_action`` adds what a schema cannot say, the cross-field rule: ``observe`` requires ``keys == []`` and
  ``frames == 1``; ``act`` passes ``keys`` and ``frames`` through unchanged. It then re-checks against the real P1
  contract (``contract.parse_request``), so the two can never drift apart.

No repair: any deviation is a classified failure, never a retry, a coercion or an alternative action.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from rewardbench.blindplay import contract

SCHEMA_DIR = Path(__file__).with_name("schemas")
ACTION_SCHEMA_FILE = SCHEMA_DIR / "track_b_action.v1.json"
OBSERVATION_SCHEMA_FILE = SCHEMA_DIR / "track_b_observation.v1.json"
_META_KEYS = ("$schema", "$id")

# Failure classes (counted in every denominator; the raw response is kept privately by the caller).
INVALID_JSON, NOT_OBJECT, DUPLICATE_MEMBER, SCHEMA, CROSS_FIELD, CONTRACT = (
    "invalid_json", "not_an_object", "duplicate_json_member", "schema_violation", "cross_field_violation", "contract_rejected")
REFUSAL, TIMEOUT, TRANSPORT, CONTEXT_OVERFLOW, EMPTY = "refusal", "timeout", "transport_error", "context_overflow", "empty_response"
OUTPUT_TRUNCATED, OPTION_NOT_HONORED = "output_truncated", "option_not_honored"
FAILURE_CLASSES = frozenset({INVALID_JSON, NOT_OBJECT, DUPLICATE_MEMBER, SCHEMA, CROSS_FIELD, CONTRACT, REFUSAL, TIMEOUT,
                             TRANSPORT, CONTEXT_OVERFLOW, EMPTY, OUTPUT_TRUNCATED, OPTION_NOT_HONORED})


class SchemaFailure(ValueError):
    """A response or message that violates the schema or the cross-field rule. ``kind`` is one of FAILURE_CLASSES."""

    def __init__(self, kind: str, detail: str) -> None:
        super().__init__(f"{kind}: {detail}")
        self.kind, self.detail = kind, detail


def _read(path: Path) -> tuple[dict[str, Any], str]:
    raw = path.read_bytes().replace(b"\r\n", b"\n")
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


ACTION_SCHEMA, ACTION_SCHEMA_SHA256 = _read(ACTION_SCHEMA_FILE)
OBSERVATION_SCHEMA, OBSERVATION_SCHEMA_SHA256 = _read(OBSERVATION_SCHEMA_FILE)


def ollama_format() -> dict[str, Any]:
    """The exact object for Ollama's ``format`` field: the action schema without its two metadata keys."""
    return {k: v for k, v in ACTION_SCHEMA.items() if k not in _META_KEYS}


# ---------------------------------------------------------------- the JSON Schema subset the two files use
def _is_integer(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


_TYPES = {
    "object": lambda v: isinstance(v, dict), "array": lambda v: isinstance(v, list), "string": lambda v: isinstance(v, str),
    "integer": _is_integer, "boolean": lambda v: isinstance(v, bool),
}
_SUPPORTED = frozenset({"$schema", "$id", "type", "properties", "required", "additionalProperties", "enum", "const",
                        "items", "uniqueItems", "maxItems", "minimum", "maximum", "pattern", "contentEncoding"})


def schema_errors(schema: Mapping[str, Any], instance: Any, path: str = "$") -> list[str]:
    """Errors of ``instance`` against ``schema``, for the subset above. An unsupported keyword is a bug, not a pass."""
    unsupported = set(schema) - _SUPPORTED
    if unsupported:
        raise NotImplementedError(f"schema keywords not supported by the interpreter: {sorted(unsupported)}")
    errors: list[str] = []
    if "type" in schema and not _TYPES[schema["type"]](instance):
        return [f"{path}: not of type {schema['type']}"]
    if "const" in schema and (instance != schema["const"] or type(instance) is not type(schema["const"])):
        errors.append(f"{path}: not the constant {schema['const']!r}")
    if "enum" in schema and not any(instance == e and type(instance) is type(e) for e in schema["enum"]):
        errors.append(f"{path}: not one of the enumerated values")
    if isinstance(instance, dict):
        props = schema.get("properties", {})
        errors += [f"{path}.{name}: required" for name in schema.get("required", []) if name not in instance]
        if schema.get("additionalProperties") is False:
            errors += [f"{path}.{name}: unexpected property" for name in instance if name not in props]
        for name, sub in props.items():
            if name in instance:
                errors += schema_errors(sub, instance[name], f"{path}.{name}")
    if isinstance(instance, list):
        if "maxItems" in schema and len(instance) > schema["maxItems"]:
            errors.append(f"{path}: more than {schema['maxItems']} items")
        if schema.get("uniqueItems") and len({json.dumps(i, sort_keys=True) for i in instance}) != len(instance):
            errors.append(f"{path}: items are not unique")
        if "items" in schema:
            for i, item in enumerate(instance):
                errors += schema_errors(schema["items"], item, f"{path}[{i}]")
    if _is_integer(instance) or (isinstance(instance, float) and not isinstance(instance, bool)):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append(f"{path}: below {schema['minimum']}")
        if "maximum" in schema and instance > schema["maximum"]:
            errors.append(f"{path}: above {schema['maximum']}")
    if isinstance(instance, str):
        if "pattern" in schema and not re.search(schema["pattern"], instance):
            errors.append(f"{path}: does not match {schema['pattern']}")
        if schema.get("contentEncoding") == "base64":
            try:
                base64.b64decode(instance, validate=True)
            except (binascii.Error, ValueError):
                errors.append(f"{path}: not base64")
    return errors


# ---------------------------------------------------------------- strict parsing and validation
def _no_duplicate_members(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise SchemaFailure(DUPLICATE_MEMBER, f"JSON object repeats member {key!r}")
        out[key] = value
    return out


def _reject_constant(name: str) -> Any:
    raise SchemaFailure(INVALID_JSON, f"non-finite JSON constant {name}")


def parse_response_text(text: Any) -> dict[str, Any]:
    """Strict JSON: one object, nothing else, no repeated members, no NaN/Infinity. Never repairs."""
    if not isinstance(text, str):
        raise SchemaFailure(INVALID_JSON, f"response is {type(text).__name__}, not text")
    if not text.strip():
        raise SchemaFailure(EMPTY, "empty response")
    try:
        value = json.loads(text, object_pairs_hook=_no_duplicate_members, parse_constant=_reject_constant)
    except SchemaFailure:
        raise
    except (ValueError, RecursionError) as exc:
        raise SchemaFailure(INVALID_JSON, str(exc)[:200]) from None
    if not isinstance(value, dict):
        raise SchemaFailure(NOT_OBJECT, f"top-level value is {type(value).__name__}")
    return value


def validate_structure(message: Any) -> None:
    """The schema file's verdict. Raises ``SchemaFailure(SCHEMA)`` listing the violations."""
    errors = schema_errors(ACTION_SCHEMA, message)
    if errors:
        raise SchemaFailure(SCHEMA, "; ".join(errors[:5]))


@dataclass(frozen=True)
class ValidAction:
    tool: str
    keys: tuple[str, ...]
    frames: int

    def to_p1_request(self) -> dict[str, Any]:
        """The existing P1 request this maps to. ``observe`` drops the sentinel; ``act`` is unchanged."""
        if self.tool == "observe":
            return {"tool": "observe"}
        return {"tool": "act", "keys": list(self.keys), "frames": self.frames}


def validate_action(message: Any) -> ValidAction:
    """Schema, then the cross-field rule, then the real P1 contract. Raises ``SchemaFailure``; never repairs."""
    validate_structure(message)
    tool, keys, frames = message["tool"], message["keys"], message["frames"]
    if tool == "observe" and (keys != [] or frames != 1):
        raise SchemaFailure(CROSS_FIELD, "observe requires keys == [] and frames == 1")
    action = ValidAction(tool, tuple(keys), frames)
    try:
        contract.parse_request(action.to_p1_request(), contract.V2)
    except contract.ActionRejected as exc:
        raise SchemaFailure(CONTRACT, str(exc)) from None
    return action


def decode_action(text: Any) -> ValidAction:
    return validate_action(parse_response_text(text))


# ---------------------------------------------------------------- observation envelope (host-side metadata)
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def png_dimensions(png: bytes) -> tuple[int, int]:
    if len(png) < 24 or not png.startswith(_PNG_SIGNATURE) or png[12:16] != b"IHDR":
        raise SchemaFailure(SCHEMA, "image is not a PNG with an IHDR chunk")
    return struct.unpack(">II", png[16:24])


def validate_observation(observation: Any, *, expected: Mapping[str, Any] | None = None) -> bytes:
    """Schema, then PNG contents and hash, then (optionally) the referee's counters. Returns the decoded PNG bytes.

    ``expected`` is the referee's own counters for this observation (``seq``, ``episode``, ...); a mismatch is a failure.
    """
    errors = schema_errors(OBSERVATION_SCHEMA, observation)
    if errors:
        raise SchemaFailure(SCHEMA, "; ".join(errors[:5]))
    image = observation["image"]
    png = base64.b64decode(image["base64"], validate=True)
    if hashlib.sha256(png).hexdigest() != image["sha256"]:
        raise SchemaFailure(SCHEMA, "image sha256 does not match its bytes")
    if png_dimensions(png) != (image["width"], image["height"]):
        raise SchemaFailure(SCHEMA, "PNG header dimensions differ from the declared width and height")
    if expected is not None:
        wrong = sorted(k for k, v in expected.items() if observation.get(k) != v or type(observation.get(k)) is not type(v))
        if wrong:
            raise SchemaFailure(SCHEMA, f"observation counters differ from the referee's: {wrong}")
    return png
