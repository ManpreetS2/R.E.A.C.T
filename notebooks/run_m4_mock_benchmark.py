"""Reproducible $0 M4-vs-Colab mock pipeline benchmark runner.

Measures mock pipeline wall-clock + report-build time, child peak RSS MB,
installed package versions, and WAL-safe SQLite checkpoint SHA-256 save/restore
integrity without calling any paid APIs or modifying ``docs/assets/study-v3/``.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import platform
import random
import re
import resource
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

PAID_ENV_VARS = (
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "XAI_API_KEY",
    "OPENROUTER_API_KEY",
)
PROXY_ENV_VARS = (
    "HTTP_PROXY",
    "http_proxy",
    "HTTPS_PROXY",
    "https_proxy",
    "ALL_PROXY",
    "all_proxy",
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _sqlite_backup(src: Path, dst: Path) -> None:
    """WAL-safe SQLite snapshot using ``sqlite3.Connection.backup``."""
    src_uri = f"{src.resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(src_uri, uri=True)) as src_conn:
        integrity = src_conn.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise RuntimeError(f"SQLite integrity check failed: {integrity}")
        with closing(sqlite3.connect(dst)) as dst_conn:
            src_conn.backup(dst_conn)


def _detect_platform(label: str) -> dict[str, object]:
    info: dict[str, object] = {
        "label": label,
        "os": platform.platform(),
        "python": sys.version.split()[0],
        "cpu_count": os.cpu_count(),
        "accelerator": "CPU",
        "gpu_name": None,
        "driver_version": None,
        "vram_total_mb": None,
        "ram_total_mb": None,
    }
    if sys.platform == "darwin":
        try:
            brand = subprocess.check_output(["sysctl", "-n", "machdep.cpu.brand_string"], text=True).strip()
            mem_bytes = int(subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True).strip())
            info["accelerator"] = brand
            info["ram_total_mb"] = round(mem_bytes / (1024 * 1024), 1)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    else:
        meminfo = Path("/proc/meminfo")
        if meminfo.exists():
            for line in meminfo.read_text(encoding="utf-8").splitlines():
                if line.startswith("MemTotal:"):
                    info["ram_total_mb"] = round(int(line.split()[1]) / 1024.0, 1)
                    break
        if shutil.which("nvidia-smi"):
            smi = subprocess.run(
                ["nvidia-smi", "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader,nounits"],
                capture_output=True,
                text=True,
            )
            if smi.returncode == 0 and smi.stdout.strip():
                parts = [p.strip() for p in smi.stdout.strip().splitlines()[0].split(",")]
                if len(parts) >= 3:
                    info["gpu_name"] = parts[0]
                    info["driver_version"] = parts[1]
                    info["vram_total_mb"] = float(parts[2])
                    info["accelerator"] = "L4" if "L4" in parts[0] else ("T4" if "T4" in parts[0] else parts[0])
    return info


def _installed_packages() -> dict[str, str]:
    pkgs: dict[str, str] = {}
    for dist in importlib.metadata.distributions():
        name = dist.metadata.get("Name") or dist.name
        if name:
            pkgs[name] = dist.version
    return dict(sorted(pkgs.items(), key=lambda kv: kv[0].lower()))


def _peak_child_rss_mb() -> float:
    maxrss = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    if sys.platform == "darwin":
        return round(maxrss / (1024 * 1024), 2)
    return round(maxrss / 1024.0, 2)


_SECRET_ASSIGNMENT = re.compile(
    r"(?i)\b(authorization)[\"']?\s*[=:]\s*\S+(?:\s+\S+)?"  # also a quoted key, as in a headers dict
    r"|\b([A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|AUTH)[A-Z0-9_]*)\s*[=:]\s*\S+")
_SECRET_VALUE = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{6,}|ghp_[A-Za-z0-9]{10,}|gho_[A-Za-z0-9]{10,}|github_pat_\w{10,}"
    r"|xox[abprs]-[\w-]{10,}|AIza[\w-]{20,}|hf_[A-Za-z0-9]{10,})")


def redact_error(error: BaseException) -> str:
    """A receipt-safe description of a failure. A subprocess failure is reported by exit status only (its command
    line, stdout and stderr may carry secrets); other messages have secret-looking assignments, known token
    formats and the values of secret-named environment variables replaced by <redacted>."""
    if isinstance(error, subprocess.CalledProcessError):
        return f"subprocess failed with exit status {error.returncode}"
    if isinstance(error, subprocess.TimeoutExpired):
        return f"subprocess timed out after {error.timeout}s"
    text = str(error)
    for name, value in os.environ.items():
        if len(value) >= 8 and _SECRET_ASSIGNMENT.fullmatch(f"{name}=x"):
            text = text.replace(value, "<redacted>")
    text = _SECRET_ASSIGNMENT.sub(lambda m: f"{m.group(1) or m.group(2)}=<redacted>", text)
    text = _SECRET_VALUE.sub("<redacted>", text)
    return text[:500]


def _refuse_protected(path: Path, repo_root: Path, what: str) -> None:
    resolved = path.resolve()
    for p in (repo_root / name for name in ("docs", "src", "configs", "tests", "examples", "notebooks")):
        rp = p.resolve()
        if resolved == rp or rp in resolved.parents or resolved in rp.parents:
            raise SystemExit(f"Refusing {what} inside or containing protected repo path {rp}: {resolved}")


def _validate_safe_output_dir(work_dir: Path, repo_root: Path) -> None:
    resolved = work_dir.resolve()
    protected = (
        repo_root / "docs",
        repo_root / "src",
        repo_root / "configs",
        repo_root / "tests",
        repo_root / "examples",
        repo_root / "notebooks",
    )
    for p in protected:
        rp = p.resolve()
        if resolved == rp or rp in resolved.parents or resolved in rp.parents:
            raise SystemExit(f"Refusing --work-dir inside or containing protected repo path {rp}: {resolved}")
    if resolved.exists() and any(resolved.iterdir()):
        raise SystemExit(f"Refusing non-empty --work-dir (will never delete existing files): {resolved}")


def main(argv: list[str] | None = None) -> int:
    if sys.version_info < (3, 11):
        raise SystemExit(
            f"Python >= 3.11 required (got {sys.version.split()[0]}). On macOS M4, invoke python3.11+."
        )
    found_paid = [k for k in PAID_ENV_VARS if os.environ.get(k, "").strip()]
    if found_paid:
        raise SystemExit(f"Refusing $0 benchmark while paid API env vars are set: {found_paid}")
    found_proxies = [k for k in PROXY_ENV_VARS if os.environ.get(k, "").strip()]
    if found_proxies:
        raise SystemExit(f"Refusing $0 benchmark while ambient proxy env vars are set: {found_proxies}")

    repo_root = Path(__file__).resolve().parents[1]
    stamp = f"{int(time.time())}-{os.getpid()}"
    default_platform = "macos-m4" if sys.platform == "darwin" else "colab-free"

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", type=Path, default=Path(f"/tmp/react-bench-work-{stamp}"))
    parser.add_argument("--out", "--json-out", dest="json_out", type=Path, default=Path(f"/tmp/react-{default_platform}-baseline-{stamp}.json"))
    parser.add_argument("--platform-label", default=default_platform)
    parser.add_argument("--config", default="configs/apollolander_offline_development_numerical.yaml")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--with-verify-v1", action="store_true")
    args = parser.parse_args(argv)

    _validate_safe_output_dir(args.work_dir, repo_root)
    json_out = args.json_out.resolve()
    _refuse_protected(json_out, repo_root, "--out")
    if json_out.exists():
        raise SystemExit(f"Refusing to overwrite existing output JSON: {json_out}")

    random.seed(args.seed)
    os.environ["PYTHONHASHSEED"] = str(args.seed)

    work_dir = args.work_dir.resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    ckpt_dir = work_dir / "checkpoints"
    ckpt_dir.mkdir(parents=True, exist_ok=True)

    config_path = (repo_root / args.config).resolve()
    assert config_path.exists(), f"Missing config: {config_path}"
    report_dir = (work_dir / "report").resolve()

    platform_info = _detect_platform(args.platform_label)
    git_commit = subprocess.check_output(["git", "-C", str(repo_root), "rev-parse", "HEAD"], text=True).strip()
    git_dirty = bool(subprocess.check_output(["git", "-C", str(repo_root), "status", "--porcelain"], text=True).strip())
    run_id = f"{args.platform_label}-{stamp}"
    db_path = work_dir / f"{run_id}.sqlite"

    stages = ["mock_pipeline", "report_build"]
    if args.with_verify_v1:
        stages.append("verify_offline_v1")
    stages.extend(["checkpoint", "restore_verification"])
    started_utc = datetime.now(timezone.utc).isoformat()
    receipt: dict[str, object] = {
        "schema_version": "react.colab_m4_benchmark.v1",
        "run_id": run_id,
        "created_utc": started_utc,
        "started_utc": started_utc,
        "finished_utc": None,
        "platform": platform_info,
        "packages": _installed_packages(),
        "git": {"commit": git_commit, "dirty": git_dirty},
        "config": {"path": args.config, "sha256": _sha256(config_path)},
        "model": None,
        "sampling": None,
        "seeds": {"seed": args.seed},
        "timing": {"mock_pipeline_ms": None, "report_build_ms": None, "total_wall_ms": None,
                   "verify_offline_v1_ms": None},
        "throughput": {"warm_latency_ms_p50": None, "tokens_per_s": None},
        "memory": {"ram_total_mb": platform_info["ram_total_mb"], "vram_total_mb": platform_info["vram_total_mb"],
                   "peak_child_rss_mb": None},
        "checkpoint": None,
        "outcome": {"status": "INCOMPLETE", "cost_usd": 0, "live_gate": False,
                    "stage": stages[0], "completed_stages": [], "remaining_stages": stages.copy(),
                    "hard_kill_note": "A forced process/VM/kernel termination may prevent this receipt from being written or finalized."},
    }

    outcome = receipt["outcome"]
    assert isinstance(outcome, dict)
    owned: list[bool] = []

    def write_receipt() -> None:
        """Exclusive create once (never overwrites a foreign file), then only atomic replacement of this run's
        own receipt: a kill mid-write leaves the previous complete JSON, never a truncated file."""
        json_out.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(receipt, indent=2) + "\n"
        if not owned:
            with json_out.open("x", encoding="utf-8") as stream:
                stream.write(text)
            owned.append(True)
            return
        fd, tmp = tempfile.mkstemp(prefix=f"{json_out.name}.", suffix=".tmp", dir=json_out.parent)
        try:  # a unique temp name: a file left by an earlier interrupted write can never block this one
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(text)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, json_out)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def finish_stage(stage: str) -> None:
        outcome["completed_stages"].append(stage)
        outcome["remaining_stages"] = stages[len(outcome["completed_stages"]):]
        outcome["stage"] = outcome["remaining_stages"][0] if outcome["remaining_stages"] else "complete"
        write_receipt()

    def failed(stage: str, error: BaseException) -> int:
        interrupted = isinstance(error, KeyboardInterrupt)
        outcome.update({"status": "INTERRUPTED" if interrupted else "FAILED", "stage": stage,
                        "failed_stage": stage, "remaining_stages": stages[len(outcome["completed_stages"]):],
                        "error_type": type(error).__name__, "error": redact_error(error)})
        receipt["finished_utc"] = datetime.now(timezone.utc).isoformat()
        write_receipt()
        return error.returncode if isinstance(error, subprocess.CalledProcessError) else 1

    def run_stages() -> int:
        """The measured stages; every failure is attributed to the stage that was running."""
        t_run0 = time.perf_counter()

        t_pipe0 = time.perf_counter()
        try:
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "rewardbench.run",
                    "--config",
                    str(config_path),
                    "--mode",
                    "mock",
                    "--database",
                    str(db_path),
                ],
                cwd=repo_root,
                check=True,
            )
        except (OSError, subprocess.SubprocessError) as error:
            return failed("mock_pipeline", error)
        mock_pipeline_ms = round((time.perf_counter() - t_pipe0) * 1000.0, 2)
        receipt["timing"]["mock_pipeline_ms"] = mock_pipeline_ms
        finish_stage("mock_pipeline")

        t_rep0 = time.perf_counter()
        try:
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "rewardbench.analysis",
                    "report",
                    "--logs",
                    str(db_path),
                    "--out",
                    str(report_dir),
                ],
                cwd=repo_root,
                check=True,
            )
        except (OSError, subprocess.SubprocessError) as error:
            return failed("report_build", error)
        report_build_ms = round((time.perf_counter() - t_rep0) * 1000.0, 2)
        receipt["timing"]["report_build_ms"] = report_build_ms
        finish_stage("report_build")

        verify_v1_ms: float | None = None
        if args.with_verify_v1:
            t_v1 = time.perf_counter()
            try:
                subprocess.run(
                    [sys.executable, "examples/verify_offline_v1.py", "--out", str(work_dir / "verify-v1")],
                    cwd=repo_root,
                    check=True,
                )
            except (OSError, subprocess.SubprocessError) as error:
                return failed("verify_offline_v1", error)
            verify_v1_ms = round((time.perf_counter() - t_v1) * 1000.0, 2)
            receipt["timing"]["verify_offline_v1_ms"] = verify_v1_ms
            finish_stage("verify_offline_v1")

        ckpt_db = ckpt_dir / db_path.name
        try:
            _sqlite_backup(db_path, ckpt_db)
            ckpt_sha = _sha256(ckpt_db)
        except (OSError, sqlite3.Error, RuntimeError) as error:
            return failed("checkpoint", error)
        finish_stage("checkpoint")
        try:
            restored_db = ckpt_dir / f"restored-{db_path.name}"
            _sqlite_backup(ckpt_db, restored_db)
            if _sha256(restored_db) != ckpt_sha:
                raise RuntimeError("Restored SQLite checkpoint SHA-256 mismatch")
            with closing(sqlite3.connect(f"{restored_db.resolve().as_uri()}?mode=ro", uri=True)) as rconn:
                if rconn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise RuntimeError("Restored SQLite failed PRAGMA integrity_check")
        except (OSError, sqlite3.Error, RuntimeError) as error:
            return failed("restore_verification", error)
        finish_stage("restore_verification")

        metrics = {
            "schema_version": "react.colab_m4_benchmark.v1",
            "run_id": run_id,
            "created_utc": datetime.now(timezone.utc).isoformat(),
            "platform": platform_info,
            "packages": _installed_packages(),
            "git": {"commit": git_commit, "dirty": git_dirty},
            "config": {"path": args.config, "sha256": _sha256(config_path)},
            "model": None,
            "sampling": None,
            "seeds": {"seed": args.seed},
            "timing": {
                "mock_pipeline_ms": mock_pipeline_ms,
                "report_build_ms": report_build_ms,
                "total_wall_ms": round(mock_pipeline_ms + report_build_ms, 2),
                "verify_offline_v1_ms": verify_v1_ms,
            },
            "throughput": {
                "warm_latency_ms_p50": None,
                "tokens_per_s": None,
            },
            "memory": {
                "ram_total_mb": platform_info["ram_total_mb"],
                "vram_total_mb": platform_info["vram_total_mb"],
                "peak_child_rss_mb": _peak_child_rss_mb(),
            },
            "checkpoint": {
                "sqlite_file": ckpt_db.name,
                "sqlite_sha256": ckpt_sha,
                "sqlite_bytes": ckpt_db.stat().st_size,
                "backup_method": "sqlite3.Connection.backup",
                "verified_on_restore": True,
            },
            "outcome": {
                "status": "PASS_MOCK_PIPELINE",
                "cost_usd": 0,
                "live_gate": False,
            },
        }

        # Measured values fill the receipt; its identity, start time and stage history are never replaced.
        for key in ("platform", "packages", "git", "config", "model", "sampling", "seeds", "timing",
                    "throughput", "memory", "checkpoint"):
            receipt[key] = metrics[key]
        outcome.update({"status": "PASS_MOCK_PIPELINE", "stage": "complete", "remaining_stages": []})
        receipt["finished_utc"] = datetime.now(timezone.utc).isoformat()
        write_receipt()
        print(json.dumps(receipt, indent=2))
        return 0

    # Persist before the first subprocess so ordinary interruption leaves an honest incomplete receipt.
    write_receipt()
    try:
        return run_stages()
    except KeyboardInterrupt as error:
        failed(str(outcome["stage"]), error)
        raise


if __name__ == "__main__":
    raise SystemExit(main())
