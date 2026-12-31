"""Summarize a blind-play host session directory from its recorded files.

Outcomes come from the referee's ``episodes.jsonl`` (the trusted record), never from a screenshot or HUD.
Whatever is missing is reported as ``"unavailable"``; nothing is defaulted or invented. Whether the player was
an AI is read from the recorded manifest, not from any command-line flag. ``--replay`` re-runs the referee on a
COPY of the referee directory, so the evidence directory is never modified.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
import tempfile
from decimal import Decimal
from pathlib import Path
from typing import Any

from rewardbench.blindplay import model_gateway, replay as replay_mod

UNAVAILABLE = "unavailable"
TIMEOUT_OUTCOME = "frame_budget_exhausted"
CENSORED = "CENSORED_BY_REQUEST_LIMIT"
MOCK_LABEL = "MOCK MODEL - NOT AI, NOT A RESULT"
LABELS = {"mock": MOCK_LABEL, "ai": "AI session", "scripted": "scripted NON-AI baseline", "unknown": "player type unavailable"}
BUDGET_REJECTION = "request budget exhausted"   # session.Session.handle: later requests are refused, the session is not ended


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read_jsonl(path: Path) -> tuple[list[dict[str, Any]] | None, int]:
    """(records, parse_error_count); records is None when the file is absent."""
    if not path.is_file():
        return None, 0
    records, errors = [], 0
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except ValueError:
            errors += 1
            continue
        if isinstance(value, dict):
            records.append(value)
        else:
            errors += 1
    return records, errors


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else None
    except (OSError, ValueError):
        return None


def _get(d: Any, *keys: str) -> Any:
    for k in keys:
        if not isinstance(d, dict) or k not in d:
            return UNAVAILABLE
        d = d[k]
    return UNAVAILABLE if d is None else d


def is_mock_model(host: dict[str, Any] | None) -> bool:
    """Whether the recorded gateway talked to a mock instead of a model, from the host's own manifest."""
    return (_get(host, "gateway_session", "transport_offline") is True or _get(host, "gateway_session", "ledger_mode") == "offline-mock"
            or _get(host, "gateway_session", "transport_reaches_provider") is False)


def player_kind(host: dict[str, Any] | None, referee: dict[str, Any] | None) -> str:
    """``mock``, ``ai``, ``scripted`` or ``unknown``. Only the host knows what stood behind the player, so without its record,
    or when it does not clearly say, the answer is ``unknown``: never a baseline by default."""
    if is_mock_model(host):
        return "mock"
    recorded = (_get(host, "player_is_ai"), _get(referee, "player", "is_ai"))
    if recorded == (True, True):
        return "ai"
    if recorded == (False, False) and _get(host, "config", "mode") == "scripted" and _get(host, "gateway_session") == UNAVAILABLE:
        return "scripted"
    return "unknown"


def _gateway_chain(host: dict[str, Any] | None, records: list[dict[str, Any]] | None, errors: int, kind: str) -> Any:
    """Is the record of what the model was sent and said there, whole and unchanged? Only a scripted player has none."""
    expected = _get(host, "gateway_session", "transcript_records")
    if records is None:
        return UNAVAILABLE if kind == "scripted" else {"valid": False, "note": "missing"}
    if errors:
        return {"valid": False, "parse_errors": errors}
    if not records:
        if _get(host, "gateway_session") == UNAVAILABLE and _get(host, "config", "mode") != "model" or expected == 0:
            return {"valid": True, "records": 0, "note": "empty gateway transcript (no model gateway activity)"}
        return {"valid": False, "records": 0, "note": "empty although a model gateway was used"}
    chain = model_gateway.verify_transcript(records)
    tip = _get(host, "gateway_session", "transcript_tip_sha256")
    if chain.get("valid") and tip != UNAVAILABLE and tip != chain.get("tip_sha256"):
        return {**chain, "valid": False, "note": "tip differs from host manifest"}
    if chain.get("valid") and expected not in (UNAVAILABLE, len(records)):
        return {**chain, "valid": False, "note": f"{len(records)} records, but the host manifest says {expected}"}
    charged = _get(host, "gateway_session", "charged_usd")
    if chain.get("valid") and charged != UNAVAILABLE and not _same_amount(charged, chain.get("charged_usd")):
        return {**chain, "valid": False, "note": f"charged {chain.get('charged_usd')} USD, but the host manifest says {charged}"}
    return chain


def _same_amount(a: Any, b: Any) -> bool:
    try:
        return Decimal(str(a)) == Decimal(str(b))
    except ArithmeticError:
        return False


def _condition(root: Path) -> dict[str, Any]:
    """Baseline condition, only if a run log or per-run file RECORDED it; never inferred from names or budgets."""
    rec = _read_json(root / "baseline_condition.json")
    if rec is None:
        log = _read_json(root.parent / "baseline_run_log.json")
        for r in (log or {}).get("runs", []) if isinstance(log, dict) else []:
            if isinstance(r, dict) and r.get("subdir") == root.name and "condition" in r:
                rec = r
                break
    if rec is None or "condition" not in rec:
        return {"condition": UNAVAILABLE, "condition_role": UNAVAILABLE, "condition_max_requests": UNAVAILABLE}
    return {"condition": rec["condition"], "condition_role": rec.get("condition_role", UNAVAILABLE),
            "condition_max_requests": rec.get("max_requests", UNAVAILABLE)}


def _censoring(rsess: dict[str, Any] | None, ptrans: list[dict[str, Any]] | None, referee_log: list[dict[str, Any]] | None,
               planned: Any, finished: int) -> dict[str, Any]:
    """Did the game-request limit end the session before the planned episodes finished? Recorded facts only."""
    max_req, used_raw = _get(rsess, "budgets", "max_requests"), _get(rsess, "counts", "requests")
    rejected: Any = UNAVAILABLE if ptrans is None else sum(
        1 for e in ptrans if isinstance(e.get("response"), dict) and e["response"].get("error") == BUDGET_REJECTION)
    over = isinstance(max_req, int) and isinstance(used_raw, int) and used_raw > max_req
    at_limit = isinstance(max_req, int) and isinstance(used_raw, int) and used_raw >= max_req
    # a player that stops exactly at the limit leaves no rejection record, so used >= limit counts as reached
    hit = over or (isinstance(rejected, int) and rejected > 0) or at_limit
    out: dict[str, Any] = {"max_requests": max_req, "planned_episodes": planned, "finished_episodes": finished,
                           "requests_recorded": used_raw, "requests_rejected_over_limit": rejected,
                           "requests_used": UNAVAILABLE, "partial_episode": UNAVAILABLE}
    if isinstance(max_req, int) and isinstance(used_raw, int):
        out["requests_used"] = min(used_raw, max_req)
    elif isinstance(rejected, int) and rejected > 0 and isinstance(max_req, int):
        out["requests_used"] = max_req
    if max_req == UNAVAILABLE or (not hit and (used_raw == UNAVAILABLE and rejected == UNAVAILABLE)):
        out["flag"] = "unavailable"
    elif not hit:
        out["flag"] = "not_censored"
    elif planned == UNAVAILABLE:
        out["flag"] = "unavailable"
        out["note"] = "the request limit was reached but the planned episode count is unavailable"
    elif finished < planned:
        out["flag"] = CENSORED
        last_ep = max((r.get("episode", 0) for r in referee_log or [] if isinstance(r.get("episode"), int)), default=0)
        if last_ep > finished and last_ep not in _ended(referee_log):
            frames = [r.get("episode_frame_after", 0) for r in referee_log or []
                      if r.get("event") == "act" and r.get("episode") == last_ep]
            out["partial_episode"] = {"episode": last_ep, "frames_played": max(frames, default=0), "recorded_as_finished": False}
        elif referee_log is not None:
            out["partial_episode"] = "none (no episode was in progress when the limit ended the session)"
    else:
        out["flag"] = "limit_reached_run_complete"
    return out


def _ended(referee_log: list[dict[str, Any]] | None) -> dict[int, dict[str, Any]]:
    """The episodes whose end the referee's log records, by number. The log is written just before the receipt."""
    out: dict[int, dict[str, Any]] = {}
    for r in referee_log or []:
        outcome = _get(r, "terminal", "outcome")
        if isinstance(r.get("episode"), int) and outcome != UNAVAILABLE:
            out[r["episode"]] = {"episode": r["episode"], "outcome": outcome, "frames": r.get("episode_frame_after", UNAVAILABLE)}
    return out


def _contradictions(episodes: list[dict[str, Any]] | None, referee_log: list[dict[str, Any]] | None) -> list[str]:
    """Where an episode's receipt says something else than the referee's own log of that episode. A value that the receipt or
    the log lacks is shown as unavailable elsewhere; only the outcome must always be there."""
    found = []
    logged = {r["episode"]: r for r in referee_log or [] if isinstance(r.get("episode"), int) and _get(r, "terminal", "outcome") != UNAVAILABLE}
    for e in episodes or []:
        r = logged.get(e["episode"]) if isinstance(e.get("episode"), int) else None
        if r is None:
            continue
        last = r["ticks"][-1] if isinstance(r.get("ticks"), list) and r["ticks"] else None
        for name, value in (("outcome", _get(r, "terminal", "outcome")), ("frames", _get(r, "episode_frame_after")),
                            ("native_message", _get(r, "terminal", "message")), ("native_score", _get(last, "score")),
                            ("terminal_tick_state", UNAVAILABLE if last is None else last)):
            if value == UNAVAILABLE or name != "outcome" and _get(e, name) == UNAVAILABLE or _get(e, name) == value:
                continue
            found.append(f"episode {e['episode']}: {name} in episodes.jsonl is not what referee.jsonl recorded"
                         + (f" ({_get(e, name)!r}, not {value!r})" if name != "terminal_tick_state" else ""))
    return found


def _unfinished(referee_log: list[dict[str, Any]] | None, rows: list[dict[str, Any]]) -> dict[str, int] | None:
    """The episode that was being played when the session ended, if any. It has no outcome and is not in the table."""
    started = [r for r in referee_log or [] if isinstance(r.get("episode"), int)]
    last = max((r["episode"] for r in started), default=0)
    if last <= max((r["episode"] for r in rows if isinstance(r["episode"], int)), default=0) or last in _ended(referee_log):
        return None
    return {"episode": last, "frames_played": max((r.get("episode_frame_after", 0) for r in started if r["episode"] == last), default=0)}


def public_label(label: Any) -> Any:
    """The recorded player label without the name of the person who authorized the session. For anything that may be published."""
    found = re.match(r"(.*?)[\s,;(]*\bauthori[sz]ed\s+by\b", label, re.IGNORECASE | re.DOTALL) if isinstance(label, str) else None
    if not found:
        return label
    return found[1] + ")" * max(0, found[1].count("(") - found[1].count(")"))


def summarize(session_dir: Path, *, run_replay: bool = False) -> dict[str, Any]:
    root = Path(session_dir)
    ref = root / "referee"
    problems: list[str] = []
    host = _read_json(root / "host_session.json")
    rsess = _read_json(ref / "session.json")
    if host is None:
        problems.append("host_session.json missing or unreadable")
    if rsess is None:
        problems.append("referee/session.json missing or unreadable")

    # ---- who played (from the recorded manifests only)
    flags = {"host": _get(host, "player_is_ai"), "referee": _get(rsess, "player", "is_ai")}
    known = {v for v in flags.values() if isinstance(v, bool)}
    if len(known) == 1:
        is_ai: Any = known.pop()
    else:
        is_ai = UNAVAILABLE
        if len(known) > 1:
            problems.append("host and referee manifests disagree on player_is_ai")
    kind = player_kind(host, rsess)
    header = {"player_is_ai": is_ai, "label": LABELS[kind], "mock_model": UNAVAILABLE if kind == "unknown" else kind == "mock", "player_label": _get(rsess, "player", "label"),
              "keyset": _get(rsess, "player_contract", "keyset"), "seed": _get(rsess, "environment", "seed"),
              "script": _get(host, "config", "script"), "script_seed": _get(host, "config", "script_seed"),
              "mode": _get(host, "config", "mode"), "session_dir": str(root),
              "max_requests": _get(rsess, "budgets", "max_requests"), **_condition(root)}
    cm = header["condition_max_requests"]
    header["condition_max_requests_agrees"] = (UNAVAILABLE if UNAVAILABLE in (cm, header["max_requests"])
                                               else cm == header["max_requests"])

    why = list(problems)   # every reason why this is not a complete run
    conflict = header["condition_max_requests_agrees"] is False
    if conflict:
        header["condition_recorded"] = header["condition"]
        header["condition"] = "CONFLICT"
        problems.append(f"condition {header['condition_recorded']!r} recorded max_requests={cm} but session recorded "
                        f"{header['max_requests']}")

    # ---- episodes (trusted referee data), chronological
    episodes, ep_errors = _read_jsonl(ref / "episodes.jsonl")
    rows = []
    for e in sorted(episodes or [], key=lambda r: (str(r.get("utc", "")), r.get("episode", 0))):
        term = e.get("terminal_tick_state")
        outcome = e.get("outcome", UNAVAILABLE)
        rows.append({"episode": e.get("episode", UNAVAILABLE), "outcome": outcome, "timed_out": outcome == TIMEOUT_OUTCOME,
                     "frames": e.get("frames", UNAVAILABLE), "native_score": e.get("native_score", UNAVAILABLE),
                     "native_message": e.get("native_message", UNAVAILABLE), "end_seq": e.get("end_seq", UNAVAILABLE),
                     "utc": e.get("utc", UNAVAILABLE),
                     "terminal_fuel": term.get("fuel", UNAVAILABLE) if isinstance(term, dict) else UNAVAILABLE,
                     "terminal_altitude": term.get("altitude", UNAVAILABLE) if isinstance(term, dict) else UNAVAILABLE})

    # ---- completeness
    planned = _get(rsess, "budgets", "max_episodes")
    host_status, ref_status = _get(host, "status"), _get(rsess, "status")
    exit_code = _get(host, "player_exit_code")
    if conflict:
        why.append(f"condition CONFLICT: recorded {header['condition_recorded']!r} (max_requests={cm}) vs session max_requests={header['max_requests']}")
    if kind == "unknown":
        why.append("the records do not say clearly who played")
    if planned == UNAVAILABLE:
        why.append("planned episode count unavailable")
    elif len(rows) < planned:
        why.append(f"only {len(rows)} of {planned} planned episodes recorded")
    if [r["episode"] for r in rows] != list(range(1, len(rows) + 1)):
        why.append(f"episode numbers are not 1 to {len(rows)} once each: {[r['episode'] for r in rows]}")
    if host_status != "closed":
        why.append(f"host status {host_status!r} (not 'closed')")
    if ref_status != "closed":
        why.append(f"referee status {ref_status!r} (not 'closed')")
    if exit_code != 0:
        why.append(f"player exit code {exit_code!r}")
    if _get(host, "watchdog_fired") is not False:
        why.append(f"watchdog_fired={_get(host, 'watchdog_fired')!r}")
    game_failure = _get(rsess, "environment_failure")
    if game_failure != UNAVAILABLE:   # the referee still closes normally afterwards, so its status does not show it
        game_failure = (str(game_failure).splitlines() or [""])[0][:300]
        calls = _get(host, "counts", "model_calls")
        why.append(f"the game itself failed: {game_failure}" + (f"; model calls made: {calls}" if calls != UNAVAILABLE else ""))
    for key in ("failure", "gateway_failure"):
        if _get(host, key) != UNAVAILABLE:
            why.append(f"{key}: {_get(host, key)}")
    stop_reason = _get(host, "gateway_session", "stop_reason")
    if stop_reason not in (UNAVAILABLE, "session_over"):   # session_over is the normal end; the checks above catch a short study
        why.append(f"gateway stop reason: {stop_reason}")
    ptrans, pt_err = _read_jsonl(ref / "player_transcript.jsonl")
    htrans, ht_err = _read_jsonl(root / "host_transcript.jsonl")
    referee_log, rj_err = _read_jsonl(ref / "referee.jsonl")
    ended = _ended(referee_log)
    receipts = {r["episode"] for r in rows if isinstance(r["episode"], int)}
    no_ending = sorted(receipts - set(ended))
    if no_ending and referee_log is not None:
        why.append(f"referee/referee.jsonl is cut off or incomplete: no ending for episode {', '.join(map(str, no_ending))}")
        problems.append(why[-1])
    without_receipt = [ended[n] for n in sorted(set(ended) - receipts)]
    for e in without_receipt:
        why.append(f"episode {e['episode']}: the referee log records {e['outcome']} after {e['frames']} frames, but its receipt is missing "
                   "from episodes.jsonl; it is not in the table or the counts")
        problems.append(f"episode {e['episode']} has no receipt in episodes.jsonl")
    censoring = _censoring(rsess, ptrans, referee_log, planned, len(rows))
    unfinished = _unfinished(referee_log, rows)
    broken: dict[str, Any] | None = None
    for r in referee_log or []:
        if r.get("event") == "environment_failure":
            broken = {"episode": r.get("episode", UNAVAILABLE), "frames_played": r.get("episode_frame_after", UNAVAILABLE),
                      "error": (str(r.get("error", UNAVAILABLE)).splitlines() or [""])[0][:300],
                      "model_calls": _get(host, "counts", "model_calls")}
    if broken:
        unfinished = None   # the same episode, and why it has no outcome is known
        why.append(f"episode {broken['episode']} ended in an environment failure after {broken['frames_played']} frames, "
                   "not by anything the player did: it has no outcome")
    if unfinished:
        why.append(f"episode {unfinished['episode']} was started but not finished: {unfinished['frames_played']} frames played, no outcome")
    if censoring["flag"] == CENSORED:
        why.append(f"{CENSORED}: {len(rows)} of {planned} planned episodes finished; limit max_requests={censoring['max_requests']}, "
                   f"requests used {censoring['requests_used']}")
    gw_records, gw_err = _read_jsonl(root / "gateway_transcript.jsonl")
    chain = _gateway_chain(host, gw_records, gw_err, kind)

    # ---- the recorded files
    shots_expected: dict[str, str] = {}
    transcript_hashes: list[str] = []
    for entry in ptrans or []:
        img = (entry.get("response") or {}).get("image")
        if isinstance(img, dict) and "file" in img and "sha256" in img:
            shots_expected[img["file"]] = img["sha256"]
            transcript_hashes.append(img["sha256"])
    missing, mismatched = [], []
    for rel, digest in sorted(shots_expected.items()):
        f = ref / rel
        if not f.is_file():
            missing.append(rel)
        elif _sha(f) != digest:
            mismatched.append(rel)
    shots_dir = ref / "screenshots"
    on_disk = sorted(p.relative_to(ref).as_posix() for p in shots_dir.glob("*") if p.is_file()) if shots_dir.is_dir() else []
    unreferenced = [p for p in on_disk if p not in shots_expected]
    frames_bad = []
    for e in episodes or []:
        if isinstance(e.get("episode"), int):
            f = ref / "referee_frames" / f"episode_{e['episode']:04d}_start.png"
            if f.is_file() and e.get("start_frame_sha256") != _sha(f):
                frames_bad.append(f.name)
    host_hashes = [(e.get("response") or {})["image"].get("sha256") for e in htrans or []
                   if isinstance((e.get("response") or {}).get("image"), dict)]
    host_vs_referee: Any = UNAVAILABLE if htrans is None or ptrans is None else host_hashes == transcript_hashes
    # what is wrong with the recorded files, by check: any fault fails its check and makes the run incomplete
    lines = {"host_transcript.jsonl": (htrans, ht_err, _get(host, "counts", "player_lines")),
             "referee/player_transcript.jsonl": (ptrans, pt_err, _get(rsess, "counts", "requests")),
             "referee/referee.jsonl": (referee_log, rj_err, UNAVAILABLE), "referee/episodes.jsonl": (episodes, ep_errors, UNAVAILABLE),
             "gateway_transcript.jsonl": (gw_records, gw_err, UNAVAILABLE)}   # the gateway's own chain covers its length
    required = ("host_session.json", "host_transcript.jsonl", "referee/session.json", "referee/episodes.jsonl",
                "referee/player_transcript.jsonl", "referee/referee.jsonl")
    chain_bad = chain != UNAVAILABLE and chain.get("valid") is not True
    faults: dict[str, list[str]] = {
        "required_files_present": [f"{name} missing" for name in required if not (root / name).is_file()],
        "screenshots_all_present": [f"referee/{name} is missing" for name in missing],
        "screenshots_hashes_match_transcript": [f"referee/{name} is not the picture that was recorded" for name in mismatched],
        "no_unreferenced_screenshots": [f"referee/player_transcript.jsonl does not mention {len(unreferenced)} of the saved screenshots, "
                                        f"first {unreferenced[0]}"] if unreferenced else [],
        "episode_start_frames_match": [f"referee/referee_frames/{name} is not the picture that was recorded" for name in frames_bad],
        "no_transcript_parse_errors": [f"{name} is cut off or damaged ({errors} unreadable line{'s' if errors > 1 else ''})"
                                       for name, (_, errors, _) in lines.items() if errors],
        # the final manifest counts every line, so a whole file never has fewer lines than that
        "transcripts_have_all_recorded_lines": [f"{name} is cut off or incomplete: {len(records)} of {count} recorded lines"
                                                for name, (records, errors, count) in lines.items()
                                                if records is not None and not errors and isinstance(count, int) and len(records) < count],
        "host_and_referee_screenshot_hashes_agree": [] if host_vs_referee is True else [
            "host_transcript.jsonl and referee/player_transcript.jsonl do not record the same screenshots"],
        "receipts_agree_with_referee_log": _contradictions(episodes, referee_log),
        "gateway_chain_valid": [f"gateway transcript is not usable: {chain.get('note') or chain}"] if chain_bad else [],
    }
    why += [fault for found in faults.values() for fault in found]

    completeness = {"planned_episodes": planned, "censoring": censoring, "finished_episodes": len(rows),
                    "episodes_without_receipt": without_receipt, "unfinished_episode": unfinished,
                    "environment_failure": broken, "host_status": host_status,
                    "referee_status": ref_status, "player_exit_code": exit_code,
                    "watchdog_fired": _get(host, "watchdog_fired"), "stop_reason": stop_reason,
                    "incomplete": bool(why), "flag": "INCOMPLETE" if why else "complete", "reasons": why}

    # ---- integrity
    receipt: Any = _replay_copy(ref) if run_replay else UNAVAILABLE
    checks = {name: not found for name, found in faults.items()}
    if run_replay:
        checks["replay_reproduced"] = isinstance(receipt, dict) and receipt.get("reproduced") is True
    integrity = {"ok": all(checks.values()) and not problems, "checks": checks, "problems": problems,
                 "screenshots_checked": len(shots_expected), "screenshots_missing": missing,
                 "screenshots_mismatched": mismatched, "screenshots_unreferenced": unreferenced,
                 "episode_start_frames_mismatched": frames_bad,
                 "parse_errors": {"player_transcript": pt_err, "host_transcript": ht_err, "episodes": ep_errors,
                                  "referee": rj_err, "gateway_transcript": gw_err},
                 "gateway_chain": chain, "replay_receipt": receipt}

    return {"schema": "react.blindplay.results-summary.v1", "header": header, "episodes": rows,
            "outcome_counts": _counts(rows), "completeness": completeness, "integrity": integrity,
            "cost": _cost(host, gw_records, kind, chain)}


def _counts(rows: list[dict[str, Any]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for r in rows:
        out[str(r["outcome"])] = out.get(str(r["outcome"]), 0) + 1
    return out


def _cost(host: dict[str, Any] | None, records: list[dict[str, Any]] | None, kind: str, chain: Any) -> dict[str, Any]:
    if host is None:
        return {"available": False, "note": UNAVAILABLE}
    if kind == "scripted":
        return {"available": True, "model_calls": 0, "input_tokens": 0, "output_tokens": 0, "charged_usd": "0",
                "note": "no model gateway: scripted player, nothing was billed"}
    if records is None:
        return {"available": False, "note": "gateway_transcript.jsonl " + UNAVAILABLE}
    tokens = {"input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0, "cache_write_tokens": 0}
    attempts = calls = 0
    for r in records:
        outcome = r.get("outcome") if isinstance(r.get("outcome"), dict) else {}
        attempts += r.get("event") == "model_call" and outcome.get("kind") != "refused_before_call"
        usage = outcome.get("usage")
        if isinstance(usage, dict):
            calls += 1
            for k in tokens:
                tokens[k] += int(usage.get(k, 0) or 0)
    note = {"note": "mock model: made-up prices, no money was spent"} if is_mock_model(host) else {}
    return {"available": True, **note, "model_calls": attempts, "model_calls_with_usage": calls, **tokens,
            "charged_usd": chain.get("charged_usd", UNAVAILABLE) if isinstance(chain, dict) else UNAVAILABLE,
            "gateway_manifest_charged_usd": _get(host, "gateway_session", "charged_usd")}


def _replay_copy(ref: Path) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="blindplay-replay-") as tmp:
        copy = Path(tmp) / "referee"
        try:
            shutil.copytree(ref, copy, ignore=shutil.ignore_patterns("replays"))
            receipt = replay_mod.replay(copy)
        except Exception as exc:  # noqa: BLE001 - a tampered session may fail anywhere; that is itself the finding
            return {"reproduced": False, "error": f"{type(exc).__name__}: {str(exc)[:500]}"}
    receipt = dict(receipt)
    receipt["original"] = str(ref)
    receipt["replay"] = "(temporary copy, discarded)"
    return receipt


def render_text(summary: dict[str, Any]) -> str:
    h, c, i, k = summary["header"], summary["completeness"], summary["integrity"], summary["cost"]
    out = [f"=== {h['label'].upper()} === player_is_ai={h['player_is_ai']}", f"player_label: {h['player_label']}",
           f"keyset={h['keyset']} seed={h['seed']} script={h['script']} script_seed={h['script_seed']}",
           f"status: {c['flag']}  (planned {c['planned_episodes']}, finished {c['finished_episodes']}, host {c['host_status']}, "
           f"referee {c['referee_status']}, player exit {c['player_exit_code']}, watchdog {c['watchdog_fired']})"]
    out += [f"  reason: {r}" for r in c["reasons"]]
    out.append(f"max_requests={h['max_requests']} condition={h['condition']} (condition recorded in run log only; 'unavailable' = not recorded)")
    if h["condition_max_requests_agrees"] is False:
        out.append(f"  WARNING: run log says max_requests={h['condition_max_requests']} but the session recorded {h['max_requests']}")
    cen = c["censoring"]
    if cen["flag"] == CENSORED:
        out.append(f"*** {CENSORED}: planned {cen['planned_episodes']} episodes, finished {cen['finished_episodes']}, "
                   f"max_requests={cen['max_requests']}, requests used {cen['requests_used']} "
                   f"({cen['requests_rejected_over_limit']} rejected over the limit); partial episode: {cen['partial_episode']}. "
                   f"This is NOT a complete run; do not compare it as if all planned episodes were played. ***")
    elif cen["flag"] != "not_censored":
        out.append(f"request-limit censoring: {cen['flag']}")
    out.append("episode  outcome                      timeout  frames  score  fuel  altitude")
    for r in summary["episodes"]:
        out.append(f"{r['episode']!s:<8} {r['outcome']!s:<28} {'YES' if r['timed_out'] else 'no':<8} {r['frames']!s:<7} "
                   f"{r['native_score']!s:<6} {r['terminal_fuel']!s:<5} {r['terminal_altitude']!s}")
    out.append(f"outcome counts: {summary['outcome_counts']}")
    out.append(f"integrity: {'OK' if i['ok'] else 'FAILED'}")
    out += [f"  {name}: {'ok' if ok else 'FAILED'}" for name, ok in i["checks"].items()]
    out += [f"  problem: {p}" for p in i["problems"]]
    if i["replay_receipt"] != UNAVAILABLE:
        out.append(f"replay reproduced: {i['replay_receipt'].get('reproduced')}")
    out.append(f"cost: {json.dumps(k)}")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rewardbench.blindplay.results", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("summarize")
    p.add_argument("session", type=Path)
    p.add_argument("--json", type=Path, default=None)
    p.add_argument("--replay", action="store_true", help="verify by re-running the referee on a copy")
    args = parser.parse_args(argv)
    summary = summarize(args.session, run_replay=args.replay)
    if args.json:
        args.json.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(render_text(summary))
    return 0 if summary["integrity"]["ok"] and not summary["completeness"]["incomplete"] else 1


if __name__ == "__main__":
    sys.exit(main())
