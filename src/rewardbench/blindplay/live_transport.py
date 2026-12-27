"""The only code that could reach a real model, and the gate in front of it. **THE GATE IS CLOSED.**

TRUSTED HOST SIDE; never in the runtime image, never imported by ``host`` or ``model_gateway``. It has made one real
session, the M1 smoke test of 2026-12-26 (docs/M1_SMOKE_TEST_RESULT.md). Its tests use a local mock HTTP server only.

Opening the gate takes all of the following, checked in this order, and each failure refuses without side effects:

1. ``model_gateway.LIVE_CALLS_PERMITTED`` set to True in a reviewed commit (nothing else is even looked at until then),
2. no provider credential in the environment (such a variable would also switch Claude Code to API billing),
3. an owner-written authorization file: exact fields, no placeholders, not expired, recent price check, bound to the exact
   configuration hash and the exact clean git commit, thinking setting supported, the approved model and effort, prices not
   below the list, within the owner-approved limits,
4. Windows; a Mac only when the authorized commit's ``PROJECT.md`` holds the owner's dated decision for the smoke test,
5. an owner-supplied credential file outside the repository, private to the user, in the documented key format,
6. for the one study session (``StudyAuthorization``) also: only Windows, the owner's dated study decision and this exact configuration in
   the committed ``PROJECT.md``, the pre-registered code but for the flag line, a flag
   commit made directly on ``main``, no other change of ``PROJECT.md`` on ``main`` since the record,
   and the smoke test's own records, from this ledger, equal in every setting but the three that may differ,
7. a live ledger whose opening balance includes the spending already recorded elsewhere, and which is the same ledger every
   earlier live session used, not an older copy (a note beside the credential file and one in the home folder remember it).

``live_session.py`` adds a human confirmation at a real terminal on top.

Why the standard library's ``http.client`` and not a provider SDK: it is the smallest thing that can make this one request. It
reads no ambient credentials, ignores proxy variables, never retries (the gateway counts and pays for every attempt) and never
follows a redirect (which could carry the key to another host). It needs no new dependency.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import socket
import ssl
import stat
import subprocess
import sys
import time
from dataclasses import dataclass, field, fields
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Mapping

from rewardbench.blindplay import contract, model_gateway, model_providers as providers, spend_ledger

AUTHORIZATION_SCHEMA = "react.blindplay.live-authorization.v1"
STUDY_SCHEMA = "react.blindplay.live-study-authorization.v1"
ANTHROPIC_HOST = "api.anthropic.com"
MESSAGES_PATH = "/v1/messages"
# Generates nothing and is documented as "free to use" (platform.claude.com/docs/en/build-with-claude/token-counting, read 2026-12-26).
# The documentation does not say that about listing models, so the key is checked with this one.
COUNT_TOKENS_PATH = "/v1/messages/count_tokens"
KEY_CHECK_SECONDS = 30.0             # for all of it, not for each part of the answer
KEY_CHECK_MAX_BYTES = 64 * 1024
KEY_AGE_WARNING = timedelta(days=1)
ANTHROPIC_VERSION = "2023-06-01"
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_JSON_DEPTH = 64                  # a real answer nests about 5 deep; json, str and the log would fail on thousands
MAX_AUTHORIZATION_DAYS = 7
MAX_PRICE_CHECK_AGE_DAYS = 7
# Adaptive thinking is refused for now. The documentation requires thinking blocks to be echoed during tool use, while the
# last-four-screenshots policy edits history in a way that invalidates them. See docs/LIVE_TRANSPORT_PREPARATION.md.
SUPPORTED_THINKING = ("disabled",)
_ALLOWED_WIRE_FIELDS = frozenset({"model", "max_tokens", "system", "tools", "tool_choice", "messages", "output_config", "thinking"})
_AMBIENT_CREDENTIALS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL")
_KEY_FORMAT = re.compile(r"sk-ant-[A-Za-z0-9_-]{20,250}")
_PLACEHOLDER = "OWNER_"
LEDGER_NOTE = "react-live-ledger.json"
# The owner's decisions in PROJECT.md. An authorization may ask for less, never for more, and may not forget recorded spending.
APPROVED_SESSION_CAP_USD = Decimal("0.50")
APPROVED_CUMULATIVE_CAP_USD = Decimal("1.00")
RECORDED_SPENDING_USD = Decimal("0.106019")
# What a smoke-test authorization may ask for at most (D7).
APPROVED_MAX_EPISODES = 1
APPROVED_MAX_MODEL_CALLS = 30
# The study (D9, protocol sections 6 and 8): exactly this, once, and only through a ``StudyAuthorization``. Its session cap is what is
# left of the cumulative cap (D10), and nothing but these three settings may differ from the smoke test.
STUDY_NAME = "blind-play P1 v1 study"
STUDY_EPISODES = 10
STUDY_MODEL_CALLS = 150
STUDY_MAY_DIFFER = frozenset({"max_episodes", "max_model_calls", "session_cap_usd"})
# The model and effort of the M1 authorization (PROJECT.md, D2-D6). A file with a correct hash cannot name others.
APPROVED_MODEL_ID = "claude-haiku-5-5"
APPROVED_EFFORT = "low"
# Its list prices per million tokens, from https://platform.claude.com/docs/en/about-claude/pricing, read 2026-12-26. An authorization
# may state higher ones, never lower. A cache write costs up to twice the input price (one hour), a cache read a tenth of it.
LIST_PRICES_USD = {"input_per_mtok": Decimal("0.10"), "output_per_mtok": Decimal("0.50"),
                   "over_threshold_input_per_mtok": Decimal("0.50"), "over_threshold_output_per_mtok": Decimal("2.50")}
LIST_PRICE_THRESHOLD_TOKENS = 100_000    # prompts above it cost the higher prices
LIST_CACHE_WRITE_MULTIPLIER = Decimal(2)
REPOSITORY = Path(__file__).resolve().parents[3]
# Protocol section 3 and D6 fix Windows. A Mac is allowed only once this decision, dated, is a paragraph of PROJECT.md.
MAC_DECISION = (
    "On YYYY-MM-DD, I change the platform for the M1 smoke test only: it may run on my Mac instead of the Windows PC (D6, protocol "
    "section 3). It counts as one of the at most two attempts, and its cost counts toward the same $1.00. It stays excluded from all "
    "study results. The baselines and the study stay on the Windows PC, and this change does not require recording the baselines "
    "again. If the Mac attempt passes, I may still approve the second attempt on the Windows PC to check the Windows path, although "
    "no defect was fixed first (section 8). Everything else in my M1 authorization stays the same.")
# The study starts only once this decision, dated, is a paragraph of PROJECT.md at the authorized commit.
STUDY_DECISION = (
    "On YYYY-MM-DD, I approve the one study session of blind-play protocol P1 v1 (M5): one session on the Windows PC, 10 episodes, at "
    "most 150 model calls, and a session cap equal to what is left of the $1.00 cumulative cap. The smoke test passed, including my check "
    "of its cost in the Console, and the pre-registration record of section 14 is in this file. The study is used up when its first model "
    "call is reserved in the ledger. If it ends early after that, it is reported as it is, and it is not repeated or resumed. A start that "
    "breaks before that has seen no answer of the model. It is reported too, and may be started again with a new approval file.")
FLAG_FILE = "src/rewardbench/blindplay/model_gateway.py"
FLAG_LINE = "\nLIVE_CALLS_PERMITTED = {}\n"
DISABLED_MESSAGE = ("live model calls are disabled (model_gateway.LIVE_CALLS_PERMITTED is False). Enabling them needs owner "
                    "authorization, pre-registration and a reviewed commit; see docs/LIVE_TRANSPORT_PREPARATION.md")

# PROVISIONAL engineering proposal from the Mission 015B brief. Not an approval, not permission to spend, not the final study.
PILOT_CANDIDATE: dict[str, Any] = {
    "provider": "anthropic", "model_id": "claude-haiku-5-5", "effort": "low", "thinking": "disabled",
    "keyset": contract.V2.keyset, "max_episodes": 1, "max_model_calls": 30,
    "session_cap_usd": "0.50", "cumulative_cap_usd": "1.00", "opening_balance_usd": "0.106019",
    "input_per_mtok": "0.10", "output_per_mtok": "0.50", "threshold_input_tokens": 100000,
    "over_threshold_input_per_mtok": "0.50", "over_threshold_output_per_mtok": "2.50",
    "pricing_source": "https://platform.claude.com/docs/en/about-claude/pricing",
}


class LiveGateRefused(RuntimeError):
    """The gate stays closed. Messages name what is wrong and never contain a credential."""


@dataclass(frozen=True)
class LiveAuthorization:
    schema: str
    approved_by: str
    approved_utc: str
    expires_utc: str
    pricing_verified_utc: str
    git_commit: str
    config_sha256: str
    provider: str
    model_id: str
    effort: str
    thinking: str
    keyset: str
    max_episodes: int
    max_model_calls: int
    session_cap_usd: str
    cumulative_cap_usd: str
    opening_balance_usd: str
    input_per_mtok: str
    output_per_mtok: str
    threshold_input_tokens: int
    over_threshold_input_per_mtok: str
    over_threshold_output_per_mtok: str
    pricing_source: str


@dataclass(frozen=True)
class StudyAuthorization(LiveAuthorization):
    """Its own schema and fields, so that no smoke-test file can become a study by a changed number."""
    study: str
    smoke_session: str
    smoke_git_commit: str
    smoke_config_sha256: str
    preregistered_commit: str


def is_study(auth: LiveAuthorization) -> bool:
    return isinstance(auth, StudyAuthorization)


def build_config(settings: Mapping[str, Any]) -> model_gateway.GatewayConfig:
    """The one place a live configuration is assembled. Everything not named here keeps the P1 default."""
    pricing = model_gateway.ModelPricing(
        settings["input_per_mtok"], settings["output_per_mtok"], source=settings["pricing_source"],
        threshold_input_tokens=settings["threshold_input_tokens"],
        over_threshold_input_per_mtok=settings["over_threshold_input_per_mtok"],
        over_threshold_output_per_mtok=settings["over_threshold_output_per_mtok"])
    return model_gateway.GatewayConfig(
        provider_id=settings["provider"], model_id=settings["model_id"], pricing=pricing, keyset=settings["keyset"],
        session_cap_usd=settings["session_cap_usd"], cumulative_cap_usd=settings["cumulative_cap_usd"],
        max_episodes=settings["max_episodes"], max_model_calls=settings["max_model_calls"],
        adapter_settings=(("effort", settings["effort"]), ("thinking", settings["thinking"])))


_GIT = ("git", "--no-replace-objects")      # the commits as they are, not as a local `git replace` shows them


def git_state() -> dict[str, Any]:
    try:
        head = subprocess.run([*_GIT, "rev-parse", "HEAD"], cwd=REPOSITORY, capture_output=True, text=True, timeout=10)
        status = subprocess.run([*_GIT, "status", "--porcelain"], cwd=REPOSITORY, capture_output=True, text=True, timeout=10)
        if head.returncode != 0 or status.returncode != 0:   # a failed status prints nothing, which must not read as "clean"
            return {"commit": None, "dirty": None}
        return {"commit": head.stdout.strip() or None, "dirty": bool(status.stdout.strip())}
    except (OSError, subprocess.SubprocessError):
        return {"commit": None, "dirty": None}


def _utc(value: str, name: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        raise LiveGateRefused(f"authorization field {name} is not an ISO 8601 time") from None
    if parsed.tzinfo is None:
        raise LiveGateRefused(f"authorization field {name} needs a time zone")
    return parsed


def load_authorization(path: Path) -> LiveAuthorization:
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise LiveGateRefused(f"cannot read the authorization file: {type(exc).__name__}") from None
    except (ValueError, RecursionError):
        raise LiveGateRefused("the authorization file is not valid JSON") from None
    kind = StudyAuthorization if isinstance(raw, dict) and raw.get("schema") == STUDY_SCHEMA else LiveAuthorization
    expected = {f.name for f in fields(kind)}
    if not isinstance(raw, dict) or set(raw) != expected:
        raise LiveGateRefused("the authorization file must have exactly the template's fields")
    if raw["schema"] != (STUDY_SCHEMA if kind is StudyAuthorization else AUTHORIZATION_SCHEMA):
        raise LiveGateRefused("unknown authorization schema")
    for name, kinds in ((f.name, f.type) for f in fields(kind)):
        wanted = int if kinds == "int" else str
        if type(raw[name]) is not wanted:
            raise LiveGateRefused(f"authorization field {name} has the wrong type")
        if wanted is str and (_PLACEHOLDER in raw[name] or not raw[name].strip()):
            raise LiveGateRefused(f"authorization field {name} has not been filled in by the owner")
    return kind(**raw)


def _check_authorization(auth: LiveAuthorization, config: model_gateway.GatewayConfig, *, now: datetime, state: Mapping[str, Any]) -> None:
    if auth.provider != "anthropic":
        raise LiveGateRefused("only the anthropic adapter has a live transport")
    if auth.thinking not in SUPPORTED_THINKING:
        raise LiveGateRefused(f"thinking {auth.thinking!r} is not supported by the live gate: {SUPPORTED_THINKING}")
    if auth.config_sha256 != config.sha256():
        raise LiveGateRefused("the authorization's config_sha256 does not match its own settings")
    if auth.model_id != APPROVED_MODEL_ID or auth.effort != APPROVED_EFFORT:
        raise LiveGateRefused(f"only {APPROVED_MODEL_ID} at effort {APPROVED_EFFORT} is approved, not {auth.model_id!r} at {auth.effort!r}")
    for name, listed in LIST_PRICES_USD.items():
        if getattr(config.pricing, name) < listed:
            raise LiveGateRefused(f"{name} is below the list price of ${listed}")
    if auth.threshold_input_tokens > LIST_PRICE_THRESHOLD_TOKENS or config.pricing.cache_write_multiplier < LIST_CACHE_WRITE_MULTIPLIER:
        raise LiveGateRefused("the price threshold or the cache price is below the list price")
    if not is_study(auth) and spend_ledger.usd(auth.session_cap_usd) > APPROVED_SESSION_CAP_USD:
        raise LiveGateRefused(f"the session cap is above the approved ${APPROVED_SESSION_CAP_USD}")
    if spend_ledger.usd(auth.cumulative_cap_usd) > APPROVED_CUMULATIVE_CAP_USD:
        raise LiveGateRefused(f"the cumulative cap is above the approved ${APPROVED_CUMULATIVE_CAP_USD}")
    if spend_ledger.usd(auth.opening_balance_usd) < RECORDED_SPENDING_USD:
        raise LiveGateRefused(f"the opening balance is below the ${RECORDED_SPENDING_USD} this project has already recorded as spent")
    if is_study(auth):
        if auth.study != STUDY_NAME:
            raise LiveGateRefused(f"the authorization must name the study: {STUDY_NAME!r}")
        if (auth.max_episodes, auth.max_model_calls) != (STUDY_EPISODES, STUDY_MODEL_CALLS):
            raise LiveGateRefused(f"the study is exactly {STUDY_EPISODES} episodes and {STUDY_MODEL_CALLS} model calls")
    elif auth.max_episodes > APPROVED_MAX_EPISODES or auth.max_model_calls > APPROVED_MAX_MODEL_CALLS:
        raise LiveGateRefused(f"only the smoke test is approved: {APPROVED_MAX_EPISODES} episode and at most {APPROVED_MAX_MODEL_CALLS} model calls")
    approved, expires = _utc(auth.approved_utc, "approved_utc"), _utc(auth.expires_utc, "expires_utc")
    if approved > now:
        raise LiveGateRefused("the authorization is dated in the future")
    if now >= expires:
        raise LiveGateRefused("the authorization has expired")
    if expires - approved > timedelta(days=MAX_AUTHORIZATION_DAYS):
        raise LiveGateRefused(f"an authorization may last at most {MAX_AUTHORIZATION_DAYS} days")
    verified = _utc(auth.pricing_verified_utc, "pricing_verified_utc")
    if verified > now:
        raise LiveGateRefused("prices cannot have been checked in the future")
    if now - verified > timedelta(days=MAX_PRICE_CHECK_AGE_DAYS):
        raise LiveGateRefused(f"prices must have been checked within the last {MAX_PRICE_CHECK_AGE_DAYS} days")
    if state["dirty"] is not False or state["commit"] != auth.git_commit:
        raise LiveGateRefused("the checkout must be clean and at the exact authorized commit")


def _platform() -> str:
    return sys.platform


def _committed_project_file(commit: str) -> "str | None":
    """``PROJECT.md`` as committed, not as it lies in the folder, or None if it cannot be read."""
    return _committed_file(commit, "PROJECT.md")


def _committed_file(commit: str, name: str) -> "str | None":
    return _git_output("show", f"{commit}:{name}")


def _changed_files(old: str, new: str) -> "set[str] | None":
    listed = _git_output("diff", "--name-only", "--no-renames", "-z", old, new, "--")
    return None if listed is None else set(listed.split("\0")) - {""}


def _git_output(*args: str) -> "str | None":
    try:
        shown = subprocess.run([*_GIT, *args], cwd=REPOSITORY, capture_output=True, timeout=10)
        return shown.stdout.decode("utf-8") if shown.returncode == 0 else None
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None


def _mac_decided(text: "str | None", now: datetime) -> bool:
    return _decided(MAC_DECISION, text, now)


def _decided(decision: str, text: "str | None", now: datetime) -> bool:
    """Whether a whole paragraph of ``text`` is ``decision`` with a real date that is not in the future."""
    wanted = re.compile(re.escape(decision).replace(re.escape("YYYY-MM-DD"), r"([0-9]{4}-[0-9]{2}-[0-9]{2})"))
    lines = [re.sub(r"^ {0,3}> ?", "", line).strip() for line in (text or "").splitlines()]
    for paragraph in re.split(r"\n{2,}", "\n".join(lines)):
        found = wanted.fullmatch(" ".join(paragraph.split()))
        try:
            if found and datetime.strptime(found[1], "%Y-%m-%d").date() <= now.astimezone().date():
                return True
        except ValueError:      # not a real date
            continue
    return False


def _check_platform(auth: LiveAuthorization, *, now: datetime) -> None:
    system = _platform()
    if system == "win32":
        return
    if is_study(auth):      # the Mac decision is for the smoke test only
        raise LiveGateRefused(f"the study may run only on Windows, not on {system or 'an unknown system'} (protocol section 3, D6)")
    if system != "darwin" or not _mac_decided(_committed_project_file(auth.git_commit), now):
        raise LiveGateRefused(f"a live session may run only on Windows, not on {system or 'an unknown system'} (protocol section 3, D6). "
                              "Only the owner can allow the smoke test on a Mac, with the dated decision from "
                              "docs/LIVE_TRANSPORT_PREPARATION.md in PROJECT.md at the authorized commit")


def _check_study_decision(auth: StudyAuthorization, *, now: datetime) -> None:
    text = _committed_project_file(auth.git_commit)
    if not _decided(STUDY_DECISION, text, now):
        raise LiveGateRefused("the study needs the owner's dated decision from docs/LIVE_TRANSPORT_PREPARATION.md in PROJECT.md at the authorized commit")
    missing = [name for name, value in (("configuration", auth.config_sha256), ("smoke test's configuration", auth.smoke_config_sha256),
                                        ("smoke test's commit", auth.smoke_git_commit)) if value not in str(text)]
    if missing:
        raise LiveGateRefused(f"PROJECT.md at the authorized commit does not pre-register the {' or the '.join(missing)} (protocol section 14)")
    if not re.fullmatch(r"[0-9a-f]{40}", auth.preregistered_commit) or code_line(auth.preregistered_commit) not in str(text).splitlines():
        raise LiveGateRefused(f"PROJECT.md at the authorized commit does not have this line of the pre-registration: {code_line(auth.preregistered_commit)}")


def code_line(commit: str) -> str:
    """The line of the pre-registration record (protocol section 14) that names the study's code."""
    return f"| Code of the study (git commit) | `{commit}` |"


def _check_code(auth: StudyAuthorization) -> None:
    """What runs is what was pre-registered. Only ``PROJECT.md`` and the one flag line may have changed since."""
    changed = _changed_files(auth.preregistered_commit, auth.git_commit)
    if changed is None:
        raise LiveGateRefused("git cannot compare the authorized commit with the pre-registered one, so the code cannot be checked")
    other = sorted(changed - {"PROJECT.md", FLAG_FILE})
    if other:
        raise LiveGateRefused(f"the code is not the pre-registered one: {len(other)} other files changed since, first {other[:5]}. Only PROJECT.md and the "
                              "flag line may change")
    if not _only_the_flag(auth.preregistered_commit, auth.git_commit):
        raise LiveGateRefused(f"{FLAG_FILE} differs from the pre-registered one by something else than the flag line")


def _only_the_flag(old: str, new: str) -> bool:
    before, after = _committed_file(old, FLAG_FILE), _committed_file(new, FLAG_FILE)
    closed, opened = FLAG_LINE.format(False), FLAG_LINE.format(True)
    return before is not None and after is not None and before.count(closed) == 1 and before.replace(closed, opened) == after


def _main_commits(auth: StudyAuthorization) -> tuple[list[str], str]:
    """The commits of ``main`` after the pre-registered one, up to the parent of the authorized commit, oldest first; and the newest commit
    of ``main`` that this clone knows. Refuses unless git shows the whole history and the authorized commit only opens the flag on ``main``."""
    again = "Make a fresh, complete clone of the repository (git clone without --depth) and start again there"
    if (_git_output("rev-parse", "--is-shallow-repository") or "").strip() != "false":
        raise LiveGateRefused(f"this copy of the repository does not have its whole history. {again}")
    grafts = (_git_output("rev-parse", "--git-path", "info/grafts") or "").strip()
    if not grafts or os.path.lexists(REPOSITORY / grafts):
        raise LiveGateRefused(f"the history of this copy of the repository was altered (.git/info/grafts). {again}")
    main = (_git_output("rev-list", "--first-parent", "refs/remotes/origin/main") or "").split()
    if not main:
        raise LiveGateRefused("git does not know origin/main here, so it cannot be checked what main says. Run: git fetch origin main")
    parents = (_git_output("rev-list", "--parents", "-n", "1", auth.git_commit, "--") or "").split()[1:]
    if len(parents) != 1 or parents[0] not in main:
        raise LiveGateRefused("the authorized commit must have exactly one parent, and that must be a commit of main. Make the flag commit directly on "
                              "main's commit, on its own branch, and merge nothing into that branch")
    parent = parents[0]
    if _changed_files(parent, auth.git_commit) != {FLAG_FILE} or not _only_the_flag(parent, auth.git_commit):
        raise LiveGateRefused("the authorized commit changes something else than the flag line")
    since = main[main.index(parent):]
    if auth.preregistered_commit not in since:
        raise LiveGateRefused("the pre-registered commit is not a commit of main before the authorized one")
    return since[:since.index(auth.preregistered_commit)][::-1], main[0]


def _paragraphs(text: str) -> list[str]:
    lines = [re.sub(r"^ {0,3}> ?", "", line).strip() for line in text.splitlines()]
    return [" ".join(p.split()) for p in re.split(r"\n{2,}", "\n".join(lines)) if p.strip()]


def _check_record(auth: StudyAuthorization, *, now: datetime) -> None:
    """``PROJECT.md`` still says what it said in the commit of ``main`` that added the pre-registration record. Only the study decision may
    come later."""
    commits, newest = _main_commits(auth)
    old = _committed_project_file(auth.preregistered_commit)
    versions = ((c, _committed_project_file(c)) for c in commits)
    recorded = next(((c, text) for c, text in versions if code_line(auth.preregistered_commit) in (text or "").splitlines()), None)
    if old is None or recorded is None:
        raise LiveGateRefused("git does not show which commit of main added the pre-registration to PROJECT.md, so it cannot be checked")
    commit, text = recorded
    named = [line for line in text.splitlines() if line.lstrip("> ").startswith("| Code of the study") and line not in old.splitlines()]
    if named != [code_line(auth.preregistered_commit)]:
        raise LiveGateRefused(f"the commit that added the pre-registration, {commit}, names the study's code {len(named)} times")
    before, *after = ([p for p in _paragraphs(t or "") if not _decided(STUDY_DECISION, p, now)]
                      for t in (text, _committed_project_file(auth.git_commit), _committed_project_file(newest)))
    if any(later != before for later in after):
        raise LiveGateRefused(f"PROJECT.md was changed after the commit that added the pre-registration, {commit}. Only the dated study decision may be added "
                              "later. Write every other decision before the record or together with it, or pre-register again")


def read_smoke_session(folder: Path) -> dict[str, Any]:
    """What a finished session's own records say about its configuration. Raises ``LiveGateRefused`` if they are incomplete or altered."""
    try:
        host = json.loads((Path(folder) / "host_session.json").read_text(encoding="utf-8"))
        referee = json.loads((Path(folder) / "referee" / "session.json").read_text(encoding="utf-8"))
        with open(Path(folder) / "gateway_transcript.jsonl", encoding="utf-8") as f:
            transcript = [json.loads(line) for line in f]
        gateway, git = host["gateway_session"], referee["software"]["git"]
        chain = model_gateway.verify_transcript(transcript)
        calls = [r for r in transcript if r["event"] == "model_call"]
        found = {"session": gateway["session_id"], "commit": git["commit"], "dirty": git["dirty"], "config": gateway["config"],
                 "config_sha256": gateway["config_sha256"], "tools_sha256": gateway["contract"]["tools_sha256"],
                 "system": sorted({r["system"] for r in calls}), "tool_calls_executed": gateway["counts"]["tool_calls_executed"],
                 "real": gateway["is_model"] is True and gateway["transport_reaches_provider"] is True and gateway["ledger_mode"] == spend_ledger.MODE_LIVE,
                 "intact": chain["valid"] and chain["records"] == gateway["transcript_records"] and chain["tip_sha256"] == gateway["transcript_tip_sha256"]
                 and hashlib.sha256(json.dumps(gateway["config"], sort_keys=True).encode()).hexdigest() == gateway["config_sha256"]
                 and {r["tools_sha256"] for r in calls} <= {gateway["contract"]["tools_sha256"]}}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
        raise LiveGateRefused(f"the smoke test's records cannot be read ({type(exc).__name__}: {str(exc)[:200]})") from None
    if not found["intact"]:
        raise LiveGateRefused("the smoke test's records do not agree with themselves")
    return found


def _check_same_as_smoke(auth: StudyAuthorization, config: model_gateway.GatewayConfig, folder: "Path | None") -> None:
    """Protocol section 8, field by field. Only the settings in ``STUDY_MAY_DIFFER`` may differ."""
    if folder is None:
        raise LiveGateRefused("the study needs --smoke-session, the folder with the smoke test's records")
    smoke = read_smoke_session(folder)
    if not smoke["real"]:
        raise LiveGateRefused("these are not the records of a real smoke test")
    if (smoke["session"], smoke["commit"], smoke["config_sha256"]) != (auth.smoke_session, auth.smoke_git_commit, auth.smoke_config_sha256) \
            or smoke["dirty"] is not False:
        raise LiveGateRefused("the smoke test's records differ from the session, commit or configuration that the authorization names")
    if smoke["config"].get("max_episodes") != APPROVED_MAX_EPISODES:
        raise LiveGateRefused("these are not the records of a smoke test")
    if not smoke["tool_calls_executed"]:
        raise LiveGateRefused("in this smoke test no valid tool call moved the game, so it did not pass (protocol section 8)")
    mine = config.canonical()
    differs = sorted(k for k in {*mine, *smoke["config"]} - STUDY_MAY_DIFFER if k not in mine or k not in smoke["config"] or mine[k] != smoke["config"][k])
    tools = hashlib.sha256(json.dumps([dict(t) for t in contract.version_for(config.keyset).tools], sort_keys=True).encode()).hexdigest()
    differs += ["tools_sha256"] if smoke["tools_sha256"] != tools else []
    differs += ["system text"] if smoke["system"] != [contract.OBJECTIVE] else []
    if differs:
        raise LiveGateRefused(f"the study must equal the smoke test, but these differ: {differs} (protocol section 8)")


def check_study_ledger(auth: LiveAuthorization, ledger: spend_ledger.SpendLedger) -> None:
    """Nothing starts once the study is used, not even a smoke test. The study itself starts after the smoke test of this ledger, with
    exactly what is left."""
    state = ledger.state()
    if state.study_session is not None:
        raise _study_used(state.study_session)
    _check_study_marker(state)
    if not is_study(auth):
        return
    if auth.smoke_session not in {r["session"] for r in state.approvals_used if not r.get("study")}:
        raise LiveGateRefused(f"this ledger has no smoke test called {auth.smoke_session!r}")
    if state.open_reservations:
        raise LiveGateRefused("the ledger has charges whose real cost is unknown; settle them with the reconcile command first (protocol section 6)")
    left = spend_ledger.usd(auth.cumulative_cap_usd) - state.committed
    if spend_ledger.usd(auth.session_cap_usd) != left:
        raise LiveGateRefused(f"the study's session cap must be exactly what is left, {max(left, Decimal(0)):f}, not {auth.session_cap_usd} (D10). "
                              "The pre-registration and the authorization need the right one")


def _refuse_ambient_credentials(environ: Mapping[str, str]) -> None:
    found = [name for name in _AMBIENT_CREDENTIALS if name in environ]
    if found:
        raise LiveGateRefused(f"remove {found} from the environment first: the key belongs only in its file, and these "
                              "variables would also switch Claude Code away from the subscription")


# FAIL-CLOSED ALLOWLIST (Mission 018, owner amendment replacing the earlier deny-list). A credential file is private only
# if every allow-type ACE of its DACL names one of these trustees, and its owner is one of them as well:
#   * the SID of the user running this process (read from the process token, never from a display name);
#   * OWNER RIGHTS (OW, S-1-3-4): means "the file's owner", who must already be on this list (Python and pytest create private
#     files with exactly this ACE), so it adds no principal;
#   * SYSTEM (SY, S-1-5-18) and built-in Administrators (BA, S-1-5-32-544): both can read any file or take ownership of it
#     anyway, and the owner's setup instructions already tolerate them. No other principal is allowed, so every other user
#     SID, group, alias, AppContainer or capability SID, unknown token, Everyone, Users and Authenticated Users is refused.
# CREATOR OWNER (CO) is deliberately not allowed: it is not needed on a plain file.
_PRIVILEGED_TRUSTEES = frozenset({"SY", "S-1-5-18", "BA", "S-1-5-32-544", "OW", "S-1-3-4"})
_DACL_HEADER = re.compile(r"D:(NO_ACCESS_CONTROL|[PAIR]{0,6})(?=\(|S:|\s|$)")
_OWNER = re.compile(r"(?mi)^O:(S-1-[0-9-]+|[A-Za-z]{2})(?=G:|D:|S:|\s|$)")
_SACL_START = re.compile(r"(?:(?<=\))|^)S:")
_DACL_BODY = re.compile(r'(?:\([^()"]*\))*')


def _sddl_is_private(sddl: str, current_sid: "str | None" = None) -> bool:
    """True only when the owner and every allow ACE are in the allowlist above (current user SID, SY, BA). Anything else
    is refused: a NULL, missing or unparseable DACL, an unknown or conditional ACE, an unknown ACE type, a missing owner,
    or no current-user SID. Deny ACEs grant nothing. The last ``D:`` header wins, since a file name printed before the
    SDDL may contain one."""
    if current_sid is None:
        current_sid = _current_user_sid()
    if not current_sid or not re.fullmatch(r"S-1-[0-9-]+", current_sid.strip(), re.IGNORECASE):
        return False
    allowed = _PRIVILEGED_TRUSTEES | {current_sid.strip().upper()}
    # SDDL prints the machine's built-in Administrator (RID 500) and Guest (RID 501) accounts as the aliases LA and LG instead of
    # SIDs. An alias is the current user only when the current SID is that very account, never otherwise: GitHub's Windows runner
    # runs as the built-in Administrator, and its own files were refused until this was added.
    own = re.fullmatch(r"S-1-5-21(?:-\d+){3}-(500|501)", current_sid.strip(), re.IGNORECASE)
    if own:
        allowed = allowed | {"LA" if own.group(1) == "500" else "LG"}
    owners = list(_OWNER.finditer(sddl))
    if not owners or owners[-1].group(1).upper() not in allowed:
        return False
    headers = list(_DACL_HEADER.finditer(sddl))
    if not headers or headers[-1].group(1) == "NO_ACCESS_CONTROL":
        return False
    rest = sddl[headers[-1].end():].rstrip()
    sacl = _SACL_START.search(rest)
    body = rest[:sacl.start()] if sacl else rest
    if not _DACL_BODY.fullmatch(body):
        return False
    for ace in re.findall(r"\(([^()]*)\)", body):
        fields = ace.split(";")
        kind = fields[0].strip().upper()
        if kind in ("D", "OD"):
            continue
        if kind not in ("A", "OA") or len(fields) != 6 or fields[5].strip().upper() not in allowed:
            return False
    return True


def _current_user_sid() -> "str | None":
    """SID string of the process token's user (locale independent), or None if it cannot be determined."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes
        advapi, kernel = ctypes.WinDLL("advapi32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        advapi.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
        advapi.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                               ctypes.POINTER(wintypes.DWORD)]
        advapi.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        kernel.LocalFree.argtypes = [ctypes.c_void_p]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        token = wintypes.HANDLE()
        if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 0x8, ctypes.byref(token)):   # TOKEN_QUERY
            return None
        try:
            size = wintypes.DWORD(0)
            advapi.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))   # TokenUser
            buf = ctypes.create_string_buffer(size.value)
            if not size.value or not advapi.GetTokenInformation(token, 1, buf, size, ctypes.byref(size)):
                return None
            sid_ptr = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
            text = ctypes.c_void_p()
            if not sid_ptr or not advapi.ConvertSidToStringSidW(sid_ptr, ctypes.byref(text)):
                return None
            try:
                return ctypes.wstring_at(text.value)
            finally:
                kernel.LocalFree(text)
        finally:
            kernel.CloseHandle(token)
    except Exception:   # noqa: BLE001 - any failure means "unknown": the caller refuses
        return None


def _file_owner_and_dacl_sddl(path: Path) -> "str | None":
    """``O:...D:...`` SDDL of the file's owner and DACL from the Win32 API, or None on any failure. A NULL DACL yields
    text without ``D:``."""
    try:
        import ctypes
        from ctypes import wintypes
        advapi, kernel = ctypes.WinDLL("advapi32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
        advapi.GetNamedSecurityInfoW.argtypes = [wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD, ctypes.c_void_p,
                                                 ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        advapi.GetNamedSecurityInfoW.restype = wintypes.DWORD
        advapi.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [
            ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
        kernel.LocalFree.argtypes = [ctypes.c_void_p]
        descriptor = ctypes.c_void_p()
        # SE_FILE_OBJECT, OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION
        if advapi.GetNamedSecurityInfoW(str(path), 1, 0x1 | 0x4, None, None, None, None, ctypes.byref(descriptor)) != 0:
            return None
        try:
            text = ctypes.c_void_p()
            if not advapi.ConvertSecurityDescriptorToStringSecurityDescriptorW(descriptor, 1, 0x1 | 0x4, ctypes.byref(text), None):
                return None
            try:
                return ctypes.wstring_at(text.value)
            finally:
                kernel.LocalFree(text)
        finally:
            kernel.LocalFree(descriptor)
    except Exception:   # noqa: BLE001
        return None


def _windows_acl_is_private(path: Path) -> bool:
    """True only when the owner and every allow ACE of the file are the current user, SYSTEM or Administrators. The
    descriptor is read as SDDL, which names trustees by SID or alias, so the result does not depend on the display language.
    Any failure to read the ACL or the current SID refuses."""
    sid = _current_user_sid()
    sddl = _file_owner_and_dacl_sddl(path) if sid else None
    return bool(sddl) and _sddl_is_private(sddl, sid)


def _identity(info: os.stat_result) -> tuple:
    """Device, file index (st_ino is the NTFS file index on Windows), size and mtime."""
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _check_private(resolved: Path, info: os.stat_result) -> None:
    if sys.platform == "win32":
        if not _windows_acl_is_private(resolved):
            raise LiveGateRefused("the credential file is readable by other accounts; see the icacls step in the instructions")
    elif info.st_mode & 0o077:
        raise LiveGateRefused("the credential file must be private to your user (chmod 600)")


def read_credential(path: Path) -> "_Secret":
    candidate = Path(path)
    try:
        info = candidate.lstat()
    except OSError as exc:
        raise LiveGateRefused(f"cannot read the credential file: {type(exc).__name__}") from None
    if not stat.S_ISREG(info.st_mode):
        raise LiveGateRefused("the credential must be a regular file, not a link")
    resolved = candidate.resolve()
    if resolved.is_relative_to(REPOSITORY):
        raise LiveGateRefused("the credential file must be outside the repository")
    if info.st_size > 1024:
        raise LiveGateRefused("the credential file is too large to be a key")
    _check_private(resolved, info)
    try:
        text = _read_text(resolved).strip()
        after = candidate.lstat()
    except (OSError, UnicodeError) as exc:
        raise LiveGateRefused(f"cannot read the credential file: {type(exc).__name__}") from None
    # TOCTOU: the file must be the very one that was checked, and still private after the read.
    if not stat.S_ISREG(after.st_mode) or _identity(after) != _identity(info):
        raise LiveGateRefused("the credential file changed while it was being read")
    _check_private(resolved, after)
    if not _KEY_FORMAT.fullmatch(text):
        raise LiveGateRefused("the credential file does not hold a key in the documented sk-ant- format")
    return _Secret(text)


class _Secret:
    """Holds the key. Printing, logging or formatting it shows nothing."""
    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value

    def header(self) -> str:
        return f"Bearer {self._value}"

    def __repr__(self) -> str:
        return "<credential hidden>"

    __str__ = __repr__

    def __reduce__(self):
        raise TypeError("a credential cannot be pickled")


def trusts_any_certificate() -> bool:
    """Whether this Python can recognise the provider at all. Python from python.org on a Mac cannot until its certificate
    installer was run once; every call would then fail, and count at its worst case."""
    if ssl.create_default_context().cert_store_stats()["x509_ca"]:
        return True
    folder = ssl.get_default_verify_paths().capath   # read only when connecting, so not in the count
    return bool(folder) and os.path.isdir(folder) and bool(os.listdir(folder))


def _https_connection(timeout: float) -> http.client.HTTPConnection:
    return http.client.HTTPSConnection(ANTHROPIC_HOST, timeout=timeout, context=ssl.create_default_context())


def _too_deep(value: Any) -> bool:
    layer = [value]
    for _ in range(MAX_JSON_DEPTH):
        layer = [child for v in layer if isinstance(v, (dict, list)) for child in (v.values() if isinstance(v, dict) else v)]
        if not layer:
            return False
    return True


class AnthropicLiveTransport:
    """POST /v1/messages, one attempt per call. Construct only through ``open_gate``."""
    is_offline = False
    reserves_upper_bound = True     # the gateway must reserve more than the bill can be, not the protocol's estimate

    def __init__(self, authorization: LiveAuthorization, secret: _Secret,
                 connection_factory: Callable[[float], http.client.HTTPConnection]) -> None:
        self.authorization = authorization
        self.authorized_config_sha256 = authorization.config_sha256
        self._secret = secret
        self._connect = connection_factory
        # recorded with every session: a rehearsal against a test server must never pass for a real model's session
        self.reaches_provider = connection_factory is _https_connection
        self.requests_sent = 0
        self.key_checked = False

    def __repr__(self) -> str:
        return f"<AnthropicLiveTransport model={self.authorization.model_id} requests_sent={self.requests_sent}>"

    def send(self, wire_request: dict[str, Any], timeout: float) -> providers.TransportResponse:
        if model_gateway.LIVE_CALLS_PERMITTED is not True:
            raise model_gateway.LiveCallsDisabled(DISABLED_MESSAGE)
        extra = set(wire_request) - _ALLOWED_WIRE_FIELDS
        if extra:
            raise model_gateway.LiveCallsDisabled(f"refusing to send unexpected request fields: {sorted(extra)}")
        if not wire_request.get("model") == self.authorization.model_id == APPROVED_MODEL_ID:
            raise model_gateway.LiveCallsDisabled("refusing to send a request for a model that was not authorized")
        most = STUDY_MODEL_CALLS if is_study(self.authorization) else APPROVED_MAX_MODEL_CALLS
        if self.requests_sent >= min(self.authorization.max_model_calls, most):
            raise model_gateway.LiveCallsDisabled("the authorized number of model calls has been used")
        self.requests_sent += 1
        return self._post(MESSAGES_PATH, wire_request, timeout)

    def check_key(self, timeout: float = KEY_CHECK_SECONDS) -> providers.TransportResponse:
        """One free request that generates nothing, to learn whether the key and the model work. Allowed once."""
        if model_gateway.LIVE_CALLS_PERMITTED is not True:
            raise model_gateway.LiveCallsDisabled(DISABLED_MESSAGE)
        if self.key_checked:
            raise model_gateway.LiveCallsDisabled("the key has already been checked")
        if self.authorization.model_id != APPROVED_MODEL_ID:
            raise model_gateway.LiveCallsDisabled("refusing to check the key for a model that is not approved")
        self.key_checked = True
        question = {"model": APPROVED_MODEL_ID, "messages": [{"role": "user", "content": "Key check."}]}
        return model_gateway.with_deadline(lambda: self._post(COUNT_TOKENS_PATH, question, timeout, KEY_CHECK_MAX_BYTES), timeout)

    def _post(self, path: str, wire_request: dict[str, Any], timeout: float, most: int | None = None) -> providers.TransportResponse:
        """``timeout`` is for each read. The caller sets the deadline for the whole request."""
        most = MAX_RESPONSE_BYTES if most is None else most
        body = json.dumps(wire_request).encode("utf-8")
        headers = {"Authorization": self._secret.header(), "anthropic-version": ANTHROPIC_VERSION, "content-type": "application/json"}
        connection = self._connect(timeout)
        try:
            connection.request("POST", path, body=body, headers=headers)
            response = connection.getresponse()
            raw = response.read(most + 1)
            received = {k.lower(): v for k, v in response.getheaders()}
            status = response.status
        except (socket.timeout, TimeoutError):
            raise providers.TransportTimeout("provider did not answer in time") from None
        finally:
            connection.close()
        if len(raw) > most:
            return providers.TransportResponse(status, None, received)
        try:
            parsed: Any = json.loads(raw)
            if _too_deep(parsed):
                raise ValueError("nested too deeply")
        except (ValueError, RecursionError):
            parsed = raw[:2000].decode("utf-8", errors="replace")
        return providers.TransportResponse(status, parsed, received)


@dataclass(frozen=True)
class LiveSession:
    """Everything needed to run one authorized session."""
    authorization: LiveAuthorization
    config: model_gateway.GatewayConfig
    adapter: providers.AnthropicMessagesAdapter
    transport: AnthropicLiveTransport
    ledger: spend_ledger.SpendLedger
    credential_age: timedelta = timedelta(0)
    held: list[Any] = field(default_factory=list)       # the lock of a running study


_KEY_PROBLEMS = {
    401: "Anthropic does not accept this key: it was deleted, has expired or was not copied completely. Create a new key and store it again",
    402: "Anthropic reports a billing problem. Check the credit in the Console",
    403: "this key may not be used for this. Check in the Console that it belongs to the right workspace",
    404: "the model is not available to this key. Check the workspace in the Console",
}


def check_key(session: LiveSession) -> None:
    """Refuse a key that does not work before it uses up the approval. Free, logged, one attempt, only after the confirmation."""
    unused = "Nothing was spent, no model was called, and this approval can still be used"
    session.ledger.record_key_check("sending")
    try:
        response = session.transport.check_key()
    except (OSError, http.client.HTTPException) as exc:
        session.ledger.record_key_check(f"no answer: {type(exc).__name__}")
        raise LiveGateRefused(f"the key could not be checked ({type(exc).__name__}). {unused}. Check the internet connection and start again") from None
    counted = response.body.get("input_tokens") if isinstance(response.body, dict) else None
    accepted = response.status == 200 and type(counted) is int
    session.ledger.record_key_check(f"accepted ({response.status})" if accepted else f"not accepted ({response.status})")
    if accepted:
        return
    if 400 <= response.status < 500 and response.status not in (408, 409, 429):
        why = _KEY_PROBLEMS.get(response.status, "Anthropic refused the free test request. Check the key, the credit and the spend limits in the Console")
        raise LiveGateRefused(f"{why} (status {response.status}). {unused}")
    raise LiveGateRefused(f"the key could not be checked: Anthropic answered with status {response.status}. {unused}. Start again later")


def _open_ledger(path: Path, opening: Decimal) -> spend_ledger.SpendLedger:
    """Cumulative caps include what was spent before this ledger existed, so a new ledger starts with that balance."""
    new = not Path(path).exists()
    ledger = spend_ledger.SpendLedger(path, mode=spend_ledger.MODE_LIVE)
    if new:
        try:
            ledger.record_opening_balance(opening, "spending recorded in earlier missions, from the owner's authorization")
        except ValueError:
            raise LiveGateRefused("another start is creating this ledger at the same moment; start again") from None
    state = ledger.state()
    if state.opening < opening:   # the recorded balance itself, not later charges that merely add up to as much
        raise LiveGateRefused("this ledger does not include the authorized opening balance")
    return ledger


def _home_note() -> Path:
    return Path.home() / f".{LEDGER_NOTE}"


def _ledger_notes(credential_path: Path) -> tuple[Path, ...]:
    """Two places, so that neither a new key folder nor a deleted one makes earlier spending look like none."""
    try:
        return Path(credential_path).resolve().parent / LEDGER_NOTE, _home_note()
    except RuntimeError:
        raise LiveGateRefused("cannot find your home folder, where the live ledger is remembered") from None


def _check_ledger_note(note: Path, ledger_path: Path) -> str | None:
    """The last ledger entry this note saw, or None without a note. One live ledger for every attempt: a fresh one would
    start again at the opening balance and forget what earlier attempts spent, so the caps would not be cumulative."""
    try:
        raw = note.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError) as exc:
        raise LiveGateRefused(f"cannot read {note}: {type(exc).__name__}") from None
    try:
        data = json.loads(raw)
        known, tip, committed = Path(data["ledger"]), data["tip_sha256"], spend_ledger.usd(data["committed_usd"])
        if not isinstance(tip, str):
            raise TypeError
    except (ValueError, KeyError, TypeError, ArithmeticError):
        raise LiveGateRefused(f"{note} does not name the live ledger; find the ledger of the earlier session before spending") from None
    if known != Path(ledger_path).resolve():
        raise LiveGateRefused(f"earlier live spending ({spend_ledger.money(committed)} in total) is recorded in {known}; use that ledger, not another one")
    if not known.is_file() or known.stat().st_size == 0:
        raise LiveGateRefused(f"the live ledger {known} is missing; restore it, because its {spend_ledger.money(committed)} must keep counting")
    return tip


def _write_ledger_note(note: Path, ledger_path: Path, tip: str, committed: Decimal) -> None:
    _check_ledger_note(note, ledger_path)   # another start may have chosen another ledger meanwhile
    _write_durably(note, {"ledger": str(Path(ledger_path).resolve()), "tip_sha256": tip, "committed_usd": str(committed)})


def _write_durably(note: Path, content: dict[str, Any]) -> None:
    """Replace the whole file at once, so that a crash leaves either the old or the new one."""
    fresh = note.with_name(f"{note.name}.{os.getpid()}.tmp")
    try:
        with open(fresh, "w", encoding="utf-8") as f:
            f.write(json.dumps(content) + "\n")
            f.flush()
            os.fsync(f.fileno())
        for attempt in range(5):
            try:
                os.replace(fresh, note)
                return
            except PermissionError:   # Windows: a virus scanner or indexer may hold the file for a moment
                if attempt == 4:
                    raise
                time.sleep(0.05)
    except OSError as exc:
        fresh.unlink(missing_ok=True)
        raise LiveGateRefused(f"cannot write {note}: {type(exc).__name__}") from None


def _remember_ledger(ledger: spend_ledger.SpendLedger, notes: tuple[Path, ...], seen: list[str]) -> None:
    """Refuse an older copy, then keep every note at the ledger's newest entry for as long as this session runs."""
    if not seen and (ledger.state().session_total or ledger.state().approvals_used):
        raise LiveGateRefused(f"{ledger.path} holds earlier spending but its note is missing ({' and '.join(map(str, notes))}), "
                              "so an older copy could not be recognised; restore the note")

    def witness(tip: str, committed: Decimal) -> None:
        try:
            for note in notes:
                _write_ledger_note(note, ledger.path, tip, committed)
        except LiveGateRefused as exc:
            raise spend_ledger.LedgerCorrupt(str(exc)) from None

    try:
        ledger.follow(witness, seen=seen)
    except spend_ledger.LedgerCorrupt as exc:
        raise LiveGateRefused(str(exc)) from None


def _approval_marker(approved: datetime) -> Path:
    return _home_note().with_name(f".react-live-approval-{approved.astimezone(timezone.utc):%Y%m%dT%H%M%S.%f}Z.used")


def _used(session: str) -> LiveGateRefused:
    return LiveGateRefused(f"this authorization has already been used, for session {session}. Every attempt needs its own approval: "
                           "decide again, then write a new authorization file. Keep using the same ledger")


def _study_marker() -> Path:
    return _home_note().with_name(".react-live-study.used")


def _study_used(session: str) -> LiveGateRefused:
    return LiveGateRefused(f"the one study session has already been started, as {session}, and a model call was reserved for it. It is reported as it is. "
                           "There is no second one, whatever happened to it and whatever a new approval says (protocol section 8), and no further smoke test")


def _check_study_marker(state: spend_ledger.LedgerState) -> None:
    """The file in the home folder repeats what the ledger says about the study, so that an older ledger cannot forget it. A ledger that knows
    the marked start and holds no reservation for it proves that no call was made."""
    marker = _study_marker()
    if not os.path.lexists(marker):
        return
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
        used, start, session = data["used"], data["study_start"], str(data["session"])
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        raise LiveGateRefused(f"{marker} cannot be read, so it is not known whether the study was already used") from None
    if used is not False:
        raise _study_used(session)
    if start not in state.study_starts:
        raise LiveGateRefused(f"{marker} names a start of the study, {session}, that this ledger does not hold. Use the ledger of that start")


def _claim_study(session: LiveSession, session_id: str) -> None:
    """After the ledger recorded this start: the marker for it, and for its first reservation."""
    said = {"session": session_id, "ledger": str(session.ledger.path), "study_start": session.ledger.study_start}

    def used() -> None:
        try:
            _write_durably(_study_marker(), {**said, "used": True})
        except LiveGateRefused as exc:      # the ledger holds the reservation, so the study is used. The call is not made
            raise spend_ledger.LedgerCorrupt(str(exc)) from None

    session.ledger.on_study_used = used
    _write_durably(_study_marker(), {**said, "used": False})


def _hold_study(session: LiveSession) -> None:
    """Only one start of the study at a time. The operating system frees the lock when the process ends, however it ends."""
    lock = spend_ledger._locked(_study_marker(), timeout=0)
    try:
        lock.__enter__()
    except spend_ledger.LedgerCorrupt:
        raise LiveGateRefused("another start of the study is running right now, so this one was refused. Nothing was used up by it") from None
    session.held.append(lock)


def release_study(session: LiveSession) -> None:
    while session.held:
        session.held.pop().__exit__(None, None, None)


def refuse_used_approval(session: LiveSession) -> None:
    """An early answer, before a person is asked anything. ``claim_approval`` is what decides."""
    check_study_ledger(session.authorization, session.ledger)
    approved = _utc(session.authorization.approved_utc, "approved_utc")
    used_by = session.ledger.state().used_by(approved)
    if used_by is not None:
        raise _used(used_by)
    if os.path.lexists(_approval_marker(approved)):
        raise _used("(see the ledger)")


def claim_approval(session: LiveSession, session_id: str) -> None:
    """Use up this approval, whatever happens next. For the study this records a start; the study itself is used only when its first model
    call is reserved. Refuses unless this start is the only one that ever got it, on record.

    The ledger entry is written under the ledger's lock. The marker in the home folder is created exclusively by the operating
    system, so a second copy of the ledger cannot renew an approval either."""
    approved = _utc(session.authorization.approved_utc, "approved_utc")
    study = is_study(session.authorization)
    marker = _approval_marker(approved)
    try:
        if study:
            _hold_study(session)
            check_study_ledger(session.authorization, session.ledger)       # again, now that no other start can come between
        session.ledger.claim(approved, session=session_id, study=study)
        with open(marker, "x", encoding="utf-8") as f:
            f.write(json.dumps({"session": session_id, "ledger": str(session.ledger.path)}) + "\n")
            f.flush()
            os.fsync(f.fileno())
        if study:
            _claim_study(session, session_id)
    except LiveGateRefused as exc:
        if session.ledger.study_start is None:
            raise
        raise _not_started(session, exc) from None
    except ValueError as exc:
        raise LiveGateRefused(f"{exc}; give --out a new name. Nothing was started or used up") from None
    except spend_ledger.StudyStarted as exc:
        raise _study_used(str(exc)) from None
    except spend_ledger.ApprovalUsed as exc:
        raise _used(str(exc)) from None
    except FileExistsError:
        if study:
            raise _not_started(session, _used("(see the ledger)")) from None
        raise _used("(see the ledger)") from None
    except (OSError, spend_ledger.LedgerCorrupt) as exc:
        if study:
            raise _not_started(session, exc) from None
        raise LiveGateRefused(f"cannot record that this approval is used, so nothing was started or spent ({type(exc).__name__}: {exc}). "
                              "If the next start says it was already used, it needs a new approval") from None


def _not_started(session: LiveSession, why: Exception) -> LiveGateRefused:
    """The start could not be recorded completely. No call was reserved, so the study is still unused."""
    spent = "This approval file is spent: write a new one for the next start."
    if session.ledger.study_start is None:      # the ledger itself failed, perhaps after its entry was written
        spent = "If the next start says that this approval was already used, write a new approval file."
    else:
        note_study_abort(session, f"the start could not be recorded: {type(why).__name__}")
    return LiveGateRefused(f"the study was not started ({type(why).__name__}: {why}). No model was called and nothing was spent. The study is not used up. {spent}")


def note_study_abort(session: LiveSession, reason: str) -> bool:
    """Record a start of the study that ended before its first reserved call. False if a call was reserved, or if nobody can tell."""
    try:
        return session.ledger.record_study_abort(reason)
    except (spend_ledger.LedgerCorrupt, OSError):
        try:
            return session.ledger.state().study_used is None
        except (spend_ledger.LedgerCorrupt, OSError):
            return False


def open_known_ledger(ledger_path: Path) -> spend_ledger.SpendLedger:
    """The existing live ledger, for correcting it: checked and remembered through the home note, without a key."""
    note = _home_note()
    tip = _check_ledger_note(note, ledger_path)
    ledger = spend_ledger.SpendLedger(ledger_path, mode=spend_ledger.MODE_LIVE)
    _remember_ledger(ledger, (note,), [] if tip is None else [tip])
    return ledger


def open_gate(*, authorization_path: Path, credential_path: Path, ledger_path: Path, smoke_session: "Path | None" = None,
              connection_factory: Callable[[float], http.client.HTTPConnection] = _https_connection,
              state: Callable[[], Mapping[str, Any]] = git_state, now: Callable[[], datetime] | None = None) -> LiveSession:
    if model_gateway.LIVE_CALLS_PERMITTED is not True:
        raise model_gateway.LiveCallsDisabled(DISABLED_MESSAGE)
    _refuse_ambient_credentials(os.environ)
    auth = load_authorization(authorization_path)
    try:
        config = build_config({f.name: getattr(auth, f.name) for f in fields(auth)})
        adapter = providers.AnthropicMessagesAdapter(effort=auth.effort, thinking=auth.thinking)
        opening = spend_ledger.usd(auth.opening_balance_usd)
    except (ValueError, ArithmeticError) as exc:
        raise LiveGateRefused(f"the authorization's settings are not valid: {exc}") from None
    moment = (now or (lambda: datetime.now(timezone.utc)))()
    _check_authorization(auth, config, now=moment, state=state())
    _check_platform(auth, now=moment)
    if is_study(auth):
        _check_study_decision(auth, now=moment)
        _check_code(auth)
        _check_record(auth, now=moment)
        _check_same_as_smoke(auth, config, smoke_session)
    elif smoke_session is not None:
        raise LiveGateRefused("--smoke-session belongs to the study; this authorization is for a smoke test")
    secret = read_credential(credential_path)
    age = timedelta(seconds=moment.timestamp() - Path(credential_path).stat().st_mtime)
    notes = _ledger_notes(credential_path)
    seen = [tip for tip in (_check_ledger_note(note, ledger_path) for note in notes) if tip is not None]
    ledger = _open_ledger(ledger_path, opening)
    _remember_ledger(ledger, notes, seen)
    check_study_ledger(auth, ledger)
    return LiveSession(auth, config, adapter, AnthropicLiveTransport(auth, secret, connection_factory), ledger, age)
