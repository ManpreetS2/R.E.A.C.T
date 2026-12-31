"""Command line for one separately authorized model session. **While the gate is closed, ``run`` always refuses.**

    python -m rewardbench.blindplay.live_session template [--study --smoke-session DIR --ledger FILE]
    python -m rewardbench.blindplay.live_session run --authorization FILE --credential FILE --ledger FILE --out DIR [--smoke-session DIR]
    python -m rewardbench.blindplay.live_session reconcile --ledger FILE [--charge ID --amount USD --note TEXT]

``template`` prints the provisional authorization for the owner to review, change and fill in. Printing it approves nothing.
``run`` needs an open gate (see ``live_transport``) and then a person at a real terminal, who types the total already spent
according to the provider's Console (local files cannot show every lost record) and then an exact sentence, so no
script or automated agent can start spending on its own. An owner who is not at a terminal can answer with their password instead
(``--owner-password-file`` and ``--console-total``, see ``owner_password``). Then one free request checks the key, before the approval is used up.
"""

from __future__ import annotations

import argparse
import json
import platform
import re
import sys
from decimal import Decimal
from importlib import metadata
from pathlib import Path
from typing import Any, TextIO

from rewardbench.blindplay import host as host_mod, isolation, live_transport, model_gateway, offline_demo, owner_password, referee, runtime_image, spend_ledger


def template() -> dict[str, Any]:
    settings = dict(live_transport.PILOT_CANDIDATE)
    return {"schema": live_transport.AUTHORIZATION_SCHEMA, "approved_by": "OWNER_NAME", "approved_utc": "OWNER_ISO_TIME_UTC",
            "expires_utc": "OWNER_ISO_TIME_UTC", "pricing_verified_utc": "OWNER_ISO_TIME_UTC", "git_commit": "OWNER_COMMIT",
            "config_sha256": live_transport.build_config(settings).sha256(), **settings}


def study_template(smoke_session: Path, ledger_path: Path) -> dict[str, Any]:
    """The study's authorization for the owner to review and fill in: the smoke test's settings, with the study's three."""
    smoke = live_transport.read_smoke_session(smoke_session)
    if not ledger_path.is_file():
        raise live_transport.LiveGateRefused(f"there is no ledger at {ledger_path}")
    state = live_transport.open_known_ledger(ledger_path).state()
    cumulative = smoke["config"]["cumulative_cap_usd"]
    left = spend_ledger.usd(cumulative) - state.committed
    prices = smoke["config"]["pricing"]
    settings = {**live_transport.PILOT_CANDIDATE, **{k: v for k, v in prices.items() if k in live_transport.PILOT_CANDIDATE},
                "pricing_source": prices["source"], "opening_balance_usd": f"{state.opening:f}", "cumulative_cap_usd": cumulative,
                "max_episodes": live_transport.STUDY_EPISODES, "max_model_calls": live_transport.STUDY_MODEL_CALLS,
                "session_cap_usd": f"{max(left, Decimal(0)):f}"}
    try:
        config_sha256 = live_transport.build_config(settings).sha256()
    except ValueError as exc:
        raise live_transport.LiveGateRefused(f"no study is possible with what is left, {settings['session_cap_usd']} USD: {exc}") from None
    return {**template(), **settings, "schema": live_transport.STUDY_SCHEMA, "config_sha256": config_sha256,
            "study": live_transport.STUDY_NAME, "smoke_session": smoke["session"], "smoke_git_commit": smoke["commit"],
            "smoke_config_sha256": smoke["config_sha256"], "preregistered_commit": "OWNER_PREREGISTERED_COMMIT"}


def confirmation_sentence(auth: live_transport.LiveAuthorization) -> str:
    if live_transport.is_study(auth):
        return f"START THE ONLY STUDY SESSION AND SPEND UP TO {auth.session_cap_usd} USD ON {auth.model_id}"
    return f"SPEND UP TO {auth.session_cap_usd} USD ON {auth.model_id}"


def require_human(auth: live_transport.LiveAuthorization, *, stdin: TextIO, stdout: TextIO) -> None:
    if not stdin.isatty():
        raise live_transport.LiveGateRefused("a person must confirm at a real terminal; input is not a terminal")
    sentence = confirmation_sentence(auth)
    if live_transport.is_study(auth):
        stdout.write("This is the one study session. This start uses up the approval file. The study itself is used up when its first model call is\n"
                     "reserved in the ledger, also if that call fails or the study ends early after it. Then there is no second study.\n")
    stdout.write(f"This calls a real, paid API. Model {auth.model_id}, at most {auth.max_model_calls} calls, session cap "
                 f"${auth.session_cap_usd}, cumulative cap ${auth.cumulative_cap_usd}.\nType exactly: {sentence}\n> ")
    stdout.flush()
    if stdin.readline().rstrip("\r\n") != sentence:
        raise live_transport.LiveGateRefused("not confirmed")


def confirm_console_total(session: live_transport.LiveSession, *, stdin: TextIO, stdout: TextIO) -> None:
    """Compare the ledger with the provider's own total: the only check that still works when every local record is gone."""
    if stdin.isatty() is not True:
        raise live_transport.LiveGateRefused("a person must state the Console total at a real terminal; input is not a terminal")
    money = spend_ledger.money
    cap = spend_ledger.usd(session.authorization.cumulative_cap_usd)
    state = session.ledger.state()
    known = state.committed - live_transport.RECORDED_SPENDING_USD   # that much was spent at another provider
    stdout.write(f"Counted so far: {money(state.committed)} of {money(cap)} ({money(live_transport.RECORDED_SPENDING_USD)} earlier at OpenAI, "
                 f"{money(known)} at Anthropic). Left: {money(max(cap - state.committed, Decimal(0)))}\n\n"
                 "Open https://platform.claude.com/spending/cost and choose THIS PROJECT'S OWN workspace (react-smoke), not \"All\n"
                 "workspaces\". Add up every month since the workspace was made. If this project ever used another workspace, add\n"
                 "that part too. Leave out what other projects spent.\n"
                 "Type that total in USD (0 if nothing)\n> ")
    stdout.flush()
    typed = stdin.readline().strip().removeprefix("$")
    if not re.fullmatch(r"[0-9]{1,6}(\.[0-9]{1,9})?", typed):
        raise live_transport.LiveGateRefused("the Console total is not a USD amount")
    total = spend_ledger.usd(typed)
    missing = total - known
    if missing >= Decimal("0.01"):   # less than a cent is the Console's rounding
        _count_missing(session, total=total, known=known, missing=missing, cap=cap, stdin=stdin, stdout=stdout)
    session.ledger.record_console_total(typed)


def accept_console_total(session: live_transport.LiveSession, typed: str) -> None:
    """The Console total when the owner answers with the password instead of at a terminal. Money this ledger does not have is not
    counted here: that needs the person's own decision at a terminal."""
    typed = typed.strip().removeprefix("$")
    if not re.fullmatch(r"[0-9]{1,6}(\.[0-9]{1,9})?", typed):
        raise live_transport.LiveGateRefused("the Console total is not a USD amount")
    known = session.ledger.state().committed - live_transport.RECORDED_SPENDING_USD
    missing = spend_ledger.usd(typed) - known
    if missing >= Decimal("0.01"):
        raise live_transport.LiveGateRefused(f"the Console shows {spend_ledger.money(missing)} more than this ledger; run the command at a "
                                             "terminal to decide about it")
    session.ledger.record_console_total(typed, confirmed_with="password")


def require_password(auth: live_transport.LiveAuthorization, password_file: Path, stored: Path, *, stdout: TextIO) -> None:
    owner_password.check(owner_password.read_password(password_file), stored)
    stdout.write(f"Confirmed with the owner's password: {confirmation_sentence(auth)}\n")
    stdout.flush()


def _count_missing(session: live_transport.LiveSession, *, total: Decimal, known: Decimal, missing: Decimal, cap: Decimal,
                   stdin: TextIO, stdout: TextIO) -> None:
    """Money really spent that this ledger does not have. It is booked as an ordinary settled charge, so it counts toward
    every later cap and ``reconcile`` can correct it."""
    money = spend_ledger.money
    after = session.ledger.state().committed + missing
    if after > cap:
        raise live_transport.LiveGateRefused(f"with the Console's {money(total)} this project would have spent {money(after)}, more than the approved "
                                             f"{money(cap)}. Nothing was recorded. If the amount belongs to another project, start again with the right one")
    sentence = f"COUNT {money(missing)}"
    stdout.write(f"\nThe Console's {money(total)} is {money(missing)} more than this ledger's {money(known)}.\n"
                 "* Another project's money, or a typing mistake? Press Enter. Nothing is recorded, and you can start again.\n"
                 "* An earlier session of this project with another ledger file? Press Enter and use that file.\n"
                 f"* Otherwise it was really spent on this project. Counting it leaves {money(cap - after)} of {money(cap)}.\n"
                 f"  Type exactly: {sentence}\n> ")
    stdout.flush()
    if stdin.readline().strip() != sentence:
        raise live_transport.LiveGateRefused(f"the {money(missing)} was not counted, so the session does not start")
    charge = session.ledger.reserve(session=spend_ledger.CONSOLE_SESSION, call=0, worst_case=missing, session_cap=cap, cumulative_cap=cap)
    session.ledger.settle(charge, charged=missing, basis="spent according to the provider's Console, typed by a person")
    stdout.write(f"Counted as charge {charge}. If that was a mistake, correct it with the reconcile command.\n\n")


def reconcile(ledger_path: Path, charge: str | None, amount: str | None, note: str | None, *, stdin: TextIO, stdout: TextIO) -> None:
    """List this ledger's charges, or correct one from the provider's Console. Sends nothing and needs no key or open gate."""
    money = spend_ledger.money
    if not ledger_path.is_file():
        raise live_transport.LiveGateRefused(f"there is no ledger at {ledger_path}")
    ledger = live_transport.open_known_ledger(ledger_path)
    state = ledger.state()
    if charge is None and amount is None and note is None:
        stdout.write(f"Counted in total: {money(state.committed)}, of which {money(state.opening)} is the opening balance.\n")
        for key, r in state.study_starts.items():
            stdout.write(f"study start {r['session']}, {r['utc']}: {_study_start_status(state, key)}\n")
        for key, r in state.open_reservations.items():
            stdout.write(f"{key}  OPEN     {money(Decimal(r['worst_case_usd']))} (worst case)  session {r['session']}, call {r['call']}\n")
        for key, r in state.settled_reservations.items():
            stdout.write(f"{key}  settled  {money(Decimal(r['charged_usd']))}  session {r['session']}, call {r['call']}\n")
        return
    if not charge or not amount or not (note or "").strip():
        raise live_transport.LiveGateRefused("a correction needs --charge, --amount and --note (where the number comes from)")
    found = state.open_reservations.get(charge) or state.settled_reservations.get(charge)
    if found is None:
        raise live_transport.LiveGateRefused(f"this ledger has no charge {charge}; run reconcile without --charge to list them")
    if not re.fullmatch(r"[0-9]{1,6}(\.[0-9]{1,9})?", amount):
        raise live_transport.LiveGateRefused("--amount is not a USD amount")
    if stdin.isatty() is not True:
        raise live_transport.LiveGateRefused("a person must confirm a correction at a real terminal; input is not a terminal")
    sentence = f"SET {charge} TO {money(spend_ledger.usd(amount))}"
    stdout.write(f"This charge now counts as {money(Decimal(found.get('charged_usd', found['worst_case_usd'])))}.\nType exactly: {sentence}\n> ")
    stdout.flush()
    if stdin.readline().strip() != sentence:
        raise live_transport.LiveGateRefused("not confirmed; nothing was changed")
    ledger.reconcile(charge, charged=amount, note=str(note))
    stdout.write(f"Done. Counted in total now: {money(ledger.state().committed)}\n")


def _study_start_status(state: spend_ledger.LedgerState, start: str) -> str:
    if state.study_used == start:
        return "a model call was reserved, so this is the one study"
    if "aborted" in state.study_starts[start]:
        return f"ended before any model call ({state.study_starts[start]['aborted']})"
    return "no model call was reserved and no reason was recorded (still running, or it was cut off)"


def check_browser() -> str:
    """Start the game's browser once. Returns its version."""
    with referee.Referee() as started:
        return started.browser_version


def check_sandbox() -> str:
    """Build the player's Python and start it once in the sandbox, doing nothing. Returns the image's digest."""
    image = runtime_image.build()
    isolation.reset_profile()
    player = isolation.launch(runtime_image.python_executable(image), ["-I", "-S", "-B", "-c", "print('ready')"], cwd=image,
                              extra_readable=runtime_image.external_libraries(image))
    try:
        player.stdin.close()
        code = player.wait(60)
        if code != 0:
            raise isolation.IsolationUnavailable(f"it ended with {code}: {player.stderr.read(300).decode('utf-8', 'replace').strip()}"
                                                 if code is not None else "it did not end within a minute")
        return runtime_image.verify(image)["digest"]
    finally:
        player.close()
        isolation.reset_profile()


def session_name(out: Path) -> str:
    """The folder's real name, however the path is spelled."""
    return Path(out).resolve().name


def check_ready(session: live_transport.LiveSession, out: Path) -> dict[str, str]:
    """Everything that would stop the session at its start, before a person is asked anything. Returns what it found on this computer."""
    refused = live_transport.LiveGateRefused
    live_transport.refuse_used_approval(session)
    if not session_name(out):
        raise refused("--out must name a new folder")
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise refused(f"{out} already holds records, which are never overwritten; give --out a new name")
    reason = isolation.supported()
    if reason:
        raise refused(reason)
    exposed = isolation.exposed_user_environment_secrets()
    if exposed:
        raise refused(f"the player's sandbox could read these user environment variables, which look like credentials: {exposed}. Remove them "
                      "(Windows Settings, \"Edit environment variables for your account\"), then open a new PowerShell window")
    if not live_transport.trusts_any_certificate():
        raise refused("this Python has no list of trusted certificates, so it cannot connect to the provider. With Python from python.org on a "
                      "Mac, double-click \"Install Certificates.command\" in the Python folder of Applications once")
    try:
        image = check_sandbox()
    except Exception as exc:  # noqa: BLE001 - whatever it is, the player cannot be isolated
        raise refused(f"the player's sandbox does not start ({type(exc).__name__}: {str(exc)[:300]})") from None
    try:
        browser = check_browser()
    except Exception as exc:  # noqa: BLE001 - whatever it is, the game cannot be shown
        raise refused(f"the game's browser does not start ({type(exc).__name__}). Install it with: python -m playwright install chromium") from None
    return {"Runtime-image digest": str(image), "Platform (OS build)": platform.platform(),
            "Chromium build": f"{browser}, Playwright {metadata.version('playwright')}"}


def show_computer(found: dict[str, str], *, stdout: TextIO) -> None:
    """The same names as in the pre-registration record, so that a person can compare them line by line."""
    stdout.write("This computer now:\n" + "".join(f"  {name}: {value}\n" for name, value in found.items())
                 + "Compare these lines with the pre-registration in PROJECT.md. If one differs, stop with Ctrl+C. Nothing is used up yet.\n\n")
    stdout.flush()


def warn_about_an_old_key(session: live_transport.LiveSession, *, stderr: TextIO) -> None:
    if session.credential_age > live_transport.KEY_AGE_WARNING:
        days = session.credential_age.days
        stderr.write(f"WARNING: the key file is {days} day{'s' if days > 1 else ''} old. If you made a new key since, stop with Ctrl+C and store that one.\n")


STUDY_UNUSED = ("The study is not used up: no model call was reserved. This start is recorded in the ledger and must be reported. This approval "
                "file is spent: another start needs a new approval file and a new --out folder.")


def study_verdict(session: live_transport.LiveSession, reason: str) -> str:
    """Whether the study is used, after a start of it ended without a finished session. Records a start that never reached a call."""
    if live_transport.note_study_abort(session, reason):
        return STUDY_UNUSED
    try:
        used = session.ledger.state().study_used is not None
    except (spend_ledger.LedgerCorrupt, OSError):
        return "The ledger cannot be read, so it is not known whether the study is used up. Nothing can start until it can be read."
    return "The study is over: it is reported as it is, and there is no second one." if used else "This start was already recorded as ended."


def explain_stop(exc: BaseException, session: live_transport.LiveSession, *, out: Path, ledger_path: Path, stderr: TextIO) -> None:
    """The session broke off without its report. Say what counts and what to do, instead of a traceback."""
    stderr.write(f"\nSTOPPED: the session broke off ({type(exc).__name__}: {model_gateway.redact(exc, 300)}). No further call is made.\n"
                 + (study_verdict(session, f"the session broke off: {type(exc).__name__}") if live_transport.is_study(session.authorization) else
                    "This attempt is over and its approval is used: another attempt needs a new approval.") + f" Keep any records in {out} and report it.\n")
    try:
        state = session.ledger.state()
    except (spend_ledger.LedgerCorrupt, OSError) as problem:
        stderr.write(f"The ledger cannot be read: {problem}\n")
        return
    count = len(state.open_reservations)
    stderr.write(f"Counted in total: {spend_ledger.money(state.committed)}.\n")
    if session.transport.requests_sent == 0 and not count:
        stderr.write("In this attempt no call was made and nothing was spent.\n")
        return
    if count:
        stderr.write(f"{count} charge{'s are' if count > 1 else ' is'} still open: the real cost is unknown, so the worst case counts.\n")
    stderr.write("Compare with the Console a day later. This lists the charges, and can correct one:\n"
                 f"  python -m rewardbench.blindplay.live_session reconcile --ledger \"{ledger_path}\"\n")


def run_session(session: live_transport.LiveSession, *, out: Path, ledger_path: Path, player_label: str) -> dict[str, Any]:
    """One model session through the isolated host. Every session is reported, whatever happens."""
    config = session.config
    gateway = model_gateway.VisionGateway(config, session.adapter, session.transport, session.ledger, session_id=session_name(out))
    manifest = host_mod.Host(host_mod.HostConfig(
        out=Path(out), mode="model", keyset=config.keyset, max_episodes=config.max_episodes,
        episode_frame_budget=config.episode_frame_budget, max_wall_seconds=config.max_wall_seconds,
        max_requests=config.max_game_requests, player_label=player_label), gateway=gateway).run()
    return {"host_status": manifest["status"], "gateway": manifest["gateway_session"], "player_is_ai": manifest["player_is_ai"],
            "audit": offline_demo.audit_session(Path(out), Path(ledger_path))}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rewardbench.blindplay.live_session", description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    form = commands.add_parser("template", help="print the provisional authorization; this approves nothing")
    form.add_argument("--study", action="store_true", help="for the study instead of the smoke test")
    form.add_argument("--smoke-session", type=Path, help="study only: the folder with the smoke test's records")
    form.add_argument("--ledger", type=Path, help="study only: the live ledger, for what is left of the cap")
    run = commands.add_parser("run", help="refuses while the live gate is closed")
    run.add_argument("--authorization", type=Path, required=True)
    run.add_argument("--credential", type=Path, required=True)
    run.add_argument("--ledger", type=Path, required=True)
    run.add_argument("--out", type=Path, required=True, help="new, empty directory")
    run.add_argument("--smoke-session", type=Path, help="study only: the folder with the smoke test's records")
    run.add_argument("--owner-password-file", type=Path, help="private file with the password the owner just typed, instead of a terminal")
    run.add_argument("--console-total", help="with --owner-password-file: the project's total in USD, as the owner read it in the Console")
    fix = commands.add_parser("reconcile", help="list the ledger's charges, or correct one from the provider's Console")
    fix.add_argument("--ledger", type=Path, required=True)
    fix.add_argument("--charge", help="the charge's id, as listed")
    fix.add_argument("--amount", help="what it really cost, in USD")
    fix.add_argument("--note", help="where that number comes from")
    args = parser.parse_args(argv)
    if args.command == "run" and (args.owner_password_file is None) != (args.console_total is None):
        parser.error("--owner-password-file and --console-total belong together")
    if args.command == "template":
        if args.study != bool(args.smoke_session and args.ledger) or bool(args.smoke_session) != bool(args.ledger):
            parser.error("--study, --smoke-session and --ledger belong together")
        try:
            form_text = json.dumps(study_template(args.smoke_session, args.ledger) if args.study else template(), indent=2)
        except (live_transport.LiveGateRefused, spend_ledger.LedgerCorrupt) as exc:
            print(f"REFUSED: {exc}", file=sys.stderr)
            return 3
        print(form_text)
        return 0
    if args.command == "reconcile":
        try:
            reconcile(args.ledger, args.charge, args.amount, args.note, stdin=sys.stdin, stdout=sys.stdout)
        except (live_transport.LiveGateRefused, spend_ledger.LedgerCorrupt) as exc:
            print(f"REFUSED: {exc}", file=sys.stderr)
            return 3
        return 0
    try:
        session = live_transport.open_gate(authorization_path=args.authorization, credential_path=args.credential, ledger_path=args.ledger,
                                           **({"smoke_session": args.smoke_session} if args.smoke_session else {}))
        warn_about_an_old_key(session, stderr=sys.stderr)
        found = check_ready(session, args.out)
        if live_transport.is_study(session.authorization):
            show_computer(found, stdout=sys.stdout)
        if args.owner_password_file is None:
            confirm_console_total(session, stdin=sys.stdin, stdout=sys.stdout)
        else:       # the password first: without it nothing is recorded
            require_password(session.authorization, args.owner_password_file, args.credential.with_name(owner_password.FILE_NAME), stdout=sys.stdout)
            accept_console_total(session, args.console_total)
        live_transport.check_study_ledger(session.authorization, session.ledger)    # money counted just now changes what is left
        if args.owner_password_file is None:
            require_human(session.authorization, stdin=sys.stdin, stdout=sys.stdout)
        live_transport.check_key(session)
    except KeyboardInterrupt:
        print("\nREFUSED: stopped before the start. No model was called, nothing was spent, and this approval can still be used", file=sys.stderr)
        return 3
    except OSError as exc:
        print(f"REFUSED: a file could not be read or written: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3
    except (model_gateway.LiveCallsDisabled, live_transport.LiveGateRefused, spend_ledger.LedgerCorrupt) as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 3
    try:
        try:
            live_transport.claim_approval(session, session_name(args.out))
        except live_transport.LiveGateRefused as exc:
            print(f"REFUSED: {exc}", file=sys.stderr)
            return 3
        report = run_session(session, out=args.out, ledger_path=args.ledger,
                             player_label=f"{session.authorization.model_id} (AI, authorized by {session.authorization.approved_by})")
    except (Exception, KeyboardInterrupt) as exc:  # noqa: BLE001 - the host has already recorded it and closed everything
        explain_stop(exc, session, out=args.out, ledger_path=args.ledger, stderr=sys.stderr)
        return 4
    finally:
        live_transport.release_study(session)
    print(json.dumps(report, indent=2, default=str))
    if live_transport.is_study(session.authorization) and live_transport.note_study_abort(
            session, f"the session ended without a model call: {report['host_status']}"):
        print(f"\nSTOPPED: {STUDY_UNUSED}", file=sys.stderr)
        return 4
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
