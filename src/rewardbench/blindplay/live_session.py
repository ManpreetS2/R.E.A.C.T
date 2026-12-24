"""Command line for one separately authorized model session. **While the gate is closed, ``run`` always refuses.**

    python -m rewardbench.blindplay.live_session template
    python -m rewardbench.blindplay.live_session run --authorization FILE --credential FILE --ledger FILE --out DIR
    python -m rewardbench.blindplay.live_session reconcile --ledger FILE [--charge ID --amount USD --note TEXT]

``template`` prints the provisional authorization for the owner to review, change and fill in. Printing it approves nothing.
``run`` needs an open gate (see ``live_transport``) and then a person at a real terminal, who types the total already spent
according to the provider's Console (local files cannot show every lost record) and then an exact sentence, so no
script or automated agent can start spending on its own.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any, TextIO

from rewardbench.blindplay import host as host_mod, live_transport, model_gateway, offline_demo, spend_ledger


def template() -> dict[str, Any]:
    settings = dict(live_transport.PILOT_CANDIDATE)
    return {"schema": live_transport.AUTHORIZATION_SCHEMA, "approved_by": "OWNER_NAME", "approved_utc": "OWNER_ISO_TIME_UTC",
            "expires_utc": "OWNER_ISO_TIME_UTC", "pricing_verified_utc": "OWNER_ISO_TIME_UTC", "git_commit": "OWNER_COMMIT",
            "config_sha256": live_transport.build_config(settings).sha256(), **settings}


def confirmation_sentence(auth: live_transport.LiveAuthorization) -> str:
    return f"SPEND UP TO {auth.session_cap_usd} USD ON {auth.model_id}"


def require_human(auth: live_transport.LiveAuthorization, *, stdin: TextIO, stdout: TextIO) -> None:
    if not stdin.isatty():
        raise live_transport.LiveGateRefused("a person must confirm at a real terminal; input is not a terminal")
    sentence = confirmation_sentence(auth)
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
    charge = session.ledger.reserve(session="console-total", call=0, worst_case=missing, session_cap=cap, cumulative_cap=cap)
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


def run_session(session: live_transport.LiveSession, *, out: Path, ledger_path: Path, player_label: str) -> dict[str, Any]:
    """One model session through the isolated host. Every session is reported, whatever happens."""
    config = session.config
    gateway = model_gateway.VisionGateway(config, session.adapter, session.transport, session.ledger, session_id=Path(out).name)
    manifest = host_mod.Host(host_mod.HostConfig(
        out=Path(out), mode="model", keyset=config.keyset, max_episodes=config.max_episodes,
        episode_frame_budget=config.episode_frame_budget, max_wall_seconds=config.max_wall_seconds,
        max_requests=config.max_game_requests, player_label=player_label), gateway=gateway).run()
    return {"host_status": manifest["status"], "gateway": manifest["gateway_session"], "player_is_ai": manifest["player_is_ai"],
            "audit": offline_demo.audit_session(Path(out), Path(ledger_path))}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rewardbench.blindplay.live_session", description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("template", help="print the provisional authorization; this approves nothing")
    run = commands.add_parser("run", help="refuses while the live gate is closed")
    run.add_argument("--authorization", type=Path, required=True)
    run.add_argument("--credential", type=Path, required=True)
    run.add_argument("--ledger", type=Path, required=True)
    run.add_argument("--out", type=Path, required=True, help="new, empty directory")
    fix = commands.add_parser("reconcile", help="list the ledger's charges, or correct one from the provider's Console")
    fix.add_argument("--ledger", type=Path, required=True)
    fix.add_argument("--charge", help="the charge's id, as listed")
    fix.add_argument("--amount", help="what it really cost, in USD")
    fix.add_argument("--note", help="where that number comes from")
    args = parser.parse_args(argv)
    if args.command == "template":
        print(json.dumps(template(), indent=2))
        return 0
    if args.command == "reconcile":
        try:
            reconcile(args.ledger, args.charge, args.amount, args.note, stdin=sys.stdin, stdout=sys.stdout)
        except (live_transport.LiveGateRefused, spend_ledger.LedgerCorrupt) as exc:
            print(f"REFUSED: {exc}", file=sys.stderr)
            return 3
        return 0
    try:
        session = live_transport.open_gate(authorization_path=args.authorization, credential_path=args.credential, ledger_path=args.ledger)
        confirm_console_total(session, stdin=sys.stdin, stdout=sys.stdout)
        require_human(session.authorization, stdin=sys.stdin, stdout=sys.stdout)
    except (model_gateway.LiveCallsDisabled, live_transport.LiveGateRefused, spend_ledger.LedgerCorrupt) as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 3
    report = run_session(session, out=args.out, ledger_path=args.ledger,
                         player_label=f"{session.authorization.model_id} (AI, authorized by {session.authorization.approved_by})")
    print(json.dumps(report, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
