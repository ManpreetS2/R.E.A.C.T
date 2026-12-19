"""Proxy finite-action oracle for Track B (HOST SIDE, PRIVILEGED; never reachable by a player).

``docs/BLIND_PLAY_TRACK_B_WINDOWS_OLLAMA_EVALUATION_DRAFT.md`` section 4.2: there is no unique best keypress in the
game, so a deterministic counterfactual rollout ranks a predeclared finite candidate set from an exact checkpoint
(``state_capture``). This is an arbitrary short-horizon safety proxy, not a landing policy and not a controller.

Definitions (frozen in ``config()``; any change is a new ``ORACLE_VERSION``):

* Horizon: 120 simulated ticks from the decision point. A 20-frame candidate is held 20 ticks then idle for 100; a
  120-frame candidate is held for the whole horizon. A rollout stops at the first terminal tick.
* Ordering, best first: tier 0 landed (perfect and hard landing tie), tier 1 alive, tier 2 crashed or out of fuel
  (crash and game over tie). Within tier 1, lexicographic ascending
  ``(round(abs(vy), 6), round(abs(vx), 6), round(attitude, 6))`` on the final tick's privileged snapshot.
* Units: ``vx``, ``vy`` upstream game units per tick; ``rotation`` degrees.
* Ties: all components equal after rounding (same tier alone for tiers 0 and 2). Every tied candidate is correct.
* An action that is not a candidate, or ``observe``, scores incorrect on this endpoint.

Attitude term. The draft writes ``abs(((rotation + 90 + 180) % 360) - 180)``, which is 0 at rotation -90, the *start*
attitude, and 90 at rotation 0. Upstream lands only at ``rotation == 0`` (``checkCollisions``: ``lander.rotation==0``),
and ``rotation`` stays in [-90, 90]. The draft rule therefore rewards the one attitude that cannot land. Both
definitions are implemented, verified against the pinned source in ``verify_conventions``, and **none is a default**:
the caller must name one. **Owner decision 1 (2026-12-19): ``AMEND_1`` (``abs(rotation)``) is selected**, exported as
``OWNER_SELECTED``. ``DRAFT_V1`` stays only so the finding remains reproducible; do not register an evaluation with it.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Sequence

from rewardbench.blindplay import contract, referee as referee_mod, state_capture, upstream

ORACLE_VERSION = "react.blindplay.proxy-oracle.v1"
HORIZON_FRAMES = 120
SHORT_FRAMES = 20
LONG_FRAMES = 120
ROUND_DIGITS = 6
TIER_LANDED, TIER_ALIVE, TIER_CRASHED = 0, 1, 2


class OracleError(RuntimeError):
    """The oracle cannot score honestly (not playing, non-finite state, unverified convention). Nothing is guessed."""


@dataclass(frozen=True)
class Candidate:
    keys: tuple[str, ...]
    frames: int

    @property
    def id(self) -> str:
        return f"{'+'.join(self.keys) if self.keys else 'none'}@{self.frames}"


@dataclass(frozen=True)
class ScoreDefinition:
    name: str
    description: str
    attitude: Callable[[float], float]


def _draft_attitude(rotation: float) -> float:
    return abs(((rotation + 90 + 180) % 360) - 180)


DRAFT_V1 = ScoreDefinition("draft-v1", "abs(((rotation + 90 + 180) % 360) - 180), verbatim from the draft", _draft_attitude)
AMEND_1 = ScoreDefinition("amend-1", "abs(rotation): 0 is upright, the only attitude upstream can land at", lambda r: abs(r))
DEFINITIONS = {d.name: d for d in (DRAFT_V1, AMEND_1)}
# Owner decision 1, recorded 2026-12-19: the attitude term is amend-1. Callers pass this explicitly.
OWNER_SELECTED = AMEND_1

# Upstream acts only on these (KeyTracker keyCodes 38/32 thrust, 37/39 rotate). The oracle is host side and may know it;
# the player is never told (the neutral keyset lists all 11 keys).
_EFFECTIVE_COMBINATIONS = (("ArrowUp", "ArrowLeft"), ("ArrowUp", "ArrowRight"))


def draft_candidates() -> tuple[Candidate, ...]:
    """The draft's 24: no keys and the 11 keyset.v2 single keys, each at 20 and 120 frames."""
    singles = ((),) + tuple((k,) for k in contract.V2.keys)
    return tuple(Candidate(keys, frames) for frames in (SHORT_FRAMES, LONG_FRAMES) for keys in singles)


def extended_candidates() -> tuple[Candidate, ...]:
    """The draft's 24 plus thrust-while-rotating combinations (28). ``Space`` duplicates ``ArrowUp`` upstream, so its
    combinations are omitted; keys that upstream ignores simply tie with ``none``, by design."""
    extra = tuple(Candidate(keys, frames) for frames in (SHORT_FRAMES, LONG_FRAMES) for keys in _EFFECTIVE_COMBINATIONS)
    return draft_candidates() + extra


# Owner decision 2, recorded 2026-12-19: the registered candidate set is the draft's 24.
# extended_candidates() stays available for reference only.
def owner_selected_candidates() -> tuple[Candidate, ...]:
    return draft_candidates()


@dataclass(frozen=True)
class Outcome:
    tier: int
    label: str
    key: tuple[float, ...]
    final: dict[str, Any]

    def as_json(self) -> dict[str, Any]:
        keep = ("tick", "gameState", "score", "vx", "vy", "rotation", "fuel")
        return {"tier": self.tier, "label": self.label, "key": list(self.key), "final": {k: self.final.get(k) for k in keep}}


def _finite(final: dict[str, Any], *names: str) -> None:
    for name in names:
        value = final.get(name)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise OracleError(f"non-finite or missing {name!r} in the final snapshot: {value!r}")


def score_final(final: dict[str, Any], *, previous_score: int, definition: ScoreDefinition) -> Outcome:
    """Score one rollout's final tick. Pure."""
    state = final.get("gameState")
    if state == referee_mod.LANDED:
        label = referee_mod.classify(final, previous_score)
        return Outcome(TIER_LANDED, label, (TIER_LANDED,), final)
    if state in (referee_mod.CRASHED, referee_mod.GAMEOVER):
        return Outcome(TIER_CRASHED, referee_mod.classify(final, previous_score), (TIER_CRASHED,), final)
    if state != referee_mod.PLAYING:
        raise OracleError(f"cannot score gameState {state!r}")
    _finite(final, "vx", "vy", "rotation")
    key = (float(TIER_ALIVE), round(abs(final["vy"]), ROUND_DIGITS), round(abs(final["vx"]), ROUND_DIGITS),
           round(definition.attitude(final["rotation"]), ROUND_DIGITS))
    return Outcome(TIER_ALIVE, "alive", key, final)


@dataclass(frozen=True)
class CandidateResult:
    candidate: Candidate
    outcome: Outcome
    ticks: int


@dataclass(frozen=True)
class OracleResult:
    definition: str
    results: tuple[CandidateResult, ...]      # best first; equal keys keep candidate-set order
    best: tuple[str, ...]                     # ids of every tied-best candidate
    checkpoint_sha256: str

    def is_correct(self, keys: Sequence[str], frames: int) -> bool:
        """Endpoint: the action is a candidate and tied best. Any other action, ``observe`` included, is incorrect."""
        wanted = (frozenset(keys), frames)
        return any((frozenset(r.candidate.keys), r.candidate.frames) == wanted and r.candidate.id in self.best
                   for r in self.results)

    def as_json(self) -> dict[str, Any]:
        return {"oracle_version": ORACLE_VERSION, "definition": self.definition, "checkpoint_sha256": self.checkpoint_sha256,
                "best": list(self.best),
                "results": [{"candidate": r.candidate.id, "ticks": r.ticks, **r.outcome.as_json()} for r in self.results]}


def rank_outcomes(scored: Iterable[tuple[Candidate, Outcome, int]], *, checkpoint_sha256: str, definition: str) -> OracleResult:
    """Order scored candidates (stable, so ties keep the predeclared order) and find every tied-best one. Pure."""
    items = list(scored)
    if not items:
        raise OracleError("no candidates")
    items.sort(key=lambda item: item[1].key)
    best_key = items[0][1].key
    best = tuple(c.id for c, o, _ in items if o.key == best_key)
    return OracleResult(definition, tuple(CandidateResult(c, o, n) for c, o, n in items), best, checkpoint_sha256)


def rollout(rec: state_capture.Recorder, candidate: Candidate) -> tuple[dict[str, Any], int]:
    """Hold ``candidate`` then idle to the horizon on a live recorder. Returns the final tick and ticks used."""
    if not 1 <= candidate.frames <= HORIZON_FRAMES:
        raise OracleError(f"candidate frames {candidate.frames} outside 1..{HORIZON_FRAMES}")
    ticks = rec.step(candidate.keys, candidate.frames)
    if ticks and ticks[-1]["gameState"] == referee_mod.PLAYING and candidate.frames < HORIZON_FRAMES:
        ticks = ticks + rec.step((), HORIZON_FRAMES - candidate.frames)
    if not ticks:
        raise OracleError("rollout produced no ticks")
    return ticks[-1], len(ticks)


def rank(ref: state_capture.StateReferee, checkpoint: state_capture.Checkpoint, candidates: Sequence[Candidate],
         definition: ScoreDefinition) -> OracleResult:
    """Counterfactually roll out every candidate from ``checkpoint`` on ``ref`` (restored fresh for each one).

    ``ref`` must be a dedicated host-side referee: this resets it repeatedly and never touches a live session.
    """
    ids = [c.id for c in candidates]
    if len(set(ids)) != len(ids):
        raise OracleError("duplicate candidates")
    if checkpoint.snapshot.get("gameState") != referee_mod.PLAYING:
        raise OracleError("the decision point must be in the PLAYING state")
    previous = checkpoint.snapshot["score"]
    scored = []
    for cand in candidates:
        rec = state_capture.restore(ref, checkpoint)
        final, n = rollout(rec, cand)
        scored.append((cand, score_final(final, previous_score=previous, definition=definition), n))
    return rank_outcomes(scored, checkpoint_sha256=checkpoint.sha256(), definition=definition.name)


def config(definition: ScoreDefinition, candidates: Sequence[Candidate]) -> dict[str, Any]:
    """Everything the pre-registration must freeze about the oracle, hashable."""
    return {"oracle_version": ORACLE_VERSION, "definition": definition.name, "definition_text": definition.description,
            "horizon_frames": HORIZON_FRAMES, "round_digits": ROUND_DIGITS,
            "tiers": ["landed (perfect|hard)", "alive", "crashed (crash|out_of_fuel)"],
            "alive_key": ["abs(vy)", "abs(vx)", "attitude"], "units": {"v": "game units per tick", "rotation": "degrees"},
            "candidates": [c.id for c in candidates], "upstream_commit": upstream.UPSTREAM_COMMIT}


def config_sha256(definition: ScoreDefinition, candidates: Sequence[Candidate]) -> str:
    text = json.dumps(config(definition, candidates), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def verify_conventions() -> dict[str, Any]:
    """Check the units and rotation convention the score relies on against the PINNED upstream source (offline).

    Returns the findings; ``draft_attitude_consistent`` is False while the draft's attitude term is minimised away
    from the only landing attitude, which blocks registration of ``DRAFT_V1`` until the owner decides.
    """
    files = upstream.load_upstream()
    game, lander = files["game.js"].decode("utf-8"), files["Lander.js"].decode("utf-8")
    lands_at_zero = "lander.rotation==0" in game
    clamps = "clamp(targetRotation, -90, 90)" in lander
    start = "this.rotation = targetRotation = -90" in lander
    per_tick = "pos.plusEq(vel)" in lander and "vel.y+=gravity" in lander
    best_draft = min(range(-90, 91), key=_draft_attitude)
    return {"lands_only_at_rotation_zero": lands_at_zero, "rotation_clamped_to_pm90": clamps,
            "start_rotation_minus90": start, "velocity_is_per_update": per_tick,
            "draft_attitude_minimised_at": best_draft, "draft_attitude_consistent": best_draft == 0,
            "amend_attitude_consistent": min(range(-90, 91), key=AMEND_1.attitude) == 0}
