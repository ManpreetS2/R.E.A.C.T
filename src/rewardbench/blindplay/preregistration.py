"""Print the study's pre-registration record (protocol section 14) for the owner to paste into ``PROJECT.md``. **It never edits a file.**

    python -m rewardbench.blindplay.preregistration --smoke-session DIR --ledger FILE --prices-checked YYYY-MM-DD
        [--reasons FILE] [--browser-decision TEXT] [--rehearsal]

Run it on the Windows PC, in a clean checkout of the commit whose code the study will use. Everything is read or computed on the spot:
nothing is sent and no key is needed. What only the owner can say is printed as ``OWNER: ...``; then the exit code is 1 and the record
is not finished. ``--reasons`` names a text file with one ``path: reason`` per line for what changed since the smoke test (a folder ends
in ``/``). ``--rehearsal`` accepts a mock session and marks the whole text as a rehearsal.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import re
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from importlib import metadata
from pathlib import Path
from typing import Any

from rewardbench.blindplay import baselines, contract, isolation, model_gateway, referee, results, runtime_image, spend_ledger, study_report

REPOSITORY = Path(__file__).resolve().parents[3]
PROTOCOL_COMMIT = "c6506406d5686d1cabf090d4f353a038eb19d504"
RULE_18_COMMIT = "996ac672aa0b329230f98a8eeb0725e7251261e0"
PROTOCOL_FILE = "docs/BLIND_PLAY_PROTOCOL_V1_CANDIDATE.md"
BASELINE_COMMIT = "ba902d95041d4b6fc0021fda12da030b14977e80"
MAY_DIFFER = ("max_episodes", "max_model_calls", "session_cap_usd")     # protocol section 8
TODO = "OWNER: "
REHEARSAL = "MOCK REHEARSAL. NOT A PRE-REGISTRATION. DO NOT PASTE THIS INTO PROJECT.md."


class RecordRefused(RuntimeError):
    """The record would be wrong, not just unfinished."""


def _git(*args: str) -> str:
    try:
        ran = subprocess.run(["git", *args], cwd=REPOSITORY, capture_output=True, text=True, encoding="utf-8", timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        raise RecordRefused(f"git does not run: {type(exc).__name__}") from None
    if ran.returncode != 0:
        raise RecordRefused(f"git {args[0]} failed: {ran.stderr.strip()[:300]}")
    return ran.stdout.strip()


def machine() -> dict[str, str]:
    """This computer, as the study will use it. The browser is started once and closed again."""
    reason = isolation.supported()
    if sys.platform != "win32" or reason:
        raise RecordRefused(f"run this on the Windows PC of the study (protocol section 3): {reason or 'this is ' + sys.platform}")
    image = runtime_image.verify(runtime_image.build())
    with referee.Referee() as started:
        browser = started.browser_version
    return {"os_build": platform.platform(), "python": platform.python_version(), "playwright": metadata.version("playwright"), "browser": browser,
            "container_sid": str(isolation.describe()["container_sid"]), "runtime_image": image["digest"]}


# ---------------------------------------------------------------- the smoke test and the study's configuration
def smoke_record(folder: Path, *, rehearsal: bool) -> dict[str, Any]:
    folder = Path(folder)
    summary = results.summarize(folder)
    if not summary["integrity"]["ok"]:
        raise RecordRefused("the smoke test's records do not pass their checks: " + "; ".join(summary["integrity"]["problems"] or
                            [name for name, ok in summary["integrity"]["checks"].items() if not ok]))
    if summary["header"]["label"] != results.LABELS["ai"] and not (rehearsal and summary["header"]["mock_model"] is True):
        raise RecordRefused(f"this is not a real smoke test: {summary['header']['label']}")
    host = results._read_json(folder / "host_session.json") or {}
    gateway = host["gateway_session"]
    git = results._get(results._read_json(folder / "referee" / "session.json"), "software", "git")
    if not isinstance(git, dict) or not re.fullmatch(r"[0-9a-f]{40}", str(git.get("commit"))) or git.get("dirty") is not False:
        raise RecordRefused("the smoke test does not record a clean commit")
    if not study_report.is_smoke_test(summary["completeness"]["planned_episodes"], gateway["config"]) and not rehearsal:
        raise RecordRefused("this is not a smoke test within its limits (1 episode, at most 30 calls, $0.50 and $1.00)")
    return {"session": gateway["session_id"], "commit": git["commit"], "config": gateway["config"], "config_sha256": gateway["config_sha256"],
            "tools_sha256": gateway["contract"]["tools_sha256"], "stop_reason": gateway["stop_reason"], "charged_usd": gateway["charged_usd"],
            "ledger_mode": gateway["ledger_mode"], "finished": summary["completeness"]["finished_episodes"],
            "tool_calls": gateway["counts"]["tool_calls_executed"]}


def study_config(smoke: dict[str, Any], session_cap: str) -> model_gateway.GatewayConfig:
    """The smoke test's configuration with the study's three values, built by today's code, so a changed default is noticed."""
    wanted = {**smoke["config"], "max_episodes": study_report.STUDY["episodes"], "max_model_calls": study_report.STUDY["calls"], "session_cap_usd": session_cap}
    try:
        config = model_gateway.GatewayConfig(**{**wanted, "pricing": model_gateway.ModelPricing(**wanted["pricing"]),
                                                "adapter_settings": tuple(tuple(x) for x in wanted["adapter_settings"])})
    except (TypeError, ValueError, ArithmeticError) as exc:
        raise RecordRefused(f"today's code cannot use the smoke test's configuration: {exc}") from None
    now = config.canonical()
    changed = sorted(k for k in {*now, *wanted} if now.get(k) != wanted.get(k))
    if changed:
        raise RecordRefused(f"the code changed these settings since the smoke test, which protocol section 8 does not allow: {changed}")
    return config


def remaining(ledger_path: Path, smoke: dict[str, Any]) -> tuple[str, str]:
    """What is left of the cumulative cap, and what counts so far, from the reconciled ledger."""
    if not Path(ledger_path).is_file():
        raise RecordRefused(f"there is no ledger at {ledger_path}")
    try:
        state = spend_ledger.SpendLedger(ledger_path, mode=smoke["ledger_mode"]).state()
    except spend_ledger.LedgerCorrupt as exc:
        raise RecordRefused(f"the ledger cannot be used: {exc}") from None
    if smoke["session"] not in {r["session"] for r in (*state.approvals_used, *state.settled_reservations.values())}:
        raise RecordRefused(f"this ledger does not hold the smoke test {smoke['session']!r}")
    if state.open_reservations:
        raise RecordRefused("the ledger has charges whose real cost is unknown; settle them with `live_session reconcile` first")
    left = spend_ledger.usd(smoke["config"]["cumulative_cap_usd"]) - state.committed
    if left <= 0:
        raise RecordRefused("nothing is left of the cumulative cap")
    return f"{left:f}", f"{state.committed:f}"


# ---------------------------------------------------------------- the accepted protocol
def _blob(commit: str) -> str | None:
    try:
        return _git("rev-parse", "--verify", "--quiet", f"{commit}:{PROTOCOL_FILE}")
    except RecordRefused:
        return None


def accepted_protocol(head: str, today: date) -> list[tuple[str, str]]:
    """Every acceptance of protocol text that the committed ``PROJECT.md`` records, oldest first. Whatever is not clear becomes a line for
    the owner, never a guess: a missing acceptance, an unreadable one, or a protocol file that no acceptance names."""
    try:
        project = _git("show", f"{head}:PROJECT.md")
    except RecordRefused:
        return [("Protocol text", TODO + "PROJECT.md is not in this commit, so the accepted protocol is not known")]
    lines = [re.sub(r"^ {0,3}> ?", "", line).strip() for line in project.splitlines()]
    found: dict[tuple[str, str], str] = {}
    unclear: list[str] = []
    for paragraph in re.split(r"\n{2,}", "\n".join(lines)):
        text = " ".join(paragraph.split())
        if text.startswith("|"):        # a table, such as an earlier record that quotes the acceptances
            continue
        plain = text.replace("**", "")
        about = PROTOCOL_FILE in plain or re.search(r"\bprotocol\b", plain, re.IGNORECASE)
        said = re.findall(r"\bI (?:\w+ ){0,3}?(accept|withdraw|reject|revoke|cancel)\b(?=(.{0,200}))", plain)
        if not about or not any(verb != "accept" or re.search(r"\b(protocol|rule [0-9]+)\b", what, re.IGNORECASE) for verb, what in said):
            continue
        start = re.match(r"On (\d{4}-\d{2}-\d{2}),? I accept ", plain)
        commits = set(re.findall(r"\b[0-9a-f]{40}\b", plain))
        try:
            day = date.fromisoformat(start[1]) if start else None
        except ValueError:
            day = None
        if day is None or day > today or len(commits) > 1 or any(_blob(c) is None for c in commits):
            unclear.append(plain)
            continue
        found.setdefault((day.isoformat(), next(iter(commits), plain)), plain)
    rows = []
    for (day, key), text in sorted(found.items()):
        quoted = '"' + text.replace("|", "\\|") + '"'
        rows.append((f"Protocol text, accepted {day}", f"`{key}`") if key == PROTOCOL_COMMIT else
                    (f"Protocol change, accepted {day}", f"`{key}`: {quoted}" if key != text else quoted))
    commits_found = [key for _, key in sorted(found) if re.fullmatch(r"[0-9a-f]{40}", key)]
    for commit, what in ((PROTOCOL_COMMIT, "the protocol text"), (RULE_18_COMMIT, "rule 18")):
        if commit not in commits_found:
            rows.append(("Protocol text", TODO + f"PROJECT.md has no clear acceptance of {what} at `{commit}`"))
    rows += [("Protocol text", TODO + "say whether this in PROJECT.md accepts or changes protocol text: \"" + text[:200].replace("|", "\\|") + "\"")
             for text in unclear]
    if commits_found and _blob(head) not in [_blob(c) for c in commits_found]:
        rows.append(("Protocol text", TODO + f"`{PROTOCOL_FILE}` differs from every accepted commit, so say which text applies"))
    return rows


# ---------------------------------------------------------------- what changed since the smoke test
def read_reasons(path: Path | None) -> dict[str, str]:
    found: dict[str, str] = {}
    for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines() if path else [], 1):
        if not line.strip() or line.startswith("#"):
            continue
        name, colon, reason = line.partition(": ")
        if not colon or not reason.strip():
            raise RecordRefused(f"{path} line {number} is not `path: reason`")
        found[name.strip()] = reason.strip()
    return found


def reason_for(name: str, reasons: dict[str, str]) -> str:
    """The reason given for this file, or else for the closest folder above it."""
    folders = sorted((k for k in reasons if k.endswith("/") and name.startswith(k)), key=len, reverse=True)
    return reasons.get(name) or (reasons[folders[0]] if folders else TODO + "one reason for this change")


# ---------------------------------------------------------------- the record
def baseline_hashes(folder: Path) -> dict[str, str]:
    """Hashes of the published summaries, the plan and the run log, checked against the lists published with them."""
    study_report.load_baselines(folder)
    plan = json.loads((folder / "baseline_plan.json").read_text(encoding="utf-8"))
    if baselines.plan_hash(plan["runs"]) != plan["plan_sha256"]:
        raise RecordRefused("the baseline plan does not have the hash it states")
    (originals,) = folder.glob("baseline-hashes-*.txt")
    listed = {name: digest for digest, name in (line.split() for line in originals.read_text(encoding="utf-8").splitlines() if line.strip())}
    out = {"plan_sha256": plan["plan_sha256"]}
    for name in ("baseline_plan.json", "baseline_run_log.json"):
        out[name] = listed.get(name, "")
        if not study_report.is_published(folder / name, out[name]):
            raise RecordRefused(f"{name} is not the published one")
    return {**out, **{f"summaries/{name}": digest for name, digest in sorted(study_report.published_summaries(folder).items())}}


def record(*, smoke_session: Path, ledger: Path, prices_checked: str, reasons: Path | None = None, browser_decision: str | None = None,
           baseline_folder: Path = study_report.BASELINES, rehearsal: bool = False, today: date | None = None) -> str:
    today = today or datetime.now(timezone.utc).astimezone().date()
    try:
        checked = date.fromisoformat(prices_checked)
    except ValueError:
        raise RecordRefused("--prices-checked must be a date, YYYY-MM-DD") from None
    if not today - timedelta(days=7) <= checked <= today:
        raise RecordRefused("the prices must have been checked within the last 7 days (protocol section 11)")
    if _git("status", "--porcelain"):
        raise RecordRefused("the checkout has uncommitted changes, so no commit describes the code")
    head = _git("rev-parse", "HEAD")
    smoke = smoke_record(smoke_session, rehearsal=rehearsal)
    if not rehearsal and smoke["ledger_mode"] != spend_ledger.MODE_LIVE:
        raise RecordRefused("the smoke test did not use a live ledger")
    left, counted = remaining(ledger, smoke)
    config = study_config(smoke, left)
    shown = config.canonical()
    tools = hashlib.sha256(json.dumps([dict(t) for t in contract.version_for(config.keyset).tools], sort_keys=True).encode()).hexdigest()
    if tools != smoke["tools_sha256"]:
        raise RecordRefused("the tools differ from the smoke test's, which protocol section 8 does not allow")
    here, base = machine(), baseline_hashes(Path(baseline_folder))
    baseline_browser = sorted({s["integrity"]["replay_receipt"]["original_browser"] for runs in study_report.load_baselines(baseline_folder).values()
                               for s in runs.values()})
    if _git("rev-parse", "--verify", "--quiet", f"{smoke['commit']}^{{commit}}") != smoke["commit"]:
        raise RecordRefused("this checkout does not have the smoke test's commit; fetch its branch first")
    changes = [line.split("\t") for line in _git("diff", "--name-status", "--no-renames", smoke["commit"], head).splitlines()]
    why = read_reasons(reasons)
    settings = dict(shown["adapter_settings"])

    def row(name: str, value: Any) -> str:
        return f"| {name} | {value} |"

    lines = [f"## Pre-registration of the study, blind-play protocol P1 v1 ({today.isoformat()})", "",
             *([f"**{REHEARSAL}**", ""] if rehearsal else []),
             "Recorded before the study session. No edits after this. The commit that adds this record and the reviewed commit that opens the live flag",
             "change nothing else. The smoke test is excluded from the study.", "", "| Field | Value |", "| --- | --- |",
             *(row(name, value) for name, value in accepted_protocol(head, today)),
             row("Code of the study (git commit)", f"`{head}`"),
             row("Configuration hash (`config_sha256`)", f"`{config.sha256()}`"),
             row("Tool-schema hash (`tools_sha256`)", f"`{tools}`"),
             row("Runtime-image digest", f"`{here['runtime_image']}`"),
             row("Platform (OS build)", here["os_build"]),
             row("Chromium build", f"{here['browser']}, Playwright {here['playwright']}"),
             row("Container SID", f"`{here['container_sid']}`"),
             row("Model, effort, thinking", f"`{shown['model_id']}`, `{settings.get('effort')}`, `{settings.get('thinking')}`"),
             row("Keyset", f"`{shown['keyset']}`"),
             row("Transport", f"Python standard library `http.client`, Python {here['python']}"),
             row("Sessions", f"1 session, {shown['max_episodes']} episodes, at most {shown['max_model_calls']} model calls, {shown['episode_frame_budget']} frames per "
                             f"episode, {shown['max_game_requests']} game requests, {shown['max_wall_seconds'] / 3600:g} hours"),
             row("Caps", f"session ${left} (what is left), cumulative ${shown['cumulative_cap_usd']}, of which ${counted} is already counted"),
             row("Prices checked", f"{checked.isoformat()}: ${shown['pricing']['input_per_mtok']} in, ${shown['pricing']['output_per_mtok']} out per million tokens"),
             row("Smoke test", f"session `{smoke['session']}`, configuration `{smoke['config_sha256']}`, commit `{smoke['commit']}`, "
                               f"stop reason `{smoke['stop_reason']}`, {smoke['tool_calls']} tool calls executed, ${smoke['charged_usd']} by its own records"),
             row("Baseline plan (`plan_sha256`)", f"`{base.pop('plan_sha256')}`, run at commit `{BASELINE_COMMIT}`"),
             row("Baseline run locations", f"published: `{Path(baseline_folder).name}` in `baseline-results/`; raw runs: the owner's private storage"),
             "", "Only these settings differ from the smoke test: " + ", ".join(
                 "`" + k + "`: " + str(smoke["config"][k]) + " to " + str(shown[k]) for k in MAY_DIFFER) + ".", ""]
    if [here["browser"]] != baseline_browser:
        lines += [f"**The browser differs from the baselines'** ({', '.join(baseline_browser)}): "
                  + (browser_decision or TODO + "say what follows from this (use the baselines' browser, record the baselines again, or keep and disclose it)"), ""]
    lines += ["Baseline files (sha256):", "", "```text", *(f"{digest}  {name}" for name, digest in base.items()), "```", "",
              f"Changes since the smoke test's commit, one reason each ({len(changes)} files):", ""]
    lines += [f"* `{name}` ({status}): {reason_for(name, why)}" for status, name in changes] or ["* None."]
    return "\n".join([*lines, *(["", f"**{REHEARSAL}**"] if rehearsal else [])]) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rewardbench.blindplay.preregistration", description=__doc__.split("\n\n")[0])
    parser.add_argument("--smoke-session", type=Path, required=True)
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--prices-checked", required=True, metavar="YYYY-MM-DD")
    parser.add_argument("--reasons", type=Path)
    parser.add_argument("--browser-decision")
    parser.add_argument("--baselines", type=Path, default=study_report.BASELINES)
    parser.add_argument("--rehearsal", action="store_true", help="accept a mock session; the text is marked as a rehearsal")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        text = record(smoke_session=args.smoke_session, ledger=args.ledger, prices_checked=args.prices_checked, reasons=args.reasons,
                      browser_decision=args.browser_decision, baseline_folder=args.baselines, rehearsal=args.rehearsal)
    except (RecordRefused, study_report.ReportRefused, OSError) as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    print(text)
    open_points = [line for line in text.splitlines() if TODO in line]
    if open_points:
        print(f"NOT FINISHED: {len(open_points)} lines still need the owner (marked {TODO.strip()}).", file=sys.stderr)
        return 1
    print("Complete. Read it, then paste it into PROJECT.md yourself. Printing it approved nothing.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
