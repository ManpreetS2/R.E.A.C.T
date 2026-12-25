#!/usr/bin/env python3
"""Offline check that the referee's record agrees with what the game's own screen showed (M6 preparation).

    python scripts/check_hud_agreement.py <session-dir> [--json <new-file>]

``<session-dir>`` is a recorded blind-play session (a host session with a ``referee/`` folder, or a referee folder).

Milestone M6 asks for two things: every recorded episode replays with identical screenshots, and the referee's
outcomes agree with the on-screen display (HUD). ``rewardbench.blindplay.replay`` does the first. This does the
second. It runs that same replay on a temporary COPY in a fresh browser and, straight after each screenshot, reads
the HUD text from the page. The text counts for an episode only when the replayed final screenshot is byte-identical
to the recorded one, so it is the text in the recorded picture; nothing is read by image recognition.

For each finished episode it compares:

* the on-screen message with the recorded message, and with the wording the game uses for the recorded outcome;
* the on-screen score with the episode's recorded final score (``native_score``), for every ending;
* score, fuel, altitude, X and Y velocity with the referee's recorded game state. The game redraws these numbers only
  on every fourth frame, so they are compared with the last recorded frame on which it redrew them.

It never writes in the session folder and never calls a model or a network service. Needs the ``blindplay`` extra and
Chromium. Exit code: 0 = replay reproduced and every episode agrees, 1 = something disagrees or could not be
checked, 2 = bad usage. It checks bookkeeping only: it does not award M6 and says nothing about how well anyone played.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any
from unittest import mock

SCHEMA = "react.blindplay.hud-agreement.v1"
HUD_REFRESH_FRAMES = 4      # upstream game.js render(): if(counter%4==0) updateTextInfo()
VELOCITY_SCALE = 200        # upstream game.js updateTextInfo(): lander.vel.x*200
TIMEOUT_OUTCOME = "frame_budget_exhausted"
# Words the unmodified game shows for each terminal outcome (upstream game.js setLanded / setCrashed).
OUTCOME_WORDS = {"landed_perfect": "PERFECT LANDING", "landed_hard": "HARD LANDING", "crashed": "FUEL PENALTY",
                 "crashed_out_of_fuel_game_over": "OUT OF FUEL"}

_HUD_JS = """() => {
  const out = {};
  for (const name of ['score', 'fuel', 'alt', 'horizSpeed', 'vertSpeed', 'messages']) {
    const e = infoDisplay[name].domElement;
    out[name] = e.getClientRects().length ? e.innerText : '';
  }
  return out;
}"""


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def referee_dir(session: Path) -> Path | None:
    """The folder that holds the referee's files, whichever of the two layouts was given."""
    for candidate in (session / "referee", session):
        if (candidate / "episodes.jsonl").is_file() and (candidate / "session.json").is_file():
            return candidate
    return None


def pad4(value: float) -> str:
    """Upstream ``updateBoxInt(name, value, 4)``: floor, then left-pad with zeros (a minus sign counts as a digit)."""
    return str(math.floor(value)).rjust(4, "0")


def last_redraw(referee_log: list[dict[str, Any]], episode: int) -> dict[str, Any] | None:
    """The last recorded frame of ``episode`` on which the game redrew its numbers."""
    last = None
    for record in referee_log:
        if record.get("episode") != episode:
            continue
        frames = [record["start_state"]] if record.get("event") == "reset" else \
            list(record.get("ticks") or []) + list(record.get("settle_ticks") or [])
        for state in frames:
            if state["counter"] % HUD_REFRESH_FRAMES == 0:
                last = state
    return last


def _squash(text: Any) -> str:
    return " ".join(str(text).split())


def whole_number(text: str) -> int | None:
    try:
        return int(text)
    except ValueError:
        return None


def inside_session(target: Path, session: Path, ref: Path) -> bool:
    """Whether ``target`` lies in the session folder, also when only its ``referee`` folder was named."""
    ref = ref.resolve()
    roots = [session.resolve(), ref.parent if ref.name.lower() == "referee" else ref]
    return any(parent.exists() and parent.samefile(root) for parent in target.resolve().parents for root in roots)


def compare_episode(episode: dict[str, Any], hud: dict[str, str], redraw: dict[str, Any] | None) -> list[str]:
    """Plain-language disagreements between one recorded episode and the HUD text; empty means they agree."""
    problems = []
    outcome, shown = episode["outcome"], _squash(hud["messages"])
    if shown != _squash(episode["native_message"]):
        problems.append(f"screen message {shown!r}, recorded message {_squash(episode['native_message'])!r}")
    if outcome == TIMEOUT_OUTCOME:
        wrong = [w for w in OUTCOME_WORDS.values() if w in shown.upper()]
        # "Out of Fuel" is also a warning while still flying; only the game-over text is a terminal message
        if [w for w in wrong if w != "OUT OF FUEL"] or "GAME OVER" in shown.upper():
            problems.append(f"recorded as a timeout, but the screen shows an ending: {shown!r}")
    elif outcome not in OUTCOME_WORDS:
        problems.append(f"unknown recorded outcome {outcome!r}")
    else:
        if OUTCOME_WORDS[outcome] not in shown.upper():
            problems.append(f"recorded outcome {outcome!r}, but the screen shows {shown!r}")
        points = [int(n) for n in re.findall(r"(?<![\w.,-])(\d+) POINTS\b", shown.upper())]
        if outcome.startswith("landed") and points != [episode["native_score"]]:
            problems.append(f"recorded score {episode['native_score']}, but the screen shows {shown!r}")
    score_differs = whole_number(hud["score"]) != episode["native_score"]
    native_problem = f"score: screen {hud['score']!r}, recorded final score {episode['native_score']!r}"
    if redraw is None:
        if score_differs:
            problems.append(native_problem)
        return problems + ["no recorded frame on which the game redrew its numbers"]
    for name, key, value in (("score", "score", redraw["score"]), ("fuel", "fuel", redraw["fuel"]),
                             ("altitude", "alt", max(0, redraw["altitude"]))):
        if hud[key].strip() != pad4(value):
            problems.append(f"{name}: screen {hud[key]!r}, recorded {pad4(value)!r}")
    if score_differs and not any(p.startswith("score:") for p in problems):
        problems.append(native_problem)
    for name, key, value in (("X velocity", "horizSpeed", redraw["vx"]), ("Y velocity", "vertSpeed", redraw["vy"])):
        expected = math.floor(value * VELOCITY_SCALE)
        if whole_number(hud[key]) != expected:      # the game may leave its initial "000" up for zero
            problems.append(f"{name}: screen {hud[key]!r}, recorded {expected}")
    return problems


def compare(episodes: list[dict[str, Any]], referee_log: list[dict[str, Any]], hud_by_screenshot: dict[str, dict[str, str]],
            receipt: dict[str, Any]) -> dict[str, Any]:
    rows = []
    for e in episodes:
        hud = hud_by_screenshot.get(e["end_screenshot_sha256"])
        problems = (["the replay did not reproduce this episode's final screenshot, so its screen text is unknown"]
                    if hud is None else compare_episode(e, hud, last_redraw(referee_log, e["episode"])))
        rows.append({"episode": e["episode"], "outcome": e["outcome"], "hud": hud, "agrees": not problems,
                     "problems": problems})
    reproduced = receipt.get("reproduced") is True
    return {"schema": SCHEMA, "replay_reproduced": reproduced, "episodes_checked": len(rows), "episodes": rows,
            "ok": reproduced and bool(rows) and all(r["agrees"] for r in rows), "replay_receipt": receipt}


def replay_and_read_hud(ref: Path) -> tuple[dict[str, Any], dict[str, dict[str, str]]]:
    """Run the repository's replay on a temporary copy; return its receipt and the HUD text by screenshot hash."""
    import hashlib

    from rewardbench.blindplay import referee as referee_mod, replay as replay_mod

    seen: dict[str, dict[str, str]] = {}

    class HudReadingReferee(referee_mod.Referee):
        def screenshot(self) -> bytes:
            png = super().screenshot()
            seen[hashlib.sha256(png).hexdigest()] = self.page.evaluate(_HUD_JS)
            return png

    with tempfile.TemporaryDirectory(prefix="hud-agreement-") as tmp:
        copy = Path(tmp) / "referee"
        shutil.copytree(ref, copy, ignore=shutil.ignore_patterns("replays"))
        with mock.patch.object(referee_mod, "Referee", HudReadingReferee):
            receipt = dict(replay_mod.replay(copy))
    receipt.update(original=str(ref), replay="(temporary copy, discarded)")
    return receipt, seen


def check(ref: Path) -> dict[str, Any]:
    try:
        receipt, seen = replay_and_read_hud(ref)
    except Exception as exc:  # noqa: BLE001 - a damaged session can fail anywhere; that is itself the finding
        receipt, seen = {"reproduced": False, "error": f"{type(exc).__name__}: {str(exc)[:500]}"}, {}
    try:
        episodes, log = read_jsonl(ref / "episodes.jsonl"), read_jsonl(ref / "referee.jsonl")
    except (OSError, ValueError) as exc:   # cut off by a crash: nothing in it can be confirmed
        return compare([], [], {}, {"reproduced": False, "error": f"damaged record: {exc}"})
    return compare(episodes, log, seen, receipt)


def render_text(result: dict[str, Any]) -> str:
    out = [f"replay reproduced every screenshot and frame: {'yes' if result['replay_reproduced'] else 'NO'}"]
    if "error" in result["replay_receipt"]:
        out.append(f"  replay error: {result['replay_receipt']['error']}")
    for r in result["episodes"]:
        out.append(f"episode {r['episode']}: {r['outcome']} - {'screen agrees' if r['agrees'] else 'DISAGREES'}")
        out += [f"  {p}" for p in r["problems"]]
    if not result["episodes"]:
        out.append("no finished episode to check")
    out.append(f"result: {'OK' if result['ok'] else 'NOT OK'} (bookkeeping check only; not a result about any player)")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("session", type=Path)
    parser.add_argument("--json", type=Path, default=None, help="also write the full result to this new file")
    args = parser.parse_args(argv)
    ref = referee_dir(args.session)
    if ref is None:
        print(f"not a recorded blind-play session: {args.session}", file=sys.stderr)
        return 2
    if args.json is not None:
        target = args.json.resolve()
        if target.exists() or inside_session(target, args.session, ref):
            print("--json must name a new file outside the session folder", file=sys.stderr)
            return 2
    result = check(ref)
    if args.json is not None:
        args.json.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(render_text(result))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
