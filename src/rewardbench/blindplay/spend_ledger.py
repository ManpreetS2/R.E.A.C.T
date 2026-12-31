"""Durable, fail-closed spending ledger for model calls.

TRUSTED HOST SIDE. An append-only JSON-lines file, hash-chained, fsynced, and re-read under an OS file lock on every
operation, so concurrent or resumed sessions share one cumulative total.

The rule that makes the caps safe: **a reservation for the call's worst-case cost is durable before the call is made,
and it counts as spent until it is settled.** A crash at any moment therefore overstates spending, never understates it.
An unsettled reservation stays charged at its worst case until the owner records the invoice with ``reconcile``.

A ledger is bound at creation to a ``mode``. Offline mock money and real money can never share a file.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import ROUND_CEILING, Decimal
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

SCHEMA = "react.blindplay.spend-ledger.v1"
MODE_OFFLINE_MOCK = "offline-mock"
MODE_LIVE = "live"
MODE_LOCAL_ZERO = "local-zero"
_GENESIS = "0" * 64
_MICRO = Decimal("0.000000001")
CONSOLE_SESSION = "console/total"   # money a person read in the Console. No folder name can contain "/", so no session can be called this


class BudgetExceeded(RuntimeError):
    """The call was not made: its worst-case cost does not fit under a cap."""

    def __init__(self, scope: str, detail: str) -> None:
        super().__init__(f"{scope} cap: {detail}")
        self.scope = scope


class ApprovalUsed(RuntimeError):
    """This approval has already paid for an attempt."""


class StudyStarted(RuntimeError):
    """The one study is used: a model call was reserved for it."""


class LedgerCorrupt(RuntimeError):
    """The ledger cannot be trusted. Nothing may be spent until a human has looked at it; it is never auto-repaired."""


def usd(value: Any) -> Decimal:
    """A non-negative finite USD amount, rounded up to 1e-9. Floats are refused: they cannot represent money exactly."""
    if isinstance(value, (float, bool)):
        raise ValueError("money must be a str, int or Decimal, not a float")
    amount = Decimal(value)
    if not amount.is_finite() or amount < 0:
        raise ValueError(f"not a valid USD amount: {value!r}")
    return amount.quantize(_MICRO, rounding=ROUND_CEILING)


def _recorded(value: Any) -> Decimal:
    """An amount as ``usd`` writes it. A correct hash chain does not make a negative or impossible one true."""
    if not isinstance(value, str):
        raise ValueError(f"not a recorded USD amount: {value!r}")
    return usd(value)


def _explained(charged: Decimal, worst: Decimal, basis: Any, detail: Any) -> bool:
    """A call can only cost more than was reserved for it if the provider's own usage says so. Then it is booked in full."""
    return charged <= worst or (isinstance(basis, str) and basis.startswith(("provider_usage", "model_mismatch", "above_list_price"))
                                and isinstance(detail, dict) and isinstance(detail.get("usage"), dict))


def money(amount: Decimal) -> str:
    """For people: ``$0.00``, ``$0.0105``. Never ``0E-9`` or a tail of zeros."""
    whole, _, cents = f"{amount:.9f}".partition(".")
    return f"${whole}.{cents.rstrip('0').ljust(2, '0')}"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _canonical(record: dict[str, Any]) -> bytes:
    return json.dumps(record, sort_keys=True, separators=(",", ":")).encode("utf-8")


@contextmanager
def _locked(path: Path, *, timeout: float = 30.0) -> Iterator[None]:
    """An OS lock, released by the kernel if this process dies. A stale lock can therefore never block recovery."""
    lock = open(path.with_name(path.name + ".lock"), "a+b")
    deadline = time.monotonic() + timeout
    try:
        if sys.platform == "win32":
            import msvcrt
            lock.seek(0)
            while True:
                try:
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() > deadline:
                        raise LedgerCorrupt(f"could not lock {path.name} within {timeout} s") from None
                    time.sleep(0.02)
            try:
                yield
            finally:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            while True:
                try:
                    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    if time.monotonic() > deadline:
                        raise LedgerCorrupt(f"could not lock {path.name} within {timeout} s") from None
                    time.sleep(0.02)
            try:
                yield
            finally:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
    finally:
        lock.close()


@dataclass
class LedgerState:
    spent: Decimal = Decimal(0)                     # settled, reconciled and opening balance
    reserved: Decimal = Decimal(0)                  # open reservations at their worst case
    session_total: dict[str, Decimal] = field(default_factory=dict)   # settled + open, per session
    open_reservations: dict[str, dict[str, Any]] = field(default_factory=dict)
    settled_reservations: dict[str, dict[str, Any]] = field(default_factory=dict)
    records: int = 0
    opening: Decimal = Decimal(0)                   # only the recorded opening balance, never later charges
    approvals_used: list[dict[str, Any]] = field(default_factory=list)
    study_starts: dict[str, dict[str, Any]] = field(default_factory=dict)   # every start of the study by its id; "aborted" says why
    study_used: str | None = None                   # the start that reserved the first model call. From then on there is no other

    @property
    def study_session(self) -> str | None:
        """The one study session, once a model call was reserved for it."""
        return None if self.study_used is None else self.study_starts[self.study_used]["session"]

    def used_by(self, approved: datetime) -> str | None:
        """The session that used the approval given at ``approved``: it claimed it, or anything was claimed or charged since."""
        for r in self.approvals_used:
            if datetime.fromisoformat(r["approved_utc"]) == approved or datetime.fromisoformat(r["utc"]) >= approved:
                return r["session"]
        for r in (*self.open_reservations.values(), *self.settled_reservations.values()):
            if r["session"] != CONSOLE_SESSION and datetime.fromisoformat(r["utc"]) >= approved:
                return r["session"]
        return None

    @property
    def committed(self) -> Decimal:
        return self.spent + self.reserved


class SpendLedger:
    def __init__(self, path: Path, *, mode: str) -> None:
        if mode not in (MODE_OFFLINE_MOCK, MODE_LIVE, MODE_LOCAL_ZERO):
            raise ValueError(f"unknown ledger mode {mode!r}")
        self.path = Path(path)
        self.mode = mode
        self._witness: Callable[[str, Decimal], None] | None = None
        self.study_start: str | None = None         # the start of the study that this object claimed
        self.on_study_used: Callable[[], None] | None = None    # called once, after the first reservation and before its call
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with _locked(self.path):
            records, tip, torn = self._read()
            if not records:
                self._append({"event": "ledger_created", "schema": SCHEMA, "mode": mode}, tip, torn)
            elif records[0].get("mode") != mode or records[0].get("schema") != SCHEMA:
                raise LedgerCorrupt(f"{self.path.name} belongs to mode {records[0].get('mode')!r}, not {mode!r}")

    # ------------------------------------------------------------------ file
    def _read(self) -> tuple[list[dict[str, Any]], str, bool]:
        """Verified records, the chain tip, and whether a torn final line (a crash mid-write) must be sealed off."""
        if not self.path.exists():
            return [], _GENESIS, False
        data = self.path.read_bytes()
        lines = data.split(b"\n")
        trailing = lines.pop()              # b"" when the file ends in a newline
        torn = bool(trailing)
        records: list[dict[str, Any]] = []
        tip = _GENESIS
        previous_invalid = False
        for number, line in enumerate(lines, 1):
            try:
                entry = json.loads(line)
                body = {k: v for k, v in entry.items() if k != "sha256"}
                if entry["prev_sha256"] != tip or hashlib.sha256(_canonical(body)).hexdigest() != entry["sha256"]:
                    raise ValueError("hash chain broken")
            except (ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
                # The only tolerated damage: one unterminated fragment that a later append sealed off with a marker.
                if number == len(lines) or previous_invalid:
                    raise LedgerCorrupt(f"{self.path.name} line {number}: {exc}") from None
                previous_invalid = True
                continue
            if previous_invalid and entry.get("event") != "torn_write_sealed":
                raise LedgerCorrupt(f"{self.path.name} line {number - 1} is damaged")
            previous_invalid = False
            tip = entry["sha256"]
            records.append(entry)
        return records, tip, torn

    def _append(self, record: dict[str, Any], tip: str, torn: bool) -> str:
        if torn:   # the fragment's write never finished, so what it described never happened (see reserve)
            tip = self._write_line({"event": "torn_write_sealed"}, tip, prefix=b"\n")
        return self._write_line(record, tip)

    def _write_line(self, record: dict[str, Any], tip: str, prefix: bytes = b"") -> str:
        body = dict(record, utc=_now(), prev_sha256=tip)
        digest = hashlib.sha256(_canonical(body)).hexdigest()
        with open(self.path, "ab") as f:
            f.write(prefix + _canonical(dict(body, sha256=digest)) + b"\n")
            f.flush()
            os.fsync(f.fileno())
        if self._witness is not None:
            self._witness(digest, self._state(self._read()[0]).committed)
        return digest

    @classmethod
    def _state(cls, records: list[dict[str, Any]]) -> LedgerState:
        try:
            return cls._add_up(records)
        except (ValueError, ArithmeticError, KeyError, TypeError, AttributeError) as exc:
            raise LedgerCorrupt(f"an entry cannot be true ({type(exc).__name__}: {str(exc)[:200]})") from None

    @staticmethod
    def _add_up(records: list[dict[str, Any]]) -> LedgerState:
        state = LedgerState(records=len(records))
        for r in records:
            event = r["event"]
            if event == "opening_balance":
                state.spent += _recorded(r["amount_usd"])
                state.opening += _recorded(r["amount_usd"])
            elif event == "approval_used":
                state.approvals_used.append(r)
                if r.get("study"):
                    state.study_starts[r["study_start"]] = dict(r)
            elif event == "study_start_aborted":
                state.study_starts[r["study_start"]]["aborted"] = r["reason"]
            elif event == "reserve":
                if r["reservation"] in state.open_reservations or r["reservation"] in state.settled_reservations:
                    raise LedgerCorrupt(f"reservation {r['reservation']} made twice")
                start = r.get("study_start") or next((k for k, s in state.study_starts.items() if s["session"] == r["session"]), None)
                if start is not None and state.study_used is None:
                    state.study_used = state.study_starts[start]["study_start"]
                worst = _recorded(r["worst_case_usd"])
                state.open_reservations[r["reservation"]] = r
                state.reserved += worst
                state.session_total[r["session"]] = state.session_total.get(r["session"], Decimal(0)) + worst
            elif event in ("settle", "reconcile"):
                reservation = r["reservation"]
                opened = state.open_reservations.pop(reservation, None) or state.settled_reservations.get(reservation)
                if opened is None:
                    raise LedgerCorrupt(f"{event} of unknown reservation {reservation}")
                previous = Decimal(state.settled_reservations[reservation]["charged_usd"]) \
                    if reservation in state.settled_reservations else None
                charged = _recorded(r["charged_usd"])
                if event == "reconcile" and not r["note"].strip():
                    raise LedgerCorrupt(f"the correction of reservation {reservation} has no note")
                if event == "settle" and not _explained(charged, Decimal(opened["worst_case_usd"]), r["basis"], r["detail"]):
                    raise LedgerCorrupt(f"reservation {reservation} is settled above its amount without the provider's usage")
                if previous is None:
                    state.reserved -= Decimal(opened["worst_case_usd"])
                    state.spent += charged
                    delta = charged - Decimal(opened["worst_case_usd"])
                else:
                    if event == "settle":
                        raise LedgerCorrupt(f"reservation {reservation} settled twice")
                    state.spent += charged - previous
                    delta = charged - previous
                session = opened["session"]
                state.session_total[session] = state.session_total.get(session, Decimal(0)) + delta
                state.settled_reservations[reservation] = {**opened, "charged_usd": r["charged_usd"]}
        return state

    # ------------------------------------------------------------------ operations
    def state(self) -> LedgerState:
        with _locked(self.path):
            return self._state(self._read()[0])

    def follow(self, witness: Callable[[str, Decimal], None], *, seen: Iterable[str]) -> None:
        """Tell ``witness`` the chain tip and the committed total, now and after every entry, so that an older copy of this
        file can be recognised later. ``seen`` are tips witnessed before; one that is not in this chain is refused.
        If the witness raises, so does the operation: a reservation that nobody witnessed never becomes a call."""
        with _locked(self.path):
            records, tip, _ = self._read()
            if not set(seen) <= {r["sha256"] for r in records}:
                raise LedgerCorrupt(f"{self.path.name} is an older or different copy: it lacks entries recorded earlier")
            self._witness = witness
            witness(tip, self._state(records).committed)

    def record_console_total(self, amount: Any, *, confirmed_with: str = "terminal") -> None:
        """What a person read in the provider's Console before a session. It is evidence and changes no total."""
        with _locked(self.path):
            _, tip, torn = self._read()
            self._append({"event": "console_total_confirmed", "amount_usd": str(usd(amount)), "confirmed_with": confirmed_with}, tip, torn)

    def record_key_check(self, outcome: str) -> None:
        """That the key is being checked, and what came of it. The check is free and changes no total."""
        with _locked(self.path):
            _, tip, torn = self._read()
            self._append({"event": "key_check", "outcome": outcome}, tip, torn)

    def record_opening_balance(self, amount: Any, note: str) -> None:
        """Spending recorded elsewhere that counts toward the cumulative cap. Only into an unused ledger."""
        with _locked(self.path):
            records, tip, torn = self._read()
            if len(records) != 1:
                raise ValueError("an opening balance can only be recorded in a new ledger")
            self._append({"event": "opening_balance", "amount_usd": str(usd(amount)), "note": note}, tip, torn)

    def claim(self, approved: datetime, *, session: str, study: bool = False) -> None:
        """Use up the approval given at ``approved``, or raise ``ApprovalUsed``. Looking and writing happen under one lock,
        so of two starts at the same moment only one gets it. Once the study is used nothing can start any more (``StudyStarted``).
        ``study`` records a start of it, which uses the study only with its first reservation."""
        with _locked(self.path):
            records, tip, torn = self._read()
            state = self._state(records)
            if state.study_session is not None:
                raise StudyStarted(state.study_session)
            mine = [r["session"] for r in state.study_starts.values()]
            if session in (state.session_total if study else mine):
                raise ValueError(f"the name {session!r} already belongs to another session")
            used_by = state.used_by(approved)
            if used_by is not None:
                raise ApprovalUsed(used_by)
            self._append({"event": "approval_used", "approved_utc": approved.isoformat(), "session": session,
                          **({"study": True, "study_start": tip} if study else {})}, tip, torn)
            if study:
                self.study_start = tip

    def record_study_abort(self, reason: str) -> bool:
        """That the claimed start of the study ended before any call was reserved. Returns False, and records nothing, if one was."""
        with _locked(self.path):
            records, tip, torn = self._read()
            state = self._state(records)
            if self.study_start is None or state.study_used is not None or "aborted" in state.study_starts[self.study_start]:
                return state.study_used is None
            self._append({"event": "study_start_aborted", "study_start": self.study_start, "reason": reason}, tip, torn)
            return True

    def reserve(self, *, session: str, call: int, worst_case: Any, session_cap: Any, cumulative_cap: Any,
                detail: dict[str, Any] | None = None) -> str:
        """Durably reserve ``worst_case`` or raise ``BudgetExceeded``. Must return before the provider is contacted."""
        worst, session_limit, cumulative_limit = usd(worst_case), usd(session_cap), usd(cumulative_cap)
        with _locked(self.path):
            records, tip, torn = self._read()
            state = self._state(records)
            if state.study_used not in (None, self.study_start) and session != CONSOLE_SESSION:
                raise StudyStarted(state.study_session)
            if self.study_start is not None and "aborted" in state.study_starts[self.study_start]:
                raise LedgerCorrupt("this start of the study was already recorded as ended")
            total = state.session_total.get(session, Decimal(0))
            if total + worst > session_limit:
                raise BudgetExceeded("session", f"{total} committed + {worst} worst case > {session_limit}")
            if state.committed + worst > cumulative_limit:
                raise BudgetExceeded("cumulative", f"{state.committed} committed + {worst} worst case > {cumulative_limit}")
            reservation = hashlib.sha256(f"{tip}:{session}:{call}".encode()).hexdigest()[:24]
            self._append({"event": "reserve", "reservation": reservation, "session": session, "call": call,
                          "worst_case_usd": str(worst), "session_cap_usd": str(session_limit),
                          "cumulative_cap_usd": str(cumulative_limit), "detail": detail or {},
                          **({"study_start": self.study_start} if self.study_start is not None else {})}, tip, torn)
            if self.study_start is not None and state.study_used is None and self.on_study_used is not None:
                self.on_study_used()
            return reservation

    def settle(self, reservation: str, *, charged: Any, basis: str, detail: dict[str, Any] | None = None) -> None:
        """Replace a reservation with what the call is believed to have cost. ``basis`` says why that is the number."""
        amount = usd(charged)
        with _locked(self.path):
            records, tip, torn = self._read()
            state = self._state(records)
            if reservation not in state.open_reservations:
                raise LedgerCorrupt(f"reservation {reservation} is not open")
            if not _explained(amount, _recorded(state.open_reservations[reservation]["worst_case_usd"]), basis, detail):
                raise LedgerCorrupt(f"{amount} is above reservation {reservation}, and only the provider's usage can explain that")
            self._append({"event": "settle", "reservation": reservation, "charged_usd": str(amount), "basis": basis,
                          "detail": detail or {}}, tip, torn)

    def reconcile(self, reservation: str, *, charged: Any, note: str) -> None:
        """Owner action: correct a charge from the provider's own record. The earlier entries stay in the chain."""
        amount = usd(charged)
        if not note.strip():
            raise ValueError("a reconciliation needs a note saying where the number came from")
        with _locked(self.path):
            records, tip, torn = self._read()
            state = self._state(records)
            if reservation not in state.open_reservations and reservation not in state.settled_reservations:
                raise LedgerCorrupt(f"unknown reservation {reservation}")
            self._append({"event": "reconcile", "reservation": reservation, "charged_usd": str(amount), "note": note},
                         tip, torn)
