"""Exact game-state checkpoints for the original ApolloLander, by deterministic replay (HOST SIDE, PRIVILEGED).

Why replay: the pinned upstream game keeps most of its state in JavaScript closures (``Lander.js``: thrust build-up,
target rotation, explode/bounce counters, abort timer, rotation clock) that no external code can read or write
without editing the SHA-256-pinned upstream files, which this project never does. A checkpoint is therefore the
complete *causal history* of the state: the seed and every ``run(keys, frames)`` call since the episode started.
Because the shim in ``clock.js`` makes time, ``requestAnimationFrame``, timers and ``Math.random`` a pure function
of that history, replaying it on the pinned bytes rebuilds the identical state.

A restore is never trusted. The checkpoint also records what can be observed (privileged game snapshot, the clock's
private state including the RNG word and pending timers, a digest of every tick since the start, and the
screenshot hash) and ``restore`` refuses with ``RestoreMismatch`` unless all of it is reproduced exactly.

Units (upstream game units, one referee tick = one ``lander.update()``): ``x``, ``y`` pixels of game space;
``vx``, ``vy`` per tick (positive ``vy`` is downward); ``rotation`` degrees (0 = upright, which is the only attitude
that can land; the start is -90); ``fuel`` upstream fuel units; ``tick`` the virtual clock frame.

NOT captured (and so not independently verified): the JavaScript heap, the DOM and canvas, audio state, the browser
process. Closure variables are checked only through their observable effect: the snapshot, the digests of every
later tick and the screenshot after restoring and continuing. Never imported by anything a player can reach.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, replace
from typing import Any

from rewardbench.blindplay import referee as referee_mod, upstream

CHECKPOINT_SCHEMA = "react.blindplay.state-checkpoint.v1"
CLOCK_STATE_EXT = referee_mod.CLOCK_JS.with_name("clock_state_ext.js")
_SPLICE_MARKER = '  Object.defineProperty(window, "__reactClock", {'


class RestoreMismatch(RuntimeError):
    """A restored game did not reproduce the checkpoint exactly. Nothing is substituted or tolerated."""


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _sha256(value: Any) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _lf(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n")


def state_clock_source(seed: int) -> str:
    """``clock.js`` with the read-only state accessor spliced in before the ``__reactClock`` definition."""
    base = referee_mod.CLOCK_JS.read_text(encoding="utf-8")
    if base.count(_SPLICE_MARKER) != 1:
        raise RestoreMismatch("clock.js no longer has exactly one splice point for the state accessor")
    ext = CLOCK_STATE_EXT.read_text(encoding="utf-8")
    return base.replace(_SPLICE_MARKER, ext + _SPLICE_MARKER).replace("__SEED__", str(seed))


@dataclass
class StateReferee(referee_mod.Referee):
    """A ``Referee`` whose clock additionally exposes its private state (RNG word, frame, timers) read-only."""

    def __post_init__(self) -> None:
        super().__post_init__()
        self.clock_source = state_clock_source(self.seed)
        ext_sha = hashlib.sha256(_lf(CLOCK_STATE_EXT.read_bytes())).hexdigest()
        self.state_clock_sha256 = hashlib.sha256(f"{self.clock_sha256}+{ext_sha}".encode("ascii")).hexdigest()

    def clock_state(self) -> dict[str, Any]:
        return self.page.evaluate("() => window.__reactClockState.get()")


@dataclass(frozen=True)
class Step:
    """One recorded ``Referee.run`` call. Chunk boundaries matter (keys are released between calls), so they are kept."""

    keys: tuple[str, ...]
    frames: int
    stop_on_terminal: bool = True

    def as_json(self) -> dict[str, Any]:
        return {"keys": list(self.keys), "frames": self.frames, "stop_on_terminal": self.stop_on_terminal}


@dataclass(frozen=True)
class Checkpoint:
    schema: str
    seed: int
    steps: tuple[Step, ...]
    snapshot: dict[str, Any]
    clock: dict[str, Any]
    screenshot_sha256: str
    tick_digest: str
    tick_count: int
    upstream_sha256: str
    clock_sha256: str

    def as_json(self) -> dict[str, Any]:
        return {"schema": self.schema, "seed": self.seed, "steps": [s.as_json() for s in self.steps],
                "snapshot": self.snapshot, "clock": self.clock, "screenshot_sha256": self.screenshot_sha256,
                "tick_digest": self.tick_digest, "tick_count": self.tick_count,
                "upstream_sha256": self.upstream_sha256, "clock_sha256": self.clock_sha256}

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> "Checkpoint":
        if raw.get("schema") != CHECKPOINT_SCHEMA:
            raise RestoreMismatch(f"unknown checkpoint schema {raw.get('schema')!r}")
        steps = tuple(Step(tuple(s["keys"]), int(s["frames"]), bool(s["stop_on_terminal"])) for s in raw["steps"])
        return cls(raw["schema"], int(raw["seed"]), steps, raw["snapshot"], raw["clock"], raw["screenshot_sha256"],
                   raw["tick_digest"], int(raw["tick_count"]), raw["upstream_sha256"], raw["clock_sha256"])

    def sha256(self) -> str:
        return _sha256(self.as_json())


def upstream_digest() -> str:
    return _sha256(dict(sorted(upstream.UPSTREAM_SHA256.items())))


@dataclass
class Recorder:
    """Drives a ``StateReferee`` while recording the history a checkpoint needs. Host side only."""

    ref: StateReferee
    steps: list[Step] = field(default_factory=list)
    ticks: int = 0
    _digest: Any = field(default_factory=hashlib.sha256)

    def start(self) -> dict[str, Any]:
        start = self.ref.reset()
        self._digest = hashlib.sha256(_canonical(start))
        self.steps, self.ticks = [], 0
        return start

    def step(self, keys: tuple[str, ...] | list[str], frames: int, *, stop_on_terminal: bool = True) -> list[dict[str, Any]]:
        keys = tuple(keys)
        ticks = self.ref.run(keys, frames, stop_on_terminal=stop_on_terminal)
        self.steps.append(Step(keys, int(frames), stop_on_terminal))
        for tick in ticks:
            self._digest.update(_canonical(tick))
        self.ticks += len(ticks)
        return ticks

    def capture(self) -> Checkpoint:
        return Checkpoint(
            schema=CHECKPOINT_SCHEMA, seed=self.ref.seed, steps=tuple(self.steps), snapshot=self.ref.snapshot(),
            clock=self.ref.clock_state(), screenshot_sha256=hashlib.sha256(self.ref.screenshot()).hexdigest(),
            tick_digest=self._digest.copy().hexdigest(), tick_count=self.ticks, upstream_sha256=upstream_digest(),
            clock_sha256=self.ref.state_clock_sha256)


def restore(ref: StateReferee, checkpoint: Checkpoint) -> Recorder:
    """Rebuild ``checkpoint`` on ``ref`` (reset + replay) and verify everything it recorded. Returns a live recorder."""
    if checkpoint.schema != CHECKPOINT_SCHEMA:
        raise RestoreMismatch(f"unknown checkpoint schema {checkpoint.schema!r}")
    if ref.seed != checkpoint.seed:
        raise RestoreMismatch(f"seed {ref.seed} != checkpoint seed {checkpoint.seed}")
    if checkpoint.upstream_sha256 != upstream_digest():
        raise RestoreMismatch("upstream files differ from the ones the checkpoint was taken on")
    if checkpoint.clock_sha256 != ref.state_clock_sha256:
        raise RestoreMismatch("clock shim differs from the one the checkpoint was taken on")
    rec = Recorder(ref)
    rec.start()
    for step in checkpoint.steps:
        rec.step(step.keys, step.frames, stop_on_terminal=step.stop_on_terminal)
    again = rec.capture()
    for name in ("tick_count", "tick_digest", "snapshot", "clock", "screenshot_sha256"):
        if getattr(again, name) != getattr(checkpoint, name):
            raise RestoreMismatch(f"restored {name} differs from the checkpoint")
    return rec


def with_step(checkpoint: Checkpoint, steps: tuple[Step, ...]) -> Checkpoint:
    """A copy of ``checkpoint`` with a different history (used only by negative-control tests)."""
    return replace(checkpoint, steps=steps)
