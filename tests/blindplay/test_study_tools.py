"""The study's report and pre-registration tools, on hand-built and mock sessions. **No model, no network, no money.**

``_study`` and ``_smoke`` label a hand-built mock record as an AI session, only inside a test and only in tmp_path, because the tools
rightly treat a mock differently. None of these numbers is a result.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from rewardbench.blindplay import contract, footage, model_gateway as mg, preregistration as pre, results, spend_ledger as sl, study_report as sr


def _load(name, path):
    spec = importlib.util.spec_from_file_location(f"_study_tools_{name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


R = _load("rehearsal", Path(__file__).with_name("test_mock_study_rehearsal.py"))


def _config(episodes, calls, cap):
    pricing = mg.ModelPricing("0.10", "0.50", source="pytest", threshold_input_tokens=100000, over_threshold_input_per_mtok="0.50",
                              over_threshold_output_per_mtok="2.50")
    return mg.GatewayConfig(provider_id="anthropic", model_id="claude-haiku-5-5", pricing=pricing, session_cap_usd=cap, cumulative_cap_usd="1.00",
                            max_episodes=episodes, max_model_calls=calls, adapter_settings=(("effort", "low"), ("thinking", "disabled")))


def _as_ai(root, *, episodes, planned, calls, cap, **more):
    config = _config(planned, calls, cap)
    return R._hand_built(root, episodes=episodes, planned=planned, is_ai=True, transport_offline=False, ledger_mode="live", transport_reaches_provider=True,
                         config=config.canonical(), config_sha256=config.sha256(), **more)


def _study(root, episodes=tuple(range(1, 11)), **more):
    return _as_ai(root, episodes=episodes, planned=10, calls=150, cap="0.86", **more)


def _outcomes(root, by_episode):
    """Give flights other outcomes, in the receipt and in the referee's own log."""
    path = root / "referee" / "episodes.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    for r in rows:
        r["outcome"] = by_episode.get(r["episode"], r["outcome"])
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    log = root / "referee" / "referee.jsonl"
    entries = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    for e in entries:
        if "terminal" in e:
            e["terminal"]["outcome"] = by_episode.get(e["episode"], e["terminal"]["outcome"])
    log.write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")


@pytest.fixture
def replayed(monkeypatch):
    """The replay itself is tested with a real browser elsewhere; here it says yes."""
    monkeypatch.setattr(results, "_replay_copy", lambda ref: {"reproduced": True, "screenshots_compared": 28, "screenshots_identical": 28})


# ---------------------------------------------------------------- the report
def test_a_study_is_reported_flight_by_flight_beside_each_baseline(tmp_path, replayed):
    root = _study(tmp_path / "s")
    _outcomes(root, {3: "landed_hard", 7: "landed_perfect", 8: "crashed_out_of_fuel_game_over", 9: "frame_budget_exhausted"})
    made = sr.build(root)
    text = made["text"]
    assert made["kind"] == "study" and made["verified"] and made["complete"], made["summary"]["completeness"]["reasons"]
    assert [f["result"] for f in made["flights"]] == ["crashed", "crashed", "landed (hard)", "crashed", "crashed", "crashed", "landed (perfect)",
                                                     "out of fuel", "timeout", "crashed"]
    assert "**2 / 10**, of 10 planned" in text and "First landing: episode 3." in text and sr.DESIGN in text and sr.THINKING in text
    assert "| **the AI session** | 2 / 10 | 10 | none | 30 |" in text
    assert "| matched-1000_02_key-sweep | 0 / 10 | 10 | none | 859 | not_censored |" in text
    assert len(re.findall(r"^\| matched-1000_", text, re.M)) == len(re.findall(r"^\| diagnostic-20000_", text, re.M)) == 7
    assert "not a fair comparison" in text and "/ 70" not in text and "/ 140" not in text, "nothing is pooled"
    assert "An estimate until it is reconciled" in text and "Different browser" in text


def test_missing_flights_stay_missing(tmp_path, replayed):
    root = _study(tmp_path / "s", episodes=(1, 2, 3), stop="model_call_limit")
    R._log(root, [r for n in (1, 2, 3) for r in R._played(n, 900, "crashed")] + R._played(4, 412))
    made = sr.build(root)
    assert not made["complete"] and made["metric"] == {"landings": 0, "finished": 3, "planned": 10, "missing": [4, 5, 6, 7, 8, 9, 10],
                                                       "requests_used": 30, "censoring": "not_censored"}
    assert made["flights"][3]["result"] == "MISSING: cut short after 412 frames" and made["flights"][4]["result"] == "MISSING: not started"
    assert "**0 / 3**" in made["text"] and "`model_call_limit`" in made["text"]
    assert "7 of 10 flights are missing" in made["text"] and "not known: 4, 5" in made["text"]


def test_a_flight_that_lost_its_receipt_is_missing_even_if_the_log_says_it_landed(tmp_path, replayed):
    root = _study(tmp_path / "s", episodes=(1, 3))
    R._log(root, [r for n in (1, 2, 3) for r in R._played(n, 900, "landed_hard" if n == 2 else "crashed")])
    _outcomes(root, {3: "landed_hard"})
    made = sr.build(root)
    assert made["metric"]["landings"] == 1 and made["metric"]["finished"] == 2 and 2 in made["metric"]["missing"] and not made["verified"]
    assert "receipt is lost" in made["flights"][1]["result"] and "NOT VERIFIED" in made["text"]
    assert "earlier landing is not excluded: 2" in made["text"]


def test_a_flight_the_game_broke_is_missing_not_a_crash(tmp_path, replayed):
    root = _study(tmp_path / "s", episodes=(1,), stop="game_failure")
    R._log(root, [*R._played(1, 900, "crashed"), *R._played(2, 50), {"event": "environment_failure", "episode": 2, "episode_frame_after": 50, "error": "x"}])
    made = sr.build(root)
    assert made["metric"]["finished"] == 1 and "the game itself broke" in made["flights"][1]["result"]


def test_a_mock_is_marked_as_a_mock_everywhere(tmp_path, replayed):
    made = sr.build(R._hand_built(tmp_path / "s", episodes=range(1, 11), planned=10))
    text = made["text"]
    assert made["kind"] == "mock" and text.startswith("# MOCK REHEARSAL, not a result") and results.MOCK_LABEL in text
    assert "this MOCK session" in text and "the AI session" not in text and sr.DESIGN not in text and "no money was spent" in text


def test_a_smoke_test_is_never_put_beside_the_baselines(tmp_path, replayed):
    """Like the real one: the call limit ended it while the only flight was still going."""
    root = _as_ai(tmp_path / "s", episodes=(), planned=1, calls=30, cap="0.50", stop="model_call_limit")
    R._log(root, R._played(1, 1165))
    made = sr.build(root)
    assert made["kind"] == "smoke" and sr.SMOKE in made["text"] and "matched-1000" not in made["text"]
    assert made["verified"] and "**0 / 0**, of 1 planned" in made["text"] and "cut short after 1165 frames" in made["text"]


@pytest.mark.parametrize("change,why", [
    (lambda g: g["config"].update(max_model_calls=300), "neither the study"), (lambda g: g["config"].update(model_id="claude-sonnet-5-6"), "model settings"),
    (lambda g: g["config"].update(adapter_settings=[["effort", "high"], ["thinking", "disabled"]]), "model settings")])
def test_another_kind_of_session_is_refused(tmp_path, replayed, change, why):
    root = _study(tmp_path / "s")
    host = json.loads((root / "host_session.json").read_text(encoding="utf-8"))
    change(host["gateway_session"])
    (root / "host_session.json").write_text(json.dumps(host), encoding="utf-8")
    with pytest.raises(sr.ReportRefused, match=why):
        sr.build(root)


@pytest.mark.parametrize("calls,cap,total", [(31, "0.50", "1.00"), (150, "0.86", "1.00"), (30, "0.51", "1.00"), (30, "0.50", "1.01"), (30, "none", "1.00")])
def test_one_episode_alone_is_not_a_smoke_test(tmp_path, replayed, calls, cap, total):
    root = _as_ai(tmp_path / "s", episodes=(1,), planned=1, calls=30, cap="0.50")
    host = json.loads((root / "host_session.json").read_text(encoding="utf-8"))
    host["gateway_session"]["config"].update(max_model_calls=calls, session_cap_usd=cap, cumulative_cap_usd=total)
    (root / "host_session.json").write_text(json.dumps(host), encoding="utf-8")
    with pytest.raises(sr.ReportRefused, match="nor a smoke test within its limits"):
        sr.build(root)


def test_the_smoke_limits_are_the_live_gates():
    from rewardbench.blindplay import live_transport as lt
    assert sr.SMOKE_LIMITS == {"episodes": lt.APPROVED_MAX_EPISODES, "calls": lt.APPROVED_MAX_MODEL_CALLS, "session_cap_usd": lt.APPROVED_SESSION_CAP_USD,
                               "cumulative_cap_usd": lt.APPROVED_CUMULATIVE_CAP_USD}


@pytest.mark.parametrize("outcome", ["landed_sideways", "landed", "LANDED_HARD", "", None, 1])
def test_an_unknown_outcome_is_refused_not_counted(tmp_path, replayed, outcome):
    root = _study(tmp_path / "s")
    _outcomes(root, {4: outcome})
    with pytest.raises(sr.ReportRefused, match="flight 4 has an outcome that the referee does not know"):
        sr.build(root)


# ---------------------------------------------------------------- nothing local in what may be published
WINDOWS, MAC, LINUX = r"C:\Users\Jane O'Doe\react-m1\runs\s\referee\x.json", "/Users/jane.doe/react m1/x.json", "/home/jane-doe/x.json"


@pytest.mark.parametrize("path", [WINDOWS, WINDOWS.replace("\\", "/"), WINDOWS.replace("\\", "\\\\"), r"\\server\jane-doe\x", r"\\?\C:\Users\Jane Doe\x",
                                  "file:///C:/Users/Jane%20Doe/x", MAC, LINUX])
def test_neither_file_holds_a_local_path(tmp_path, monkeypatch, capsys, path):
    root = _study(tmp_path / "jane-doe" / "s")
    host = json.loads((root / "host_session.json").read_text(encoding="utf-8"))
    host["watchdog_fired"] = path       # it is repeated among the reasons
    (root / "host_session.json").write_text(json.dumps(host), encoding="utf-8")
    monkeypatch.setattr(results, "_replay_copy", lambda ref: {
        "reproduced": False, "original": str(ref), "error": f"FileNotFoundError: [Errno 2] No such file or directory: {path!r} and '{path}'"})
    assert sr.main(["report", str(root), "--out", str(tmp_path / "o")]) == 1
    capsys.readouterr()
    for name in ("REPORT.md", "report.json"):
        text = (tmp_path / "o" / name).read_text(encoding="utf-8")
        assert sr.LOCAL_PATH in text and "No such file or directory" in text
        for private in ("jane", "doe", "users", "server", str(tmp_path), json.dumps(str(tmp_path))[1:-1], tmp_path.as_posix()):
            assert private.lower() not in text.lower(), (name, private)
    summary = json.loads((tmp_path / "o" / "report.json").read_text(encoding="utf-8"))["summary"]
    assert summary["header"]["session_dir"] == sr.SESSION
    assert summary["integrity"]["replay_receipt"]["original"].replace("\\", "/") == f"{sr.SESSION}/referee"


@pytest.mark.parametrize("path", [r"..\bob\x", r"~\bob\x", r"\Users\bob\x", "../bob/x", "~/bob/x", "./bob/x", r"runs\bob\x", "runs/bob/x", r"bob smith\x",
                                  r"runs\\bob\\x"])
def test_an_error_text_holds_no_path_of_any_kind(tmp_path, monkeypatch, replayed, path):
    for text in (f"could not open {path!r}", f"could not open '{path}': denied", *([f"could not open {path}"] if " " not in path else [])):
        for field in ("error", "reasons", "problems"):
            assert "bob" not in str(sr.without_local_paths({field: [text]}, tmp_path)), text
    root = _study(tmp_path / "s")
    monkeypatch.setattr(results, "_replay_copy", lambda ref: {"reproduced": False, "original": "s/referee", "error": f"No file: {path!r}"})
    monkeypatch.chdir(tmp_path)
    made = sr.build(Path("s"))
    assert "bob" not in made["text"] + json.dumps(made["summary"]) and "No file" in made["text"]
    assert made["summary"]["header"]["session_dir"] == sr.SESSION and made["summary"]["integrity"]["replay_receipt"]["original"] == f"{sr.SESSION}/referee"
    assert root.is_dir()


@pytest.mark.parametrize("text", ["referee/session.json missing or unreadable", "referee/screenshots/000001.png is missing", "1/2 of 10",
                                  "host_transcript.jsonl and referee/player_transcript.jsonl do not record the same screenshots", "host status 'x' (not 'closed')"])
def test_our_own_file_names_stay_readable(tmp_path, text):
    assert sr.without_local_paths({"problems": [text]}, tmp_path) == {"problems": [text]}


# ---------------------------------------------------------------- the name of the person who approved
NAMED = "claude-haiku-5-5 (AI, authorized by Jane Q. Doe (owner))"


@pytest.mark.parametrize("label,public", [
    (NAMED, "claude-haiku-5-5 (AI)"), ("x (AI, Authorised by\nJane)", "x (AI)"), ("x authorized by Jane", "x"), ("pytest (NOT AI)", "pytest (NOT AI)"),
    ("unavailable", "unavailable"), (None, None)])
def test_the_public_label_has_no_name(label, public):
    assert results.public_label(label) == public


@pytest.mark.parametrize("kind", ["study", "smoke"])
def test_no_published_file_names_who_approved(tmp_path, replayed, capsys, kind):
    root = _study(tmp_path / "s") if kind == "study" else _as_ai(tmp_path / "s", episodes=(1,), planned=1, calls=30, cap="0.50")
    path = root / "referee" / "session.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["player"]["label"] = NAMED
    path.write_text(json.dumps(data), encoding="utf-8")
    before = R._digest(root)
    assert sr.main(["report", str(root), "--out", str(tmp_path / "o")]) == 0
    assert "Jane" not in capsys.readouterr().out
    for name in ("REPORT.md", "report.json"):
        assert "Jane" not in (tmp_path / "o" / name).read_text(encoding="utf-8")
    report = json.loads((tmp_path / "o" / "report.json").read_text(encoding="utf-8"))
    assert report["kind"] == kind and report["summary"]["header"]["player_label"] == "claude-haiku-5-5 (AI)"
    label = footage.build_label(data, "0" * 64, [], json.loads((root / "host_session.json").read_text(encoding="utf-8")))
    assert label["player_label"] == "claude-haiku-5-5 (AI)" and label["player_kind"].startswith("AI PLAYER")
    assert R._digest(root) == before, "the raw evidence keeps the name"


@pytest.mark.parametrize("text", ["2 / 10", "10/10", "docs/a.md", "https://platform.claude.com/x/y", "a/b\\c", "ratio 1/2, and/or", "<run-clone>\\runs\\x"])
def test_ordinary_text_is_left_alone(tmp_path, text):
    assert sr.without_local_paths({"a": [text, 1, None]}, tmp_path) == {"a": [text, 1, None]}


def test_a_scripted_or_unknown_player_is_refused(tmp_path, replayed):
    root = _study(tmp_path / "s")
    (root / "host_session.json").unlink()
    with pytest.raises(sr.ReportRefused, match="not a session of an AI"):
        sr.build(root)


def test_a_failed_or_skipped_replay_is_said_first_and_there_is_no_video(tmp_path, monkeypatch, capsys):
    root = _study(tmp_path / "s")
    monkeypatch.setattr(results, "_replay_copy", lambda ref: {"reproduced": False, "error": "pictures differ"})
    monkeypatch.setattr(footage, "render", lambda *a, **k: pytest.fail("a video was made"))
    monkeypatch.setattr(footage, "video_tools_missing", lambda: None)
    assert sr.main(["report", str(root), "--out", str(tmp_path / "o"), "--video"]) == 2 and not (tmp_path / "o").exists()
    shown = capsys.readouterr().out
    assert shown.index("NOT VERIFIED") < shown.index("Every flight") and "pictures differ" in shown
    assert sr.main(["report", str(root), "--no-replay"]) == 1 and "replay was skipped" in capsys.readouterr().out


def test_the_report_folder_holds_hashes_and_the_evidence_is_only_read(tmp_path, replayed, monkeypatch, capsys):
    root = _study(tmp_path / "s")
    before = R._digest(root)
    asked = []

    def render(session, out, **kwargs):
        asked.append(session)
        out.mkdir()
        (out / "footage.mp4").write_bytes(b"film")

    monkeypatch.setattr(footage, "render", render)
    monkeypatch.setattr(footage, "video_tools_missing", lambda: None)
    assert sr.main(["report", str(root), "--out", str(tmp_path / "o"), "--video"]) == 0 and asked == [root.resolve()]
    sums = dict(reversed(line.split("  ")) for line in (tmp_path / "o" / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines())
    assert set(sums) == {"REPORT.md", "report.json", "video/footage.mp4"} and sums == {n: R._digest(tmp_path / "o")[n] for n in sums}
    assert R._digest(root) == before
    with pytest.raises(SystemExit):
        sr.main(["report", str(root), "--out", str(tmp_path / "o")])
    assert sr.main(["report", str(root), "--out", str(root / "o")]) == 2 and R._digest(root) == before
    capsys.readouterr()


@pytest.fixture
def no_imageio(monkeypatch):
    monkeypatch.setitem(sys.modules, "imageio_ffmpeg", None)       # an import of it now fails, as on the PC of the first smoke test


def test_a_missing_video_tool_is_said_before_the_long_work(tmp_path, monkeypatch, capsys, no_imageio):
    root = _study(tmp_path / "s")
    monkeypatch.setattr(results, "summarize", lambda *a, **k: pytest.fail("the replay started"))
    monkeypatch.setattr(footage, "render", lambda *a, **k: pytest.fail("the replay started"))
    assert sr.main(["report", str(root), "--out", str(tmp_path / "o"), "--video"]) == 2
    assert footage.main([str(root), "--out", str(tmp_path / "o"), "--require-video"]) == 2
    shown = capsys.readouterr().err
    assert shown.count("REFUSED: no playable video") == 2 and shown.count("pip install") == 2 and not (tmp_path / "o").exists()


def test_a_refused_film_does_not_lose_the_report(tmp_path, monkeypatch):
    def refuse(*a, **k):
        raise RuntimeError("no film")

    monkeypatch.setattr(footage, "render", refuse)
    with pytest.raises(RuntimeError, match="no film"):
        sr.write(tmp_path / "s", tmp_path / "o", {"text": "# Report\n", "verified": True}, video=True)
    sums = (tmp_path / "o" / "SHA256SUMS.txt").read_bytes()
    assert (tmp_path / "o" / "REPORT.md").exists() and b"REPORT.md" in sums and b"report.json" in sums and b"\r" not in sums


def test_pictures_instead_of_a_video_are_announced(tmp_path, monkeypatch, capsys, no_imageio):
    monkeypatch.setattr(footage, "render", lambda *a, **k: {"frame_count": 388})
    assert footage.main(["s", "--out", str(tmp_path / "o")]) == 0
    shown = capsys.readouterr()
    assert "NOT A VIDEO: only 388 numbered pictures" in shown.err and "pip install" in shown.err and json.loads(shown.out) == {"frame_count": 388}


@pytest.mark.parametrize("ending", [b"\n", b"\r\n"])
def test_the_baselines_are_recognised_with_either_line_ending(tmp_path, ending):
    copy = tmp_path / "baselines"
    shutil.copytree(sr.BASELINES, copy)
    for path in (p for p in copy.rglob("*") if p.is_file()):
        path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", ending))
    assert len(sr.load_baselines(copy)[sr.MATCHED]) == 7 and pre.baseline_hashes(copy) == pre.baseline_hashes(sr.BASELINES)


def test_a_changed_baseline_is_refused(tmp_path, replayed):
    copy = tmp_path / "baselines"
    shutil.copytree(sr.BASELINES, copy)
    path = copy / "summaries" / "matched-1000_01_idle.json"
    path.write_text(path.read_text(encoding="utf-8").replace('"finished_episodes": 10', '"finished_episodes": 9'), encoding="utf-8")
    with pytest.raises(sr.ReportRefused, match="not the published one"):
        sr.build(_study(tmp_path / "s"), baselines=copy)


@pytest.mark.parametrize("text,bad", [
    ("The model learned to land.", True), ("It improves because of practice.", True), ("The AI can play the game", True), ("It was better than idle.", True),
    ("Landings were recorded in 2 of 10 finished flights.", False), ("It crashed in every flight.", False)])
def test_the_protocols_forbidden_words_are_found(tmp_path, capsys, text, bad):
    (tmp_path / "post.md").write_text(text, encoding="utf-8")
    assert sr.main(["check-wording", str(tmp_path / "post.md")]) == int(bad)
    capsys.readouterr()


# ---------------------------------------------------------------- the pre-registration record
TODAY = date(2027, 1, 4)
HERE = {"os_build": "Windows-11-test", "python": "3.11.9", "playwright": "1.66.0", "browser": "160.0.8195.19", "container_sid": "S-1-15-2-1",
        "runtime_image": "f" * 64}


def _project(first, second):
    """The acceptances as the real PROJECT.md words them, the first one twice."""
    return (f"# Project\n\n> On 2026-11-05 I accept `{pre.PROTOCOL_FILE}` at commit `{first}` as protocol P1 v1 (research settings).\n\n"
            "> On 2026-12-25, I authorize one M1 smoke test under the protocol. For the flag commit, I accept red CI on these conditions.\n\n"
            f"> On 2026-12-25, I accept rule 18 (stop when the game itself breaks) in\n> `{pre.PROTOCOL_FILE}` at commit `{second}`. Nothing else changes.\n\n"
            f"On **2026-11-05**, I accept `{pre.PROTOCOL_FILE}` at commit **`{first}`** as **protocol P1 v1**.\n")


@pytest.fixture
def smoke(tmp_path, monkeypatch):
    """A repository with the smoke test's commit and one later change, a smoke record and its ledger."""
    repo = tmp_path / "repo"
    (repo / "docs").mkdir(parents=True)

    def git(*args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false", *args],
                              cwd=repo, check=True, capture_output=True, text=True).stdout.strip()

    git("init", "-q")
    git("config", "core.autocrlf", "false")
    accepted = []
    for text in ("the protocol\n", "the protocol\nrule 18\n"):
        (repo / pre.PROTOCOL_FILE).write_text(text, encoding="utf-8", newline="\n")
        git("add", ".")
        git("commit", "-qm", "protocol")
        accepted.append(git("rev-parse", "HEAD"))
    monkeypatch.setattr(pre, "PROTOCOL_COMMIT", accepted[0])
    monkeypatch.setattr(pre, "RULE_18_COMMIT", accepted[1])
    (repo / "PROJECT.md").write_text(_project(*accepted), encoding="utf-8")
    (repo / "docs" / "a.md").write_text("one\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-qm", "smoke")
    commit = git("rev-parse", "HEAD")
    (repo / "docs" / "a.md").write_text("two\n", encoding="utf-8")
    (repo / "code.py").write_text("x = 1\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-qm", "later")
    tools = hashlib.sha256(json.dumps([dict(x) for x in contract.V2.tools], sort_keys=True).encode()).hexdigest()
    root = _as_ai(tmp_path / "smoke-1", episodes=(), planned=1, calls=30, cap="0.50", stop="model_call_limit", contract={"tools_sha256": tools},
                  session_id="smoke-1")
    R._log(root, R._played(1, 1165))
    path = root / "referee" / "session.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["software"]["git"] = {"commit": commit, "dirty": False}
    path.write_text(json.dumps(data), encoding="utf-8")
    ledger = sl.SpendLedger(tmp_path / "ledger.jsonl", mode=sl.MODE_LIVE)
    ledger.record_opening_balance("0.106019", "earlier")
    charge = ledger.reserve(session="smoke-1", call=1, worst_case="0.04", session_cap="0.5", cumulative_cap="1")
    ledger.settle(charge, charged="0.02", basis="provider_usage")
    monkeypatch.setattr(pre, "REPOSITORY", repo)
    monkeypatch.setattr(pre, "machine", lambda: dict(HERE))
    return {"root": root, "ledger": ledger, "repo": repo, "git": git, "commit": commit, "tmp": tmp_path, "accepted": accepted}


def _record(smoke, **kwargs):
    return pre.record(**{"smoke_session": smoke["root"], "ledger": smoke["ledger"].path, "prices_checked": "2027-01-03", "today": TODAY, **kwargs})


def test_the_record_has_every_field_of_section_14(smoke):
    (smoke["tmp"] / "why.txt").write_text("# comment\ndocs/: wording only\ncode.py: new tool, not used by a session\n", encoding="utf-8")
    text = _record(smoke, reasons=smoke["tmp"] / "why.txt", browser_decision="kept and disclosed")
    config = _config(10, 150, "0.873981000")
    for wanted in (smoke["git"]("rev-parse", "HEAD"), smoke["commit"], config.sha256(), _config(1, 30, "0.50").sha256(), "f" * 64, "Windows-11-test",
                   "160.0.8195.19", "S-1-15-2-1", "claude-haiku-5-5", "keyset.v2", "http.client", "Python 3.11.9", "2027-01-03", "$0.873981000", "10 episodes",
                   "bb527a18a5ad88e82769ee800d97b2bfe8c9de73d856be688024e0286d6922dd", "baseline_run_log.json", "`docs/a.md` (M): wording only",
                   "`code.py` (A): new tool", "kept and disclosed", "156.0.8078.4"):
        assert wanted in text, wanted
    assert text.count("  summaries/") == 14 and pre.TODO not in text and "REHEARSAL" not in text


def _files(repo):
    return {p: p.read_bytes() for p in repo.rglob("*") if p.is_file() and ".git" not in p.parts}


def test_what_only_the_owner_knows_is_left_open_and_the_command_says_so(smoke, capsys):
    before = _files(smoke["repo"])
    today = pre.datetime.now(pre.timezone.utc).astimezone().date().isoformat()
    code = pre.main(["--smoke-session", str(smoke["root"]), "--ledger", str(smoke["ledger"].path), "--prices-checked", today])
    shown = capsys.readouterr()
    assert code == 1 and shown.out.count(pre.TODO) == 3 and "NOT FINISHED: 3" in shown.err
    assert _files(smoke["repo"]) == before, "it only prints"


def _commit(smoke, name, text):
    (smoke["repo"] / name).write_text(text, encoding="utf-8", newline="\n")
    smoke["git"]("add", ".")
    smoke["git"]("commit", "-qm", "change")


def _protocol_rows(smoke):
    return [line for line in _record(smoke).splitlines() if line.startswith("| Protocol")]


def test_the_record_names_every_accepted_protocol_text(smoke):
    first, second = smoke["accepted"]
    rows = _protocol_rows(smoke)
    assert rows[0] == f"| Protocol text, accepted 2026-11-05 | `{first}` |" and len(rows) == 2
    assert rows[1].startswith(f"| Protocol change, accepted 2026-12-25 | `{second}`:") and "rule 18" in rows[1]
    correction = "On 2027-01-02, I accept this correction to protocol section 6 (Money) for P1 v1: an upper bound | instead of the estimate."
    _commit(smoke, "PROJECT.md", _project(first, second) + f"\n> {correction}\n")
    rows = _protocol_rows(smoke)
    _commit(smoke, "PROJECT.md", (smoke["repo"] / "PROJECT.md").read_text(encoding="utf-8") + "\n" + _record(smoke))
    assert _protocol_rows(smoke) == rows, "an earlier record in PROJECT.md changes nothing"
    assert len(rows) == 3 and "accepted 2027-01-02" in rows[2] and correction.replace("|", "\\|") in rows[2] and pre.TODO not in "".join(rows)


@pytest.mark.parametrize("change,why", [
    (lambda text, a, b: text.replace("I accept rule 18", "I like rule 18"), "no clear acceptance of rule 18"),
    (lambda text, a, b: text.replace(a, b), "no clear acceptance of the protocol text"),
    (lambda text, a, b: "", "no clear acceptance of the protocol text"),
    (lambda text, a, b: text + "\n> On YYYY-MM-DD, I accept these additions to protocol section 10.\n", "say whether this"),
    (lambda text, a, b: text + "\n> On 2999-01-01, I accept these additions to protocol section 10.\n", "say whether this"),
    (lambda text, a, b: text + "\n> On 2027-01-02, I do not accept these additions to protocol section 10.\n", "say whether this"),
    (lambda text, a, b: text + "\nOn 2027-01-02, I withdraw rule 18 of the protocol.\n", "say whether this"),
    (lambda text, a, b: text + f"\n> On 2027-01-02, I accept the protocol at commit `{'e' * 40}`.\n", "say whether this")])
def test_an_unclear_acceptance_is_left_to_the_owner(smoke, change, why):
    _commit(smoke, "PROJECT.md", change(_project(*smoke["accepted"]), *smoke["accepted"]))
    assert [r for r in _protocol_rows(smoke) if pre.TODO in r and why in r]


def test_a_protocol_file_that_nobody_accepted_is_left_to_the_owner(smoke):
    _commit(smoke, pre.PROTOCOL_FILE, "another text\n")
    assert [r for r in _protocol_rows(smoke) if pre.TODO in r and "differs from every accepted commit" in r]


def test_the_real_project_file_records_both_acceptances():
    """The two commits and the wording in this repository. CI has only the newest commit, so the files at those commits are not compared here."""
    text = (sr.BASELINES.parents[1] / "PROJECT.md").read_text(encoding="utf-8")
    assert f"I accept rule 18 (stop calling the AI when the game itself breaks) in `{pre.PROTOCOL_FILE}` at commit `{pre.RULE_18_COMMIT}`" in text
    assert f"On 2026-11-05 I accept `{pre.PROTOCOL_FILE}` at commit `{pre.PROTOCOL_COMMIT}`" in text


def _dirty(s):
    (s["repo"] / "code.py").write_text("x = 2\n", encoding="utf-8")


def _open_charge(s):
    s["ledger"].reserve(session="smoke-1", call=2, worst_case="0.01", session_cap="0.5", cumulative_cap="1")


def _edit_host(change):
    def apply(s):
        path = s["root"] / "host_session.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        change(data["gateway_session"])
        path.write_text(json.dumps(data), encoding="utf-8")
    return apply


@pytest.mark.parametrize("change,why", [
    (_dirty, "uncommitted"), (_open_charge, "reconcile"), (lambda s: s["ledger"].path.unlink(), "no ledger"),
    (_edit_host(lambda g: g["contract"].update(tools_sha256="0" * 64)), "tools differ"),
    (_edit_host(lambda g: g["config"].update(max_model_calls=31)), "not a smoke test within its limits"),
    (_edit_host(lambda g: g["config"].update(session_cap_usd="0.51")), "not a smoke test within its limits"),
    (_edit_host(lambda g: g["config"].update(new_setting=1)), "cannot use"),
    (_edit_host(lambda g: g["config"].pop("max_output_tokens")), "changed these settings.*max_output_tokens"),
    (_edit_host(lambda g: g.update(session_id="other")), "does not hold"),
    (_edit_host(lambda g: g.update(transport_reaches_provider=False)), "not a real smoke test"),
    (lambda s: (s["root"] / "referee" / "episodes.jsonl").unlink(), "do not pass their checks")])
def test_a_wrong_record_is_refused(smoke, change, why):
    change(smoke)
    with pytest.raises(pre.RecordRefused, match=why):
        _record(smoke)


@pytest.mark.parametrize("day", ["2026-12-27", "2027-01-05", "yesterday"])
def test_an_old_price_check_is_refused(smoke, day):
    with pytest.raises(pre.RecordRefused, match="prices"):
        _record(smoke, prices_checked=day)


def test_a_mock_is_accepted_only_as_a_marked_rehearsal(smoke):
    _edit_host(lambda g: g.update(transport_reaches_provider=False))(smoke)
    text = _record(smoke, rehearsal=True)
    assert text.count(pre.REHEARSAL) == 2


def test_the_record_is_made_only_on_windows(monkeypatch):
    monkeypatch.setattr(pre.isolation, "supported", lambda: "not here")
    with pytest.raises(pre.RecordRefused, match="Windows PC"):
        pre.machine()


@R.needs_sandbox
def test_the_real_machine_facts_can_be_read_on_windows():
    if pre.sys.platform != "win32":
        pytest.skip("Windows only")
    here = pre.machine()
    assert re.fullmatch(r"[0-9a-f]{64}", here["runtime_image"]) and re.match(r"\d+\.", here["browser"]) and here["container_sid"].startswith("S-1-15-2-")


# ---------------------------------------------------------------- ten real mock flights, a fresh browser and the film (Windows and macOS CI)
@R.needs_sandbox
def test_a_mock_study_goes_through_the_whole_report(tmp_path, capsys, monkeypatch):
    session = R._study(tmp_path)
    before = R._digest(session)
    real = footage.render
    monkeypatch.setattr(footage, "render", lambda s, out: real(s, out, every=60, episode=2))      # the whole film takes minutes
    film = [] if footage.video_tools_missing() else ["--video"]
    assert sr.main(["report", str(session), "--out", str(tmp_path / "o"), *film]) == 0, capsys.readouterr()
    text = (tmp_path / "o" / "REPORT.md").read_text(encoding="utf-8")
    assert "MOCK REHEARSAL" in text and "reproduced = True" in text and "/ 10**, of 10 planned" in text
    assert (tmp_path / "o" / "video" / "footage.mp4").is_file() is bool(film) and R._digest(session) == before
