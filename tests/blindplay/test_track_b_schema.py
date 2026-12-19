"""Track B action and observation schemas, the strict host validators, and agreement with the Ollama ``format`` object."""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import random
import re
import struct
import zlib
from pathlib import Path

import pytest

from rewardbench.blindplay import contract, track_b_schema as tbs

REPO = Path(contract.__file__).resolve().parents[3]
DRAFT = REPO / "docs" / "BLIND_PLAY_TRACK_B_WINDOWS_OLLAMA_EVALUATION_DRAFT.md"
ALL_KEYS = list(contract.V2.keys)


def png(width: int = 1280, height: int = 720, fill: int = 0) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    row = b"\x00" + bytes([fill]) * (width * 3)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(row * height, 1)) + chunk(b"IEND", b""))


def observation(**over):
    base = contract.observation(seq=3, episode=0, episode_frame=60, episode_frame_budget=8000, max_episodes=1, frames_advanced=30,
                                episode_ended=False, session_over=False, image=contract.image_payload(png(), 1280, 720),
                                version=contract.V2)
    return {**base, **over}


# ---------------------------------------------------------------- the files are versioned and match the draft
def test_schema_files_match_the_draft_verbatim_and_are_hash_pinned():
    blocks = re.findall(r"```json\n(.*?)\n```", DRAFT.read_text(encoding="utf-8"), re.S)
    assert len(blocks) == 2
    strip = lambda d: {k: v for k, v in d.items() if k not in ("$schema", "$id")}   # noqa: E731
    assert strip(tbs.ACTION_SCHEMA) == json.loads(blocks[0])
    assert strip(tbs.OBSERVATION_SCHEMA) == json.loads(blocks[1])
    assert tbs.ACTION_SCHEMA_FILE.name == "track_b_action.v1.json" and tbs.OBSERVATION_SCHEMA_FILE.name == "track_b_observation.v1.json"
    assert tbs.ACTION_SCHEMA["$id"].endswith(".action.v1") and tbs.OBSERVATION_SCHEMA["$id"].endswith(".observation.v1")
    for path, digest in ((tbs.ACTION_SCHEMA_FILE, tbs.ACTION_SCHEMA_SHA256), (tbs.OBSERVATION_SCHEMA_FILE, tbs.OBSERVATION_SCHEMA_SHA256)):
        assert hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest() == digest


def test_schemas_enumerate_exactly_the_contracts_keys_and_fields():
    assert tbs.ACTION_SCHEMA["properties"]["keys"]["items"]["enum"] == ALL_KEYS and len(ALL_KEYS) == 11
    assert tbs.ACTION_SCHEMA["properties"]["keys"]["maxItems"] == 11
    assert tbs.ACTION_SCHEMA["properties"]["frames"]["maximum"] == contract.MAX_FRAMES_PER_ACT
    obs = tbs.OBSERVATION_SCHEMA
    assert set(obs["required"]) == set(obs["properties"]) == contract.OBSERVATION_FIELDS
    assert set(obs["properties"]["image"]["required"]) == contract.IMAGE_FIELDS
    assert obs["properties"]["protocol"]["const"] == contract.V2.protocol


def test_the_ollama_format_object_is_the_action_schema_without_metadata_only():
    fmt = tbs.ollama_format()
    assert "$schema" not in fmt and "$id" not in fmt
    assert fmt == {k: v for k, v in tbs.ACTION_SCHEMA.items() if k not in ("$schema", "$id")}
    assert json.loads(json.dumps(fmt)) == fmt and fmt is not tbs.ACTION_SCHEMA


# ---------------------------------------------------------------- host validator: accepted and rejected
VALID = [
    {"tool": "act", "keys": [], "frames": 1}, {"tool": "act", "keys": [], "frames": 120},
    {"tool": "act", "keys": ["ArrowUp"], "frames": 20}, {"tool": "act", "keys": ["ArrowUp", "ArrowLeft"], "frames": 120},
    {"tool": "act", "keys": ALL_KEYS, "frames": 60}, {"tool": "observe", "keys": [], "frames": 1},
]


@pytest.mark.parametrize("message", VALID)
def test_valid_messages_map_to_the_existing_p1_request(message):
    action = tbs.validate_action(message)
    request = action.to_p1_request()
    assert contract.parse_request(request, contract.V2)[0] == message["tool"]
    if message["tool"] == "observe":
        assert request == {"tool": "observe"}, "the sentinel keys/frames are discarded"
    else:
        assert request == message, "act passes keys and frames through unchanged"


INVALID = [
    ("observe-with-keys", {"tool": "observe", "keys": ["ArrowUp"], "frames": 1}, tbs.CROSS_FIELD),
    ("observe-frames-2", {"tool": "observe", "keys": [], "frames": 2}, tbs.CROSS_FIELD),
    ("observe-frames-120", {"tool": "observe", "keys": [], "frames": 120}, tbs.CROSS_FIELD),
    ("wrong-tool-brief", {"tool": "brief", "keys": [], "frames": 1}, tbs.SCHEMA),
    ("wrong-tool-case", {"tool": "Act", "keys": [], "frames": 1}, tbs.SCHEMA),
    ("tool-missing", {"keys": [], "frames": 1}, tbs.SCHEMA),
    ("extra-field", {"tool": "act", "keys": [], "frames": 1, "id": "x"}, tbs.SCHEMA),
    ("extra-field-reason", {"tool": "act", "keys": [], "frames": 1, "reason": "up"}, tbs.SCHEMA),
    ("duplicate-keys", {"tool": "act", "keys": ["ArrowUp", "ArrowUp"], "frames": 5}, tbs.SCHEMA),
    ("unknown-key", {"tool": "act", "keys": ["KeyS"], "frames": 5}, tbs.SCHEMA),
    ("lowercase-key", {"tool": "act", "keys": ["arrowup"], "frames": 5}, tbs.SCHEMA),
    ("key-not-string", {"tool": "act", "keys": [38], "frames": 5}, tbs.SCHEMA),
    ("key-bool", {"tool": "act", "keys": [True], "frames": 5}, tbs.SCHEMA),
    ("keys-null", {"tool": "act", "keys": None, "frames": 5}, tbs.SCHEMA),
    ("keys-string", {"tool": "act", "keys": "ArrowUp", "frames": 5}, tbs.SCHEMA),
    ("twelve-keys", {"tool": "act", "keys": ALL_KEYS + ["KeyS"], "frames": 5}, tbs.SCHEMA),
    ("frames-bool-true", {"tool": "act", "keys": [], "frames": True}, tbs.SCHEMA),
    ("frames-bool-false", {"tool": "act", "keys": [], "frames": False}, tbs.SCHEMA),
    ("frames-float", {"tool": "act", "keys": [], "frames": 1.0}, tbs.SCHEMA),
    ("frames-fraction", {"tool": "act", "keys": [], "frames": 2.5}, tbs.SCHEMA),
    ("frames-string", {"tool": "act", "keys": [], "frames": "5"}, tbs.SCHEMA),
    ("frames-zero", {"tool": "act", "keys": [], "frames": 0}, tbs.SCHEMA),
    ("frames-negative", {"tool": "act", "keys": [], "frames": -1}, tbs.SCHEMA),
    ("frames-121", {"tool": "act", "keys": [], "frames": 121}, tbs.SCHEMA),
    ("frames-missing", {"tool": "act", "keys": []}, tbs.SCHEMA),
    ("empty-object", {}, tbs.SCHEMA),
]


@pytest.mark.parametrize("name,message,kind", INVALID, ids=[i[0] for i in INVALID])
def test_invalid_messages_are_rejected_with_a_classified_failure(name, message, kind):
    with pytest.raises(tbs.SchemaFailure) as info:
        tbs.validate_action(message)
    assert info.value.kind == kind and kind in tbs.FAILURE_CLASSES


TEXT_CASES = [
    ("not-json", "I will press up", tbs.INVALID_JSON), ("truncated", '{"tool": "act", "keys": [', tbs.INVALID_JSON),
    ("single-quotes", "{'tool': 'observe', 'keys': [], 'frames': 1}", tbs.INVALID_JSON),
    ("markdown-fence", '```json\n{"tool":"observe","keys":[],"frames":1}\n```', tbs.INVALID_JSON),
    ("trailing-text", '{"tool":"observe","keys":[],"frames":1} thanks', tbs.INVALID_JSON),
    ("two-objects", '{"tool":"observe","keys":[],"frames":1}{"tool":"observe","keys":[],"frames":1}', tbs.INVALID_JSON),
    ("nan", '{"tool":"act","keys":[],"frames":NaN}', tbs.INVALID_JSON),
    ("infinity", '{"tool":"act","keys":[],"frames":Infinity}', tbs.INVALID_JSON),
    ("duplicate-member", '{"tool":"act","tool":"observe","keys":[],"frames":1}', tbs.DUPLICATE_MEMBER),
    ("duplicate-keys-member", '{"tool":"act","keys":[],"keys":["ArrowUp"],"frames":1}', tbs.DUPLICATE_MEMBER),
    ("array", '[{"tool":"observe","keys":[],"frames":1}]', tbs.NOT_OBJECT), ("string", '"observe"', tbs.NOT_OBJECT),
    ("null", "null", tbs.NOT_OBJECT), ("empty", "", tbs.EMPTY), ("blank", "  \n ", tbs.EMPTY),
    ("deeply-nested", "[" * 5000, tbs.INVALID_JSON), ("bytes", b'{"tool":"observe"}', tbs.INVALID_JSON),
    ("object-fails-schema", '{"tool":"act","keys":["KeyS"],"frames":1}', tbs.SCHEMA),
    ("bool-frames", '{"tool":"act","keys":[],"frames":true}', tbs.SCHEMA),
    ("bad-cross-field", '{"tool":"observe","keys":[],"frames":9}', tbs.CROSS_FIELD),
]


@pytest.mark.parametrize("name,text,kind", TEXT_CASES, ids=[c[0] for c in TEXT_CASES])
def test_model_text_is_parsed_strictly_and_never_repaired(name, text, kind):
    with pytest.raises(tbs.SchemaFailure) as info:
        tbs.decode_action(text)
    assert info.value.kind == kind


def test_a_well_formed_reply_decodes_and_whitespace_is_allowed():
    action = tbs.decode_action('  {"frames": 20, "keys": ["ArrowUp", "ArrowRight"], "tool": "act"}\n')
    assert (action.tool, action.keys, action.frames) == ("act", ("ArrowUp", "ArrowRight"), 20)


def test_transport_class_failures_are_part_of_the_closed_set():
    assert {tbs.REFUSAL, tbs.TIMEOUT, tbs.TRANSPORT, tbs.CONTEXT_OVERFLOW, tbs.OUTPUT_TRUNCATED, tbs.OPTION_NOT_HONORED} <= tbs.FAILURE_CLASSES


# ---------------------------------------------------------------- the Ollama format schema and the host validator agree
def _format_accepts(message) -> bool:
    return tbs.schema_errors(tbs.ollama_format(), message) == []


def _host_accepts(message) -> bool:
    try:
        tbs.validate_action(message)
        return True
    except tbs.SchemaFailure:
        return False


def _fuzz(rng: random.Random):
    keys_pool = ALL_KEYS + ["KeyS", "arrowup", "", "Digit1"]
    for _ in range(4000):
        message = {}
        if rng.random() < 0.95:
            message["tool"] = rng.choice(["act", "observe", "brief", "Act", "", None, 1])
        if rng.random() < 0.95:
            message["keys"] = rng.choice([[], rng.sample(keys_pool, rng.randint(0, 4)), [rng.choice(keys_pool)] * 2, None, "ArrowUp", [1]])
        if rng.random() < 0.95:
            message["frames"] = rng.choice([1, 2, 20, 120, 121, 0, -3, True, False, "5", None, 7])
        if rng.random() < 0.1:
            message["extra"] = rng.choice([1, "x", None])
        yield message


def test_every_host_accepted_message_satisfies_the_format_and_the_only_extra_rejections_are_cross_field():
    corpus = VALID + [m for _, m, _ in INVALID] + list(_fuzz(random.Random(20261219)))
    host_only_rejected = 0
    for message in corpus:
        host, fmt = _host_accepts(message), _format_accepts(message)
        assert not host or fmt, f"host accepts what the format forbids: {message}"
        if fmt and not host:
            host_only_rejected += 1
            assert message["tool"] == "observe" and (message["keys"] != [] or message["frames"] != 1), message
    assert host_only_rejected >= 3, "the corpus must exercise the cross-field rule"


def test_the_p1_contract_and_the_schema_agree_on_every_act():
    """``contract.parse_request`` was written independently of the schema; they must give one verdict for acts."""
    for message in list(_fuzz(random.Random(7))):
        if message.get("tool") != "act" or set(message) != {"tool", "keys", "frames"}:
            continue
        try:
            contract.parse_request(message, contract.V2)
            contract_ok = True
        except contract.ActionRejected:
            contract_ok = False
        assert contract_ok == _format_accepts(message), message


def test_agreement_with_a_reference_json_schema_implementation_when_available():
    jsonschema = pytest.importorskip("jsonschema")
    reference = jsonschema.Draft202012Validator(tbs.ollama_format())
    for message in list(_fuzz(random.Random(99))) + [m for _, m, _ in INVALID]:
        if any(isinstance(v, float) for v in message.values()):
            continue   # the reference accepts 1.0 as an integer; the host is stricter on purpose (next test)
        ours = tbs.schema_errors(tbs.ollama_format(), message) == []
        theirs = reference.is_valid(message)
        # jsonschema follows the JSON spec: a bool is not an integer, so there must be no disagreement at all.
        assert ours == theirs, message
    observation_ref = jsonschema.Draft202012Validator(tbs.OBSERVATION_SCHEMA)
    for obs in (observation(), observation(seq=-1), observation(extra=1), observation(frames_advanced=121)):
        assert (tbs.schema_errors(tbs.OBSERVATION_SCHEMA, obs) == []) == observation_ref.is_valid(obs)


def test_integer_valued_floats_are_rejected_by_the_host_even_if_a_format_enforcer_might_allow_them():
    for text in ('{"tool":"act","keys":[],"frames":1.0}', '{"tool":"act","keys":[],"frames":2e0}'):
        with pytest.raises(tbs.SchemaFailure) as info:
            tbs.decode_action(text)
        assert info.value.kind == tbs.SCHEMA


# ---------------------------------------------------------------- observation envelope
def test_a_contract_observation_with_a_real_png_validates_and_returns_the_bytes():
    obs = observation()
    data = tbs.validate_observation(obs, expected={"seq": 3, "episode": 0, "episode_frame": 60, "session_over": False})
    assert data == png() and tbs.png_dimensions(data) == (1280, 720)


OBS_BAD = [
    ("protocol", lambda o: o.update(protocol="react.blindplay.player.v1")), ("missing-field", lambda o: o.pop("seq")),
    ("extra-field", lambda o: o.update(reward=1)), ("seq-negative", lambda o: o.update(seq=-1)),
    ("seq-bool", lambda o: o.update(seq=True)), ("seq-float", lambda o: o.update(seq=3.0)),
    ("frames-advanced-121", lambda o: o.update(frames_advanced=121)), ("budget-zero", lambda o: o.update(episode_frame_budget=0)),
    ("ended-int", lambda o: o.update(episode_ended=1)), ("image-extra", lambda o: o["image"].update(path="C:/x.png")),
    ("image-width", lambda o: o["image"].update(width=1279)), ("image-media", lambda o: o["image"].update(media_type="image/jpeg")),
    ("image-hash-format", lambda o: o["image"].update(sha256="ABC")),
    ("image-hash-mismatch", lambda o: o["image"].update(sha256="0" * 64)),
    ("image-not-base64", lambda o: o["image"].update(base64="***not base64***")),
    ("image-missing", lambda o: o.pop("image")),
]


@pytest.mark.parametrize("name,mutate", OBS_BAD, ids=[b[0] for b in OBS_BAD])
def test_invalid_observations_are_rejected(name, mutate):
    obs = copy.deepcopy(observation())
    mutate(obs)
    with pytest.raises(tbs.SchemaFailure):
        tbs.validate_observation(obs)


def test_png_contents_are_checked_not_only_the_declared_fields():
    wrong_size = png(640, 360)
    obs = observation(image=contract.image_payload(wrong_size, 1280, 720))        # declares 1280x720, header says 640x360
    with pytest.raises(tbs.SchemaFailure, match="dimensions"):
        tbs.validate_observation(obs)
    junk = b"\x89PNG\r\n\x1a\n" + b"junk"
    obs = observation(image={"media_type": "image/png", "width": 1280, "height": 720, "sha256": hashlib.sha256(junk).hexdigest(),
                             "base64": base64.b64encode(junk).decode()})
    with pytest.raises(tbs.SchemaFailure, match="IHDR"):
        tbs.validate_observation(obs)


def test_counters_are_checked_against_the_referees():
    with pytest.raises(tbs.SchemaFailure, match="seq"):
        tbs.validate_observation(observation(), expected={"seq": 4})
    with pytest.raises(tbs.SchemaFailure, match="session_over"):
        tbs.validate_observation(observation(), expected={"session_over": 0})
