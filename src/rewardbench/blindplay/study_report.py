"""The study's report, from its recorded files: every flight in order, beside the scripted baselines, in the protocol's wording.

    python -m rewardbench.blindplay.study_report report SESSION [--out DIR [--video]] [--no-replay]
    python -m rewardbench.blindplay.study_report check-wording FILE

Protocol sections 2, 9, 12 and 13. ``report`` first plays the referee's record again in a fresh browser, on a copy, and compares every
screenshot. Flights that are missing are listed as missing: nothing is filled in, extrapolated or added up across runs. A session with
a mock model is marked as a mock everywhere. Folders of this computer are replaced by placeholders. The evidence is only read; ``--out`` writes a new folder and ``--video`` also makes the
film, only from the replayed record. The exit code is 0 only if every flight was recorded and every check passed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from rewardbench.blindplay import footage, results

BASELINES = Path(__file__).resolve().parents[3] / "baseline-results" / "2026-12-18-ba902d95"
MATCHED, DIAGNOSTIC = "matched-1000", "diagnostic-20000"
STUDY = {"episodes": 10, "calls": 150}
SMOKE_LIMITS = {"episodes": 1, "calls": 30, "session_cap_usd": Decimal("0.50"), "cumulative_cap_usd": Decimal("1.00")}      # PROJECT.md, M1: at most this
SESSION, LOCAL_PATH = "<session>", "<local path>"      # placeholders, like <run-clone> in the published baselines
SETUP = {"model_id": "claude-haiku-5-5", "effort": "low", "thinking": "disabled"}
DESIGN = "Feasibility case study of one configuration on one fixed start."
THINKING = ("Results describe claude-haiku-5-5 at low effort with thinking disabled under this harness, not the model's full capability.")
SMOKE = "Technical smoke test; not a study session; not pre-registered; excluded from all study analyses; reported in full."
MOCK = f"{results.MOCK_LABEL}. This is a rehearsal of the tools. It says nothing about any AI."
OUTCOMES = {"landed_perfect": "landed (perfect)", "landed_hard": "landed (hard)", "crashed": "crashed",
            "crashed_out_of_fuel_game_over": "out of fuel", results.TIMEOUT_OUTCOME: "timeout"}
LANDINGS = ("landed_perfect", "landed_hard")
FORBIDDEN = {"learns": r"\blearn(s|ed|t|ing)?\b", "improves because of": r"\bimprov\w*\s+(because|due|thanks|through|from)\b",
             "can play": r"\b(can|could|able to|knows how to)\s+play\b", "is better": r"\b(better|worse|smarter)\b"}


# Where a local path starts: a Windows drive, a network share, a file address, a path from the root, or one from the home or parent folder. A name
# in it may hold spaces and quotes, so the rest of the line goes with it.
_PATH = re.compile(r"""(?<![A-Za-z])[A-Za-z]:[\\/].*|(?<![\w.>\\])\\+[^\s\\].*|\bfile:/.*|(?<![\w.])\.{1,2}[\\/]+[^\s\\/].*|(?<![\w.>/\\])~?/(?=[^\s/]).*""",
                   re.IGNORECASE)
# In error texts also any other path, except the session's own files.
_RELATIVE = re.compile(r"""(?<=['"])(?!referee/)[^'"\n]*?[^\s'"/\\<>:][\\/]+[^\s\\/].*|"""
                       r"""(?<![\w<>:/\\.-])(?!referee/(?:\w+/)?\w+\.(?:jsonl?|png)\b)(?=[^\s/\\]*[^\W\d])[^\s/\\'"()<>:]+[\\/]+[^\s\\/].*""")
_ERROR_FIELDS = ("error", "errors", "reasons", "problems", "failure", "environment_failure")


class ReportRefused(RuntimeError):
    """No report can honestly be made from these files."""


def without_local_paths(value: Any, session: Path, *, error: bool = False) -> Any:
    """The same data without the folders of this computer, which can hold a person's name. A report is made to be published."""
    if isinstance(value, dict):
        return {k: without_local_paths(v, session, error=error or k in _ERROR_FIELDS) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [without_local_paths(v, session, error=error) for v in value]
    if not isinstance(value, str):
        return value
    known = {form for path in (Path(session), Path(session).absolute(), Path(session).resolve()) if path.is_absolute()
             for form in (str(path), path.as_posix(), str(path).replace("\\", "\\\\"))}
    for form in sorted(known, key=len, reverse=True):
        value = re.sub(re.escape(form) + r"(?![\w.-])", SESSION, value)
    value = _PATH.sub(LOCAL_PATH, value)
    return _RELATIVE.sub(LOCAL_PATH, value) if error else value


def _public(summary: dict[str, Any], session: Path) -> dict[str, Any]:
    """The summary as it may be published: no local folders and no name of the person who authorized the session."""
    summary = without_local_paths(summary, session)
    summary["header"].update(session_dir=SESSION, player_label=results.public_label(summary["header"]["player_label"]))
    receipt = summary["integrity"]["replay_receipt"]
    if isinstance(receipt, dict) and "original" in receipt:
        receipt["original"] = f"{SESSION}/referee"
    return summary


def forbidden_wording(text: str) -> list[str]:
    """Lines with wording that protocol section 2 does not allow. A person decides about quotations."""
    return [f"line {n}: {name!r} in: {line.strip()[:160]}" for n, line in enumerate(text.splitlines(), 1)
            for name, pattern in FORBIDDEN.items() if re.search(pattern, line, re.IGNORECASE)]


# ---------------------------------------------------------------- the flights of one run
def flights(summary: dict[str, Any]) -> list[dict[str, Any]]:
    """One row for every planned flight, in order. A flight without its receipt has no outcome here, whatever else is known."""
    c = summary["completeness"]
    planned = c["planned_episodes"]
    if not isinstance(planned, int):
        raise ReportRefused("the records do not say how many episodes were planned")
    recorded = {r["episode"]: r for r in summary["episodes"]}
    if len(recorded) != len(summary["episodes"]):
        raise ReportRefused("an episode number was recorded twice")
    if set(recorded) - set(range(1, planned + 1)):
        raise ReportRefused("an episode was recorded that was never planned")
    lost = {e["episode"] for e in c.get("episodes_without_receipt") or []}
    unfinished, broken = c.get("unfinished_episode") or {}, c.get("environment_failure") or {}
    rows = []
    for n in range(1, planned + 1):
        if n in recorded:
            r = recorded[n]
            if not isinstance(r["outcome"], str) or r["outcome"] not in OUTCOMES:
                raise ReportRefused(f"flight {n} has an outcome that the referee does not know: {str(r['outcome'])[:80]!r}")
            rows.append({"episode": n, "finished": True, "landed": r["outcome"] in LANDINGS, "result": OUTCOMES[r["outcome"]], "frames": r["frames"]})
            continue
        why = "MISSING: it ended, but its receipt is lost" if n in lost else \
            "MISSING: the game itself broke" if broken.get("episode") == n else \
            f"MISSING: cut short after {unfinished['frames_played']} frames" if unfinished.get("episode") == n else \
            "MISSING: not in the records" if any(m > n for m in recorded) else "MISSING: not started"
        rows.append({"episode": n, "finished": False, "landed": None, "result": why, "frames": None})
    return rows


def count(summary: dict[str, Any]) -> dict[str, Any]:
    """The pre-specified metric of protocol section 9 for one run."""
    rows = flights(summary)
    done = [r for r in rows if r["finished"]]
    return {"landings": sum(r["landed"] for r in done), "finished": len(done), "planned": len(rows),
            "missing": [r["episode"] for r in rows if not r["finished"]], "requests_used": summary["completeness"]["censoring"]["requests_used"],
            "censoring": summary["completeness"]["censoring"]["flag"]}


def first_landing(rows: list[dict[str, Any]]) -> str:
    landed = next((r["episode"] for r in rows if r["landed"]), None)
    before = [str(r["episode"]) for r in rows if not r["finished"] and (landed is None or r["episode"] < landed)]
    note = f" (missing before it, so an earlier landing is not excluded: {', '.join(before)})" if before and landed else \
        f" (missing, so not known: {', '.join(before)})" if before else ""
    return (f"episode {landed}" if landed else "none among the finished flights") + note


# ---------------------------------------------------------------- the baselines
def is_published(path: Path, digest: str) -> bool:
    """Whether this is the file with that hash. Git on Windows may have checked it out with other line endings."""
    data = path.read_bytes()
    unix = data.replace(b"\r\n", b"\n")
    return digest in {hashlib.sha256(x).hexdigest() for x in (data, unix, unix.replace(b"\n", b"\r\n"))}


def published_summaries(folder: Path) -> dict[str, str]:
    lists = list(Path(folder).glob("published-summary-hashes-*.txt"))
    if len(lists) != 1:
        raise ReportRefused(f"{folder} has no single list of published summary hashes")
    return {name: digest for digest, name in (line.split() for line in lists[0].read_text(encoding="utf-8").splitlines() if line.strip())}


def load_baselines(folder: Path) -> dict[str, dict[str, dict[str, Any]]]:
    """The published baseline summaries by condition and run, each checked against its published hash."""
    folder = Path(folder)
    found: dict[str, dict[str, dict[str, Any]]] = {MATCHED: {}, DIAGNOSTIC: {}}
    for name, digest in sorted(published_summaries(folder).items()):
        path = folder / "summaries" / name
        if not path.is_file() or not is_published(path, digest):
            raise ReportRefused(f"baseline summary {name} is missing or is not the published one")
        summary = json.loads(path.read_text(encoding="utf-8"))
        condition = summary["header"]["condition"]
        if condition not in found or not name.startswith(condition):
            raise ReportRefused(f"baseline summary {name} does not record its condition")
        found[condition][name.removesuffix(".json")] = summary
    if [len(runs) for runs in found.values()] != [7, 7]:
        raise ReportRefused("there must be 7 baseline runs for each condition")
    return found


# ---------------------------------------------------------------- what the session did
def activity(session: Path) -> dict[str, Any]:
    """Descriptive counts (protocol section 13, secondary). Whatever a file lacks is left out, not guessed."""
    requests, _ = results._read_jsonl(session / "referee" / "player_transcript.jsonl")
    records, _ = results._read_jsonl(session / "gateway_transcript.jsonl")
    host = results._read_json(session / "host_session.json") or {}
    asked = [r["request"] for r in requests or [] if isinstance(r.get("request"), dict)]
    keys = Counter(k for r in asked if r.get("tool") == "act" for k in r.get("keys") or ["(no key)"])
    answers = [r["outcome"] for r in records or [] if r.get("event") == "model_call" and isinstance(r.get("outcome"), dict)]
    out: dict[str, Any] = {"observe requests": sum(r.get("tool") == "observe" for r in asked), "act requests": sum(r.get("tool") == "act" for r in asked),
                           "acts per key": dict(sorted(keys.items())),
                           "thinking tokens": sum(a.get("thinking_tokens") or 0 for a in answers),
                           "model replies": sum(a.get("kind") == "reply" for a in answers),
                           "refusals": sum(a.get("stop") == "refusal" for a in answers),
                           "failed calls": dict(Counter(a["kind"] for a in answers if a.get("kind") not in ("reply", "refused_before_call"))),
                           "gateway counts": results._get(host, "gateway_session", "counts")}
    try:
        seconds = (datetime.fromisoformat(host["ended_utc"]) - datetime.fromisoformat(host["started_utc"])).total_seconds()
        out["wall time in seconds"] = round(seconds)
    except (KeyError, TypeError, ValueError):
        out["wall time in seconds"] = results.UNAVAILABLE
    return out


def is_smoke_test(planned: Any, config: dict[str, Any]) -> bool:
    """Whether these are limits of the approved smoke test. One episode alone does not make a session one."""
    try:
        caps = {name: Decimal(config[name]) for name in ("session_cap_usd", "cumulative_cap_usd")}
        return planned == SMOKE_LIMITS["episodes"] and type(config["max_model_calls"]) is int and 1 <= config["max_model_calls"] <= SMOKE_LIMITS["calls"] \
            and all(0 < amount <= SMOKE_LIMITS[name] for name, amount in caps.items())
    except (KeyError, TypeError, ValueError, InvalidOperation):
        return False


def _kind(summary: dict[str, Any], host: dict[str, Any] | None) -> str:
    """``mock``, ``smoke`` or ``study``. Anything else is refused: only the study may stand beside the baselines."""
    if summary["header"]["mock_model"] is True:
        return "mock"
    if summary["header"]["label"] != results.LABELS["ai"]:
        raise ReportRefused(f"not a session of an AI model: {summary['header']['label']}")
    config = results._get(host, "gateway_session", "config")
    setup = {"model_id": results._get(config, "model_id"), **{k: v for k, v in results._get(config, "adapter_settings") or []}} \
        if isinstance(config, dict) else {}
    if setup != SETUP:
        raise ReportRefused(f"the recorded model settings are not the protocol's: {setup}")
    limits = (summary["completeness"]["planned_episodes"], config["max_model_calls"])
    if limits == (STUDY["episodes"], STUDY["calls"]):
        return "study"
    if is_smoke_test(limits[0], config):
        return "smoke"
    raise ReportRefused(f"neither the study nor a smoke test within its limits: {limits[0]} episodes, {limits[1]} calls, session cap "
                        f"${config.get('session_cap_usd')}, cumulative cap ${config.get('cumulative_cap_usd')}")


# ---------------------------------------------------------------- the report
def _table(head: list[str], rows: list[list[Any]]) -> list[str]:
    return ["| " + " | ".join(head) + " |", "|" + " --- |" * len(head), *("| " + " | ".join(map(str, r)) + " |" for r in rows), ""]


def _run_row(name: str, c: dict[str, Any]) -> list[Any]:
    return [name, f"{c['landings']} / {c['finished']}", c["planned"], ", ".join(map(str, c["missing"])) or "none", c["requests_used"], c["censoring"]]


def build(session: Path, *, baselines: Path = BASELINES, run_replay: bool = True) -> dict[str, Any]:
    session = Path(session)
    summary = _public(results.summarize(session, run_replay=run_replay), session)
    host = results._read_json(session / "host_session.json")
    kind = _kind(summary, host)
    runs = load_baselines(baselines) if kind != "smoke" else {}
    rows, own = flights(summary), count(summary)
    c, i, cost = summary["completeness"], summary["integrity"], summary["cost"]
    verified = run_replay and i["ok"]
    browser = results._get(results._read_json(session / "referee" / "session.json"), "software", "browser")
    old = sorted({s["integrity"]["replay_receipt"]["original_browser"] for group in runs.values() for s in group.values()})
    title = {"mock": "MOCK REHEARSAL, not a result", "smoke": "Smoke test record", "study": "Study results, blind-play protocol P1 v1"}[kind]
    out = [f"# {title}", "", f"**{ {'mock': MOCK, 'smoke': SMOKE, 'study': DESIGN}[kind] }**", ""]
    if not verified:
        out += ["**NOT VERIFIED.** " + ("The replay was skipped." if not run_replay else "At least one check failed; see Verification."), ""]
    out += ["## Every flight, in order", "", *_table(["Episode", "Result", "Frames"], [[r["episode"], r["result"], r["frames"] or "–"] for r in rows]),
            f"* Landings / finished flights: **{own['landings']} / {own['finished']}**, of {own['planned']} planned.",
            f"* First landing: {first_landing(rows)}.",
            f"* Why the session ended: `{c['stop_reason']}`" + (" (the normal end)." if c["stop_reason"] == "session_over" else "."),
            *(f"* Not complete: {reason}" for reason in c["reasons"]), ""]
    if runs:
        head = ["Run", "Landings / finished", "Planned", "Missing flights", "Game requests used", "Request limit"]
        name = "this MOCK session" if kind == "mock" else "the AI session"
        out += ["## Beside the scripted baselines", "", "Each run stands alone. Runs and flights are not added up: they are not independent samples, and a missing flight "
                "counts as neither a landing nor a failure.", "", f"Same limit of 1,000 game requests (`{MATCHED}`):", "",
                *_table(head, [_run_row(f"**{name}**", own), *(_run_row(n, count(s)) for n, s in runs[MATCHED].items())]),
                f"For information only (`{DIAGNOSTIC}`: 20,000 requests, not a fair comparison, and the same play as above, not new samples):", "",
                *_table(head, [_run_row(n, count(s)) for n, s in runs[DIAGNOSTIC].items()])]
    seen = without_local_paths(activity(session), session)
    out += ["## Cost and activity", "",
            f"* Cost: ${cost.get('charged_usd', results.UNAVAILABLE)} " + ("(made-up mock prices; no money was spent)." if kind == "mock" else
            "by the session's own records. An estimate until it is reconciled with the provider Console."),
            f"* Model calls: {cost.get('model_calls', results.UNAVAILABLE)}; input tokens {cost.get('input_tokens', results.UNAVAILABLE)}, output tokens "
            f"{cost.get('output_tokens', results.UNAVAILABLE)}.",
            *(f"* {k[0].upper() + k[1:]}: {json.dumps(v) if isinstance(v, dict) else v}" for k, v in seen.items()), ""]
    receipt = i["replay_receipt"]
    out += ["## Verification", "", f"* All checks: {'passed' if verified else 'NOT passed'}."]
    if isinstance(receipt, dict):
        out.append(f"* Played again in a fresh browser: reproduced = {receipt.get('reproduced')}, screenshots identical "
                   f"{receipt.get('screenshots_identical', '?')} of {receipt.get('screenshots_compared', '?')}"
                   + (f" ({receipt['error']})" if receipt.get("error") else "") + ".")
    out += [f"* FAILED: {name}" for name, ok in i["checks"].items() if not ok] + [f"* Problem: {p}" for p in i["problems"]]
    out += [f"* sha256 of `{n}`: `{results._sha(session / n)}`" for n in ("host_session.json", "gateway_transcript.jsonl", "referee/session.json",
            "referee/episodes.jsonl", "referee/referee.jsonl") if (session / n).is_file()] + [""]
    limits = ["One session, one fixed start, one configuration. No claim about other models, other starts or the effect of feedback.",
              THINKING if kind != "mock" else "No model played.",
              "Differences between flights are described only. They cannot be separated from the growing text history and the window of the last four screenshots.",
              "No claim that the model reads the screen's numbers, unless its own visible text shows it.",
              "Outcomes come from the game's referee. A statement by the model never counts."]
    if own["missing"]:
        limits.append(f"{len(own['missing'])} of {own['planned']} flights are missing. The counts above are for the finished ones only and are not extrapolated.")
    if runs and old != [browser]:
        limits.append(f"Different browser: this session used {browser}, the baselines {', '.join(old)}.")
    out += ["## Limitations", "", *(f"* {x}" for x in limits), ""]
    text = "\n".join(out)
    wrong = forbidden_wording(text)
    if wrong:
        raise ReportRefused("the report would use wording the protocol forbids: " + "; ".join(wrong))
    return {"kind": kind, "verified": verified, "complete": not c["incomplete"], "metric": own, "flights": rows, "activity": seen, "text": text, "summary": summary}


def write(session: Path, out: Path, made: dict[str, Any], *, video: bool) -> None:
    session, out = Path(session).resolve(), Path(out).resolve()
    if out.is_relative_to(session):
        raise ReportRefused("--out must be outside the session's evidence")
    if video and not made["verified"]:
        raise ReportRefused("no video: it may only show a record whose replay and checks passed")
    out.mkdir(parents=True)     # an existing folder is never written into
    (out / "REPORT.md").write_text(made["text"], encoding="utf-8")
    (out / "report.json").write_text(json.dumps({k: v for k, v in made.items() if k != "text"}, indent=2) + "\n", encoding="utf-8")
    try:
        if video:
            footage.render(session, out / "video")     # last: a refused film must not lose the report
    finally:
        files = sorted(p for p in out.rglob("*") if p.is_file())
        (out / "SHA256SUMS.txt").write_text("".join(f"{results._sha(p)}  {p.relative_to(out).as_posix()}\n" for p in files), encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rewardbench.blindplay.study_report", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("report")
    p.add_argument("session", type=Path)
    p.add_argument("--baselines", type=Path, default=BASELINES)
    p.add_argument("--out", type=Path, help="a new folder for the report, its data and hashes")
    p.add_argument("--video", action="store_true", help="also make the film from the replayed record (needs --out)")
    p.add_argument("--no-replay", action="store_true", help="skip the replay; the report then says NOT VERIFIED")
    w = sub.add_parser("check-wording")
    w.add_argument("file", type=Path)
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8") if hasattr(sys.stdout, "reconfigure") else None
    if args.command == "check-wording":
        wrong = forbidden_wording(args.file.read_text(encoding="utf-8"))
        print("\n".join(wrong) or "OK: no forbidden wording found. A person still has to read it.")
        return 1 if wrong else 0
    if args.video and not args.out:
        parser.error("--video needs --out")
    if args.out and args.out.exists():
        parser.error(f"{args.out} already exists; give a new folder")
    if args.video and footage.video_tools_missing():
        print(f"REFUSED: {footage.video_tools_missing()}", file=sys.stderr)
        return 2
    try:
        made = build(args.session, baselines=args.baselines, run_replay=not args.no_replay)
        print(made["text"])
        if args.out:
            write(args.session, args.out, made, video=args.video)
    except (ReportRefused, footage.FootageRefused) as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    return 0 if made["verified"] and made["complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
