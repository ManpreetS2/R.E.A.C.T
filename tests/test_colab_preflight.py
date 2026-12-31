from __future__ import annotations

import importlib.util
import json
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "colab_preflight.py"
SPEC = importlib.util.spec_from_file_location("colab_preflight", SCRIPT)
assert SPEC and SPEC.loader
cp = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(cp)


def _record(label: str, *, pipeline: float = 10.0, report: float = 3.0, rss: float = 12.0,
            tokens: float | None = None, latency: float | None = None) -> dict:
    model = None
    if tokens is not None or latency is not None:
        model = {
            "hf_repo": "org/model",
            "hf_revision": "a" * 40,
            "weights_sha256": "b" * 64,
            "quantization": "Q4",
        }
    return {
        "run_id": label,
        "platform": {"label": label},
        "git": {"commit": "c" * 40, "dirty": False},
        "config": {"sha256": "e" * 64},
        "seeds": {"seed": 0},
        "model": model,
        "timing": {"mock_pipeline_ms": pipeline, "report_build_ms": report},
        "memory": {"peak_child_rss_mb": rss},
        "throughput": {"tokens_per_s": tokens, "warm_latency_ms_p50": latency},
        "outcome": {"status": "PASS_MOCK_PIPELINE", "cost_usd": 0, "live_gate": False},
    }


def test_collect_preflight_reports_platform_extras_and_closed_gates() -> None:
    report = cp.collect_preflight(
        environ={},
        python_version=(3, 12, 1),
        hardware={"environment": "colab-free", "accelerator": "T4"},
        installed={
            "pytest": "9.0", "numpy": "2.0", "scipy": "1.14", "matplotlib": "3.9",
            "gymnasium": "1.0", "imageio": "2.0", "imageio-ffmpeg": "0.5",
        },
        gates={"safe": True, "status": "closed", "live_calls_permitted": False, "local_vlm_permitted": False},
    )
    assert report["ready_for_mock_benchmark"] is True
    assert report["hardware"]["accelerator"] == "T4"
    assert report["installed_extras"]["blindplay"]["playwright"] is None
    assert report["local_inference_authorized"] is False
    assert report["safety"]["inference_started"] is False


def test_hardware_report_identifies_m4_arm64(monkeypatch) -> None:
    calls = []

    def run(args, **kwargs):
        calls.append(args)
        output = "Apple M4 Pro" if args[-1] == "machdep.cpu.brand_string" else str(24 * 1024**3)
        return subprocess.CompletedProcess(args, 0, output, "")

    hardware = cp._hardware_report(environ={}, system="Darwin", machine="arm64", run=run)
    assert hardware["environment"] == "m4"
    assert hardware["accelerator"] == "Apple M4 Pro"
    assert hardware["ram_total_mb"] == 24576.0
    assert len(calls) == 2


@pytest.mark.parametrize(("name", "expected"), [("Tesla T4", "T4"), ("NVIDIA L4", "L4")])
def test_hardware_report_identifies_colab_gpu(name, expected, tmp_path: Path) -> None:
    def run(args, **kwargs):
        return subprocess.CompletedProcess(args, 0, f"{name}, 555.1, 16384\n", "")

    hardware = cp._hardware_report(
        environ={"COLAB_RELEASE_TAG": "release"}, system="Linux", machine="x86_64",
        which=lambda binary: "/usr/bin/nvidia-smi" if binary == "nvidia-smi" else None,
        run=run, content_dir=tmp_path,
    )
    assert hardware["environment"] == "colab-free"
    assert hardware["accelerator"] == expected
    assert hardware["gpu_name"] == name
    assert hardware["vram_total_mb"] == 16384.0


def test_hardware_report_reports_colab_cpu_without_nvidia_smi(tmp_path: Path) -> None:
    hardware = cp._hardware_report(
        environ={"COLAB_GPU": "0"}, system="Linux", machine="x86_64",
        which=lambda _binary: None, content_dir=tmp_path,
    )
    assert hardware["environment"] == "colab-free"
    assert hardware["accelerator"] == "CPU"
    assert hardware["gpu_name"] is None


@pytest.mark.parametrize(
    ("environ", "python_version", "gates", "expected"),
    [
        ({"OPENAI_API_KEY": "set"}, (3, 12, 0), {"safe": True}, "no_paid_api_keys"),
        ({"HTTPS_PROXY": "http://proxy"}, (3, 12, 0), {"safe": True}, "no_ambient_proxy"),
        ({}, (3, 10, 9), {"safe": True}, "python_at_least_3_11"),
        ({}, (3, 12, 0), {"safe": False}, "model_gates_closed"),
    ],
)
def test_collect_preflight_fails_closed(environ, python_version, gates, expected) -> None:
    report = cp.collect_preflight(
        environ=environ,
        python_version=python_version,
        hardware={"environment": "colab-free", "accelerator": "CPU"},
        installed={name: "1" for values in cp.EXTRA_DISTRIBUTIONS.values() for name in values},
        gates=gates,
    )
    assert report["checks"][expected] is False
    assert report["ready_for_mock_benchmark"] is False


def test_checkpoint_sqlite_uses_backup_and_verifies_sha256(tmp_path: Path) -> None:
    source = tmp_path / "source.sqlite"
    checkpoint = tmp_path / "checkpoints" / "copy.sqlite"
    with closing(sqlite3.connect(source)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE samples (value TEXT NOT NULL)")
        db.execute("INSERT INTO samples VALUES ('committed in WAL')")
        db.commit()
    result = cp.checkpoint_sqlite(source, checkpoint)
    assert result["backup_method"] == "sqlite3.Connection.backup"
    assert result["verified"] is True
    assert cp.verify_checkpoint(checkpoint, result["sha256"]) is True
    with closing(sqlite3.connect(checkpoint)) as db:
        assert db.execute("SELECT value FROM samples").fetchone()[0] == "committed in WAL"
    assert not Path(str(source) + "-wal").exists() or Path(str(source) + "-wal").stat().st_size == 0
    with pytest.raises(FileExistsError):
        cp.checkpoint_sqlite(source, checkpoint)


def test_checkpoint_sqlite_leaves_wal_source_bytes_unchanged_and_opens_read_only(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "source.sqlite"
    checkpoint = tmp_path / "copy.sqlite"
    writer = sqlite3.connect(source)  # stays open, so the committed row lives only in the WAL during the backup
    try:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("CREATE TABLE samples (value TEXT NOT NULL)")
        writer.execute("INSERT INTO samples VALUES ('wal-only row')")
        writer.commit()
        before = {p.name: p.read_bytes() for p in tmp_path.glob("source.sqlite*")}
        assert before.get("source.sqlite-wal"), "precondition: the row must still be in a non-empty WAL"
        opened = []
        original_connect = sqlite3.connect

        def tracking_connect(database, *args, **kwargs):
            opened.append((str(database), kwargs.copy()))
            return original_connect(database, *args, **kwargs)

        monkeypatch.setattr(cp.sqlite3, "connect", tracking_connect)
        result = cp.checkpoint_sqlite(source, checkpoint)
        assert cp.verify_checkpoint(checkpoint, result["sha256"])
        source_opens = [(uri, options) for uri, options in opened if "source.sqlite" in uri]
        assert source_opens and all(options.get("uri") is True for _uri, options in source_opens)
        assert all("mode=ro" in uri for uri, _options in source_opens)
        after = {p.name: p.read_bytes() for p in tmp_path.glob("source.sqlite*")}
        assert before["source.sqlite"] == after["source.sqlite"]  # the main database file is never written
        assert before["source.sqlite-wal"] == after["source.sqlite-wal"]  # nor is the WAL (no checkpoint by us)
        with closing(original_connect(checkpoint)) as db:
            assert db.execute("SELECT value FROM samples").fetchone()[0] == "wal-only row"
    finally:
        writer.close()


def test_checkpoint_sqlite_reports_sidecar_limitations(tmp_path: Path) -> None:
    source = tmp_path / "source.sqlite"
    with closing(sqlite3.connect(source)) as db:
        db.execute("CREATE TABLE samples (value TEXT)")
        db.commit()
    result = cp.checkpoint_sqlite(source, tmp_path / "copy.sqlite")
    assert result["source_access"] == "read_only"
    assert "sidecar" in result["wal_note"].lower()


def test_run_receipt_records_subprocess_failure_without_secrets_or_overwrite(tmp_path: Path, monkeypatch) -> None:
    runner_path = Path(__file__).resolve().parents[1] / "notebooks" / "run_m4_mock_benchmark.py"
    runner_spec = importlib.util.spec_from_file_location("mock_benchmark", runner_path)
    assert runner_spec and runner_spec.loader
    pytest.importorskip("resource", reason="the benchmark runner uses the POSIX-only resource module")
    runner = importlib.util.module_from_spec(runner_spec)
    runner_spec.loader.exec_module(runner)
    monkeypatch.setattr(runner, "PAID_ENV_VARS", ())
    monkeypatch.setattr(runner, "PROXY_ENV_VARS", ())
    monkeypatch.setattr(runner, "_detect_platform", lambda label: {"label": label, "ram_total_mb": 0, "vram_total_mb": None})
    monkeypatch.setattr(runner.subprocess, "check_output", lambda *a, **k: "a" * 40)
    monkeypatch.setattr(runner.sys, "platform", "linux")
    monkeypatch.setattr(runner, "__file__", str(runner_path))
    monkeypatch.setattr(runner.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(
        subprocess.CalledProcessError(17, ["mock-command"], stderr="ANTHROPIC_API_KEY=must-not-appear")
    ))
    work = tmp_path / "work"
    output = tmp_path / "receipt.json"
    rc = runner.main(["--work-dir", str(work), "--out", str(output)])
    assert rc == 17
    receipt = json.loads(output.read_text(encoding="utf-8"))
    assert receipt["outcome"]["status"] == "FAILED"
    assert receipt["outcome"]["failed_stage"] == "mock_pipeline"
    assert "ANTHROPIC_API_KEY" not in output.read_text(encoding="utf-8")
    with pytest.raises(SystemExit, match="overwrite"):
        runner.main(["--work-dir", str(tmp_path / "other"), "--out", str(output)])


def test_checkpoint_sqlite_removes_partial_destination_on_failure(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "source.sqlite"
    checkpoint = tmp_path / "partial.sqlite"
    with closing(sqlite3.connect(source)) as db:
        db.execute("CREATE TABLE samples (value TEXT)")
        db.commit()

    def fail_hash(_path: Path) -> str:
        raise OSError("simulated post-backup verification failure")

    monkeypatch.setattr(cp, "_sha256_file", fail_hash)
    with pytest.raises(OSError, match="simulated post-backup"):
        cp.checkpoint_sqlite(source, checkpoint)
    assert not checkpoint.exists()


def test_verify_checkpoint_rejects_wrong_hash_and_invalid_format(tmp_path: Path) -> None:
    db_path = tmp_path / "valid.sqlite"
    with closing(sqlite3.connect(db_path)) as db:
        db.execute("CREATE TABLE sample (value INTEGER)")
        db.commit()
    with pytest.raises(ValueError, match="lowercase 64-character"):
        cp.verify_checkpoint(db_path, "not-a-hash")
    assert cp.verify_checkpoint(db_path, "0" * 64) is False


def test_compare_runs_formats_pipeline_metrics_and_keeps_inference_unavailable() -> None:
    comparison = cp.compare_runs(
        _record("m4", pipeline=100, report=20, rss=200),
        _record("colab", pipeline=80, report=25, rss=160),
    )
    assert comparison["metrics"]["mock_pipeline_ms"]["colab_minus_m4"] == -20
    assert comparison["metrics"]["report_build_ms"]["percent_change_from_m4"] == 25
    assert comparison["metrics"]["tokens_per_s"]["status"] == "unavailable_or_model_mismatch"
    assert comparison["model_identity_match"] is None
    assert "not model performance" in comparison["interpretation"]


def test_compare_runs_adds_local_inference_only_for_matching_model_identity() -> None:
    comparison = cp.compare_runs(
        _record("m4", tokens=10, latency=900),
        _record("colab", tokens=25, latency=400),
    )
    assert comparison["model_identity_match"] is True
    assert comparison["metrics"]["tokens_per_s"]["colab_minus_m4"] == 15
    assert comparison["metrics"]["warm_latency_ms_p50"]["colab_minus_m4"] == -500
    changed = _record("colab", tokens=25, latency=400)
    changed["model"]["weights_sha256"] = "d" * 64
    mismatch = cp.compare_runs(_record("m4", tokens=10, latency=900), changed)
    assert mismatch["model_identity_match"] is False
    assert mismatch["metrics"]["tokens_per_s"]["colab_minus_m4"] is None


@pytest.mark.parametrize(
    ("field", "value"),
    [("cost_usd", 0.01), ("live_gate", True), ("cost_usd", "not-a-number")],
)
def test_compare_runs_refuses_nonzero_cost_or_open_gate(field, value) -> None:
    m4 = _record("m4")
    m4["outcome"][field] = value
    with pytest.raises(ValueError):
        cp.compare_runs(m4, _record("colab"))


def test_compare_runs_accepts_json_file_paths(tmp_path: Path) -> None:
    m4_path = tmp_path / "m4.json"
    colab_path = tmp_path / "colab.json"
    m4_path.write_text(json.dumps(_record("m4")), encoding="utf-8")
    colab_path.write_text(json.dumps(_record("colab")), encoding="utf-8")
    assert cp.compare_runs(m4_path, colab_path)["cost_usd"] == 0


@pytest.mark.parametrize(
    ("group", "field", "value"),
    [("git", "commit", "d" * 40), ("config", "sha256", "f" * 64), ("seeds", "seed", 1)],
)
def test_compare_runs_refuses_unpaired_baselines(group, field, value) -> None:
    m4 = _record("m4")
    colab = _record("colab")
    colab[group][field] = value
    with pytest.raises(ValueError, match="same clean commit"):
        cp.compare_runs(m4, colab)


@pytest.mark.parametrize(
    "marker_location",
    [
        lambda record: record.update(run_id="pilot-STUDY-V3-m4"),
        lambda record: record.update(study="study-v3"),
        lambda record: record.update(protocol="study-v3 protocol"),
        lambda record: record["config"].update(name="Study-V3 config"),
        lambda record: record.update(checkpoint={"source": "study-v3"}),
        lambda record: record.update(metadata={"nested": ["prior STUDY-v3 pilot"]}),
    ],
)
def test_compare_runs_refuses_study_v3_markers_anywhere(marker_location) -> None:
    m4 = _record("m4")
    marker_location(m4)
    with pytest.raises(ValueError, match="study-v3 records are excluded"):
        cp.compare_runs(m4, _record("colab"))


def _load_runner(monkeypatch):
    runner_path = Path(__file__).resolve().parents[1] / "notebooks" / "run_m4_mock_benchmark.py"
    runner_spec = importlib.util.spec_from_file_location("mock_benchmark_receipts", runner_path)
    assert runner_spec and runner_spec.loader
    pytest.importorskip("resource", reason="the benchmark runner uses the POSIX-only resource module")
    runner = importlib.util.module_from_spec(runner_spec)
    runner_spec.loader.exec_module(runner)
    monkeypatch.setattr(runner, "PAID_ENV_VARS", ())
    monkeypatch.setattr(runner, "PROXY_ENV_VARS", ())
    monkeypatch.setattr(runner, "_detect_platform", lambda label: {"label": label, "ram_total_mb": 0, "vram_total_mb": None})
    monkeypatch.setattr(runner, "_installed_packages", lambda: {})
    monkeypatch.setattr(runner.subprocess, "check_output", lambda *a, **k: "a" * 40 if "rev-parse" in a[0] else "")
    monkeypatch.setattr(runner, "__file__", str(runner_path))
    return runner


def _fake_pipeline(cmd, *args, **kwargs):
    """Stand-in for the mock pipeline: creates the SQLite database the real run would write."""
    if "--database" in cmd:
        with closing(sqlite3.connect(cmd[cmd.index("--database") + 1])) as db:
            db.execute("CREATE TABLE runs (value TEXT)")
            db.commit()
    return subprocess.CompletedProcess(cmd, 0)


def test_successful_receipt_keeps_stage_history_and_start_time(tmp_path: Path, monkeypatch) -> None:
    runner = _load_runner(monkeypatch)
    monkeypatch.setattr(runner.subprocess, "run", _fake_pipeline)
    output = tmp_path / "receipt.json"
    assert runner.main(["--work-dir", str(tmp_path / "work"), "--out", str(output)]) == 0
    receipt = json.loads(output.read_text(encoding="utf-8"))
    outcome = receipt["outcome"]
    assert outcome["status"] == "PASS_MOCK_PIPELINE" and outcome["stage"] == "complete"
    assert outcome["completed_stages"] == ["mock_pipeline", "report_build", "checkpoint", "restore_verification"]
    assert outcome["remaining_stages"] == []
    assert "hard_kill_note" in outcome
    assert receipt["started_utc"] == receipt["created_utc"]
    assert receipt["finished_utc"] >= receipt["started_utc"]
    assert receipt["checkpoint"]["verified_on_restore"] is True


def test_checkpoint_failure_is_attributed_to_the_checkpoint_stage(tmp_path: Path, monkeypatch) -> None:
    runner = _load_runner(monkeypatch)
    monkeypatch.setattr(runner.subprocess, "run", _fake_pipeline)

    def broken_backup(src, dst):
        raise sqlite3.OperationalError("disk I/O error")
    monkeypatch.setattr(runner, "_sqlite_backup", broken_backup)
    output = tmp_path / "receipt.json"
    assert runner.main(["--work-dir", str(tmp_path / "work"), "--out", str(output)]) == 1
    outcome = json.loads(output.read_text(encoding="utf-8"))["outcome"]
    assert outcome["status"] == "FAILED" and outcome["failed_stage"] == "checkpoint"
    assert outcome["completed_stages"] == ["mock_pipeline", "report_build"]
    assert outcome["remaining_stages"] == ["checkpoint", "restore_verification"]


def test_interrupt_records_an_interrupted_receipt_and_still_raises(tmp_path: Path, monkeypatch) -> None:
    runner = _load_runner(monkeypatch)

    def interrupted(*a, **k):
        raise KeyboardInterrupt
    monkeypatch.setattr(runner.subprocess, "run", interrupted)
    output = tmp_path / "receipt.json"
    with pytest.raises(KeyboardInterrupt):
        runner.main(["--work-dir", str(tmp_path / "work"), "--out", str(output)])
    outcome = json.loads(output.read_text(encoding="utf-8"))["outcome"]
    assert outcome["status"] == "INTERRUPTED" and outcome["failed_stage"] == "mock_pipeline"


def test_every_receipt_rewrite_is_atomic_and_valid_json(tmp_path: Path, monkeypatch) -> None:
    runner = _load_runner(monkeypatch)
    monkeypatch.setattr(runner.subprocess, "run", _fake_pipeline)
    output = tmp_path / "receipt.json"
    seen = []
    real_replace = runner.os.replace

    def checked_replace(src, dst):
        if Path(dst) == output.resolve():
            seen.append(json.loads(Path(src).read_text(encoding="utf-8"))["outcome"]["status"])
            json.loads(output.read_text(encoding="utf-8"))  # the old receipt stays whole until the swap
        return real_replace(src, dst)
    monkeypatch.setattr(runner.os, "replace", checked_replace)
    assert runner.main(["--work-dir", str(tmp_path / "work"), "--out", str(output)]) == 0
    assert seen and seen[-1] == "PASS_MOCK_PIPELINE"
    assert not list(tmp_path.glob("receipt.json.*"))  # no temp files left behind


@pytest.mark.parametrize("status", ["FAILED", "INCOMPLETE", "INTERRUPTED", None])
def test_compare_runs_rejects_receipts_that_did_not_pass(status) -> None:
    bad = _record("colab")
    if status is None:
        del bad["outcome"]["status"]
    else:
        bad["outcome"]["status"] = status
    with pytest.raises(ValueError, match="PASS_MOCK_PIPELINE"):
        cp.compare_runs(_record("m4"), bad)
    with pytest.raises(ValueError, match="PASS_MOCK_PIPELINE"):
        cp.compare_runs(bad, _record("m4"))


def test_eval_notebook_receipt_is_atomic_and_keeps_stage_history() -> None:
    notebook = Path(__file__).resolve().parents[1] / "notebooks" / "react_colab_free_eval.ipynb"
    cells = json.loads(notebook.read_text(encoding="utf-8"))["cells"]
    bench = "".join(cells[6]["source"])
    assert "os.replace" in bench and "metrics_path.write_text" not in bench
    assert '"outcome": {' not in bench.split("record_stage(\"restore_verification\"")[-1]
    export = "".join(cells[7]["source"])
    assert 'open("x"' in export  # the manifest never overwrites an earlier one


def test_failure_receipts_never_contain_secrets_from_commands_or_messages(tmp_path: Path, monkeypatch) -> None:
    runner = _load_runner(monkeypatch)
    secret_cmd = ["python", "-m", "x", "--token", "sk-live-abcdef1234567890", "OPENAI_API_KEY=sk-proj-zzz999"]

    def fails(*a, **k):
        raise subprocess.CalledProcessError(17, secret_cmd, output="sk-live-abcdef1234567890")
    monkeypatch.setattr(runner.subprocess, "run", fails)
    output = tmp_path / "receipt.json"
    assert runner.main(["--work-dir", str(tmp_path / "work"), "--out", str(output)]) == 17
    text = output.read_text(encoding="utf-8")
    assert "sk-live" not in text and "sk-proj" not in text and "--token" not in text
    assert "exit status 17" in json.loads(text)["outcome"]["error"]

    runner = _load_runner(monkeypatch)

    def oserror(*a, **k):
        raise OSError("spawn failed: ANTHROPIC_API_KEY=sk-ant-secret123 token=ghp_abcdefghijklmnop1234")
    monkeypatch.setattr(runner.subprocess, "run", oserror)
    output2 = tmp_path / "receipt2.json"
    assert runner.main(["--work-dir", str(tmp_path / "work2"), "--out", str(output2)]) == 1
    text2 = output2.read_text(encoding="utf-8")
    assert "sk-ant" not in text2 and "ghp_" not in text2
    assert "<redacted>" in text2


@pytest.mark.parametrize("authorization", [
    "Authorization: Bearer opaque-random-value-42",
    "authorization: bearer another_opaque.credential~value",
    "AUTHORIZATION=Bearer opaque-random-value-42",
    "rejected headers {'Authorization': 'Bearer opaque-random-value-42'}",
    'rejected headers {"authorization": "bearer another_opaque.credential~value"}',
])
def test_failure_receipts_redact_arbitrary_bearer_credentials(tmp_path: Path, monkeypatch, authorization: str) -> None:
    runner = _load_runner(monkeypatch)
    monkeypatch.setattr(runner.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(OSError(authorization)))
    output = tmp_path / "receipt.json"
    assert runner.main(["--work-dir", str(tmp_path / "work"), "--out", str(output)]) == 1
    receipt = output.read_text(encoding="utf-8")
    assert "opaque-random-value-42" not in receipt
    assert "another_opaque.credential~value" not in receipt
    assert "<redacted>" in receipt
    error = json.loads(receipt)["outcome"]["error"].lower()  # the redactor keeps the header name's casing
    assert "authorization=<redacted>" in error and "bearer" not in error


def test_extracted_notebook_redactor_redacts_arbitrary_bearer_credentials() -> None:
    import ast
    import os
    import re

    notebook = Path(__file__).resolve().parents[1] / "notebooks" / "react_colab_free_eval.ipynb"
    source = "".join(json.loads(notebook.read_text(encoding="utf-8"))["cells"][6]["source"])
    tree = ast.parse(source)
    wanted = {"SECRET_ASSIGNMENT", "SECRET_VALUE"}
    nodes = [node for node in tree.body if isinstance(node, (ast.Assign, ast.FunctionDef)) and (
        (isinstance(node, ast.FunctionDef) and node.name == "redact_error") or
        (isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id in wanted for target in node.targets))
    )]
    namespace = {"re": re, "os": os, "subprocess": subprocess}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(notebook), "exec"), namespace)
    for error in (
        OSError("Authorization: Bearer notebook-opaque-token-73"),
        OSError("aUtHoRiZaTiOn: bEaReR other.notebook_token~91"),
        OSError("rejected headers {'Authorization': 'Bearer notebook-opaque-token-73'}"),
        OSError('rejected headers {"authorization": "bearer other.notebook_token~91"}'),
    ):
        result = namespace["redact_error"](error)
        assert "notebook-opaque-token-73" not in result
        assert "other.notebook_token~91" not in result
        assert "<redacted>" in result


def test_a_timed_out_subprocess_is_reported_by_timeout_only(tmp_path: Path, monkeypatch) -> None:
    runner = _load_runner(monkeypatch)
    secret_cmd = ["python", "-m", "x", "--token", "sk-live-abcdef1234567890"]

    def times_out(*a, **k):
        raise subprocess.TimeoutExpired(secret_cmd, 42, output=b"sk-live-abcdef1234567890")
    monkeypatch.setattr(runner.subprocess, "run", times_out)
    output = tmp_path / "receipt.json"
    assert runner.main(["--work-dir", str(tmp_path / "work"), "--out", str(output)]) != 0
    text = output.read_text(encoding="utf-8")
    assert "sk-live" not in text and "--token" not in text
    assert json.loads(text)["outcome"]["error"] == "subprocess timed out after 42s"

def test_receipt_output_inside_a_protected_repo_path_is_refused(tmp_path: Path, monkeypatch) -> None:
    runner = _load_runner(monkeypatch)
    fake_repo = tmp_path / "repo"  # a throwaway repo root: even a broken guard can never write into the real one
    (fake_repo / "notebooks").mkdir(parents=True)
    monkeypatch.setattr(runner, "__file__", str(fake_repo / "notebooks" / "run_m4_mock_benchmark.py"))
    target = fake_repo / "docs" / "assets" / "x.json"
    with pytest.raises(SystemExit, match="protected"):
        runner.main(["--work-dir", str(tmp_path / "work"), "--out", str(target)])
    assert not target.exists()


def test_a_stale_temp_file_from_an_interrupted_write_does_not_block_the_next_write(tmp_path: Path, monkeypatch) -> None:
    runner = _load_runner(monkeypatch)
    monkeypatch.setattr(runner.subprocess, "run", _fake_pipeline)
    output = tmp_path / "receipt.json"
    stale = tmp_path / f"receipt.json.{runner.os.getpid()}.tmp"
    stale.write_text("partial", encoding="utf-8")  # what a mid-write kill used to leave behind
    assert runner.main(["--work-dir", str(tmp_path / "work"), "--out", str(output)]) == 0
    assert json.loads(output.read_text(encoding="utf-8"))["outcome"]["status"] == "PASS_MOCK_PIPELINE"
    assert sorted(p.name for p in tmp_path.glob("receipt.json*")) == ["receipt.json", stale.name]


def test_total_wall_time_is_pipeline_plus_report_and_excludes_verification(tmp_path: Path, monkeypatch) -> None:
    runner = _load_runner(monkeypatch)

    def slow_pipeline(cmd, *a, **k):
        if "verify_offline_v1.py" in " ".join(map(str, cmd)):
            runner.time.sleep(0.05)
        return _fake_pipeline(cmd, *a, **k)
    monkeypatch.setattr(runner.subprocess, "run", slow_pipeline)
    output = tmp_path / "receipt.json"
    assert runner.main(["--work-dir", str(tmp_path / "work"), "--out", str(output), "--with-verify-v1"]) == 0
    timing = json.loads(output.read_text(encoding="utf-8"))["timing"]
    assert timing["verify_offline_v1_ms"] >= 50
    assert timing["total_wall_ms"] == round(timing["mock_pipeline_ms"] + timing["report_build_ms"], 2)


def test_eval_notebook_redacts_errors_and_uses_unique_temp_files() -> None:
    notebook = Path(__file__).resolve().parents[1] / "notebooks" / "react_colab_free_eval.ipynb"
    bench = "".join(json.loads(notebook.read_text(encoding="utf-8"))["cells"][6]["source"])
    assert "redact_error(error)" in bench and "str(error)[:500]" not in bench
    assert "tempfile.mkstemp" in bench
