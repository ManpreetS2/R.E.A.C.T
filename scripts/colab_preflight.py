"""Zero-cost environment preflight and M4/Colab benchmark comparison helpers.

This utility only inspects the host and compares existing JSON reports. It never
downloads or starts a model. Mock-pipeline timings are kept separate from any
future local-inference measurements.
"""

from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import importlib.metadata
import json
import math
import os
import platform
import shutil
import sqlite3
import subprocess
import sys
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable

PAID_API_ENV_VARS = (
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
EXTRA_DISTRIBUTIONS = {
    "dev": ("pytest",),
    "analysis": ("numpy", "scipy", "matplotlib"),
    "environments": ("gymnasium", "numpy", "imageio", "imageio-ffmpeg"),
    "blindplay": ("playwright", "Pillow"),
}
MOCK_REQUIRED_EXTRAS = ("dev", "analysis", "environments")
_METRIC_PATHS = {
    "mock_pipeline_ms": ("timing", "mock_pipeline_ms"),
    "report_build_ms": ("timing", "report_build_ms"),
    "peak_child_rss_mb": ("memory", "peak_child_rss_mb"),
    "tokens_per_s": ("throughput", "tokens_per_s"),
    "warm_latency_ms_p50": ("throughput", "warm_latency_ms_p50"),
}
_MODEL_IDENTITY_FIELDS = ("hf_repo", "hf_revision", "weights_sha256", "quantization")


def _distribution_versions() -> dict[str, str]:
    """Return installed versions for distributions referenced by the optional extras."""
    names = sorted({name for group in EXTRA_DISTRIBUTIONS.values() for name in group})
    installed: dict[str, str] = {}
    for name in names:
        try:
            installed[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            continue
    return installed


def _hardware_report(
    *,
    environ: Mapping[str, str] | None = None,
    system: str | None = None,
    machine: str | None = None,
    which: Callable[[str], str | None] = shutil.which,
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    content_dir: Path = Path("/content"),
) -> dict[str, Any]:
    env = os.environ if environ is None else environ
    system = platform.system() if system is None else system
    machine = platform.machine() if machine is None else machine
    report: dict[str, Any] = {
        "system": system,
        "machine": machine,
        "environment": "other",
        "accelerator": "CPU",
        "gpu_name": None,
        "driver_version": None,
        "vram_total_mb": None,
        "ram_total_mb": None,
    }
    is_colab = bool(env.get("COLAB_RELEASE_TAG") or env.get("COLAB_GPU") or content_dir.is_dir())
    if system == "Darwin" and machine.lower() in {"arm64", "aarch64"}:
        report["environment"] = "m4"
        report["accelerator"] = "Apple Silicon (arm64)"
        try:
            result = run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True,
                         text=True, timeout=5, check=False)
            chip = result.stdout.strip()
            if result.returncode == 0 and chip:
                report["accelerator"] = chip
                report["environment"] = "m4" if "M4" in chip.upper() else "apple-silicon"
            memory = run(["sysctl", "-n", "hw.memsize"], capture_output=True,
                         text=True, timeout=5, check=False)
            if memory.returncode == 0:
                report["ram_total_mb"] = round(int(memory.stdout.strip()) / (1024 * 1024), 1)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        return report

    if system == "Linux":
        report["environment"] = "colab-free" if is_colab else "linux"
        meminfo = Path("/proc/meminfo")
        try:
            for line in meminfo.read_text(encoding="utf-8").splitlines():
                if line.startswith("MemTotal:"):
                    report["ram_total_mb"] = round(int(line.split()[1]) / 1024.0, 1)
                    break
        except OSError:
            pass
        smi = which("nvidia-smi")
        if not smi:
            return report
        try:
            result = run(
                [smi, "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=5, check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return report
        if result.returncode == 0 and result.stdout.strip():
            fields = [field.strip() for field in result.stdout.strip().splitlines()[0].split(",")]
            if len(fields) >= 3:
                report["gpu_name"] = fields[0]
                report["driver_version"] = fields[1]
                try:
                    report["vram_total_mb"] = float(fields[2])
                except ValueError:
                    pass
                report["accelerator"] = "L4" if "L4" in fields[0].upper() else (
                    "T4" if "T4" in fields[0].upper() else fields[0]
                )
        return report

    return report


def _code_gates() -> dict[str, Any]:
    """Read repository gates; failure to import is represented as unknown and fails closed."""
    source_root = Path(__file__).resolve().parents[1] / "src"
    if str(source_root) not in sys.path:
        sys.path.insert(0, str(source_root))
    try:
        from rewardbench.blindplay import local_transport, model_gateway
    except Exception as exc:  # noqa: BLE001 - a missing/broken gate must never be called safe
        return {"status": "unknown", "error": type(exc).__name__, "safe": False}
    values = {
        "live_calls_permitted": model_gateway.LIVE_CALLS_PERMITTED,
        "local_vlm_permitted": local_transport.LOCAL_VLM_PERMITTED,
    }
    return {"status": "closed" if all(value is False for value in values.values()) else "open",
            "safe": all(value is False for value in values.values()), **values}


def collect_preflight(
    *,
    environ: Mapping[str, str] | None = None,
    python_version: tuple[int, int, int] | None = None,
    hardware: Mapping[str, Any] | None = None,
    installed: Mapping[str, str] | None = None,
    gates: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Collect environment, hardware, dependencies and $0 safety checks without running inference."""
    env = os.environ if environ is None else environ
    version = sys.version_info[:3] if python_version is None else python_version
    hw = dict(_hardware_report(environ=env) if hardware is None else hardware)
    packages = dict(_distribution_versions() if installed is None else installed)
    gate_report = dict(_code_gates() if gates is None else gates)
    extra_report = {
        extra: {name: packages.get(name) for name in distributions}
        for extra, distributions in EXTRA_DISTRIBUTIONS.items()
    }
    missing_mock = sorted({
        package for extra in MOCK_REQUIRED_EXTRAS
        for package, version_value in extra_report[extra].items()
        if version_value is None
    })
    api_keys = sorted(name for name in PAID_API_ENV_VARS if env.get(name, "").strip())
    proxies = sorted(name for name in PROXY_ENV_VARS if env.get(name, "").strip())
    checks = {
        "python_at_least_3_11": version >= (3, 11),
        "mock_extras_installed": not missing_mock,
        "no_paid_api_keys": not api_keys,
        "no_ambient_proxy": not proxies,
        "model_gates_closed": gate_report.get("safe") is True,
    }
    return {
        "schema_version": "react.colab_preflight.v1",
        "python": ".".join(str(part) for part in version),
        "hardware": hw,
        "installed_extras": extra_report,
        "missing_mock_dependencies": missing_mock,
        "safety": {
            "paid_api_keys_present": api_keys,
            "proxy_variables_present": proxies,
            "model_gates": gate_report,
            "inference_started": False,
            "cost_usd": 0,
        },
        "checks": checks,
        "ready_for_mock_benchmark": all(checks.values()),
        "local_inference_authorized": False,
    }


def _sqlite_integrity(path: Path) -> None:
    uri = f"{path.resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        result = conn.execute("PRAGMA integrity_check").fetchone()
    if not result or result[0] != "ok":
        raise ValueError(f"SQLite integrity check failed for {path}: {result[0] if result else 'no result'}")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def checkpoint_sqlite(source: str | Path, destination: str | Path) -> dict[str, Any]:
    """Create a new WAL-safe SQLite checkpoint, verify its integrity, and return its SHA-256."""
    source_path = Path(source).resolve()
    destination_path = Path(destination).resolve()
    if source_path == destination_path:
        raise ValueError("checkpoint destination must differ from source")
    if not source_path.is_file():
        raise FileNotFoundError(source_path)
    if destination_path.exists():
        raise FileExistsError(destination_path)
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    created_destination = False
    try:
        # Exclusive creation ensures cleanup below can only remove a file created by this call.
        with destination_path.open("xb"):
            created_destination = True
        source_uri = f"{source_path.as_uri()}?mode=ro"
        with closing(sqlite3.connect(source_uri, uri=True)) as source_conn:
            source_integrity = source_conn.execute("PRAGMA integrity_check").fetchone()
            if not source_integrity or source_integrity[0] != "ok":
                raise ValueError(
                    f"source SQLite integrity check failed: {source_integrity[0] if source_integrity else 'no result'}"
                )
            with closing(sqlite3.connect(destination_path)) as destination_conn:
                source_conn.backup(destination_conn)
                destination_integrity = destination_conn.execute("PRAGMA integrity_check").fetchone()
                if not destination_integrity or destination_integrity[0] != "ok":
                    raise ValueError("checkpoint SQLite integrity check failed")
        digest = _sha256_file(destination_path)
        if not verify_checkpoint(destination_path, digest):
            raise ValueError("checkpoint SHA-256 failed immediate verification")
        return {
            "path": str(destination_path),
            "sha256": digest,
            "bytes": destination_path.stat().st_size,
            "backup_method": "sqlite3.Connection.backup",
            "verified": True,
            "source_access": "read_only",
            "wal_note": (
                "Checkpoint is a self-contained SQLite backup. The source was opened read-only; "
                "SQLite may still use or update its WAL/SHM sidecars when reading a WAL database, "
                "so this does not guarantee byte-for-byte sidecar immutability or an atomic copy "
                "of database plus sidecars."
            ),
        }
    except BaseException:
        if created_destination:
            destination_path.unlink(missing_ok=True)
        raise


def verify_checkpoint(path: str | Path, expected_sha256: str) -> bool:
    """Verify a checkpoint's SQLite integrity and exact SHA-256 digest."""
    checkpoint = Path(path)
    if not checkpoint.is_file():
        raise FileNotFoundError(checkpoint)
    if len(expected_sha256) != 64 or any(char not in "0123456789abcdef" for char in expected_sha256):
        raise ValueError("expected_sha256 must be a lowercase 64-character SHA-256 digest")
    _sqlite_integrity(checkpoint)
    return _sha256_file(checkpoint) == expected_sha256


def _load_record(record: Mapping[str, Any] | str | Path) -> dict[str, Any]:
    if isinstance(record, Mapping):
        return dict(record)
    with Path(record).open("r", encoding="utf-8") as stream:
        value = json.load(stream)
    if not isinstance(value, dict):
        raise ValueError("benchmark JSON root must be an object")
    return value


def _contains_study_v3(value: Any) -> bool:
    """Find a study-v3 marker in any nested record value, case-insensitively."""
    if isinstance(value, str):
        return "study-v3" in value.casefold()
    if isinstance(value, Mapping):
        return any(_contains_study_v3(child) for child in value.values())
    if isinstance(value, (list, tuple)):
        return any(_contains_study_v3(child) for child in value)
    return False


def _zero_cost_record(record: Mapping[str, Any], *, label: str) -> None:
    outcome = record.get("outcome")
    if not isinstance(outcome, Mapping) or "cost_usd" not in outcome or "live_gate" not in outcome:
        raise ValueError(f"{label} record must include outcome.cost_usd and outcome.live_gate")
    cost = outcome["cost_usd"]
    if isinstance(cost, bool):
        raise ValueError(f"{label} cost_usd must be numeric zero")
    try:
        parsed_cost = Decimal(str(cost))
    except (InvalidOperation, ValueError):
        raise ValueError(f"{label} cost_usd must be numeric zero") from None
    if not parsed_cost.is_finite() or parsed_cost != 0:
        raise ValueError(f"{label} run is not $0 (cost_usd={cost!r})")
    if outcome["live_gate"] is not False:
        raise ValueError(f"{label} run must have outcome.live_gate=false")
    # Failed, interrupted and incomplete runs write receipts in the same schema; their partial timings are
    # evidence of the failure, never comparable measurements.
    if outcome.get("status") != "PASS_MOCK_PIPELINE":
        raise ValueError(f"{label} run did not finish (outcome.status={outcome.get('status')!r}); "
                         "only PASS_MOCK_PIPELINE receipts can be compared")


def _nested(record: Mapping[str, Any], keys: tuple[str, ...]) -> Any:
    value: Any = record
    for key in keys:
        if not isinstance(value, Mapping):
            return None
        value = value.get(key)
    return value


def _number_or_none(value: Any, *, label: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise ValueError(f"{label} must be a finite number or null")
    return float(value)


def _same_model_identity(m4: Mapping[str, Any], colab: Mapping[str, Any]) -> bool | None:
    left = m4.get("model")
    right = colab.get("model")
    if left is None and right is None:
        return None
    if not isinstance(left, Mapping) or not isinstance(right, Mapping):
        return False
    return all(left.get(field) is not None and left.get(field) == right.get(field)
               for field in _MODEL_IDENTITY_FIELDS)


def _require_paired_baselines(m4: Mapping[str, Any], colab: Mapping[str, Any]) -> dict[str, Any]:
    """Refuse infrastructure comparisons unless code, config and seed are paired exactly."""
    left_git, right_git = m4.get("git"), colab.get("git")
    left_config, right_config = m4.get("config"), colab.get("config")
    left_seeds, right_seeds = m4.get("seeds"), colab.get("seeds")
    if not all(isinstance(item, Mapping) for item in (left_git, right_git, left_config, right_config,
                                                       left_seeds, right_seeds)):
        raise ValueError("both runs need git, config and seeds metadata for a paired comparison")
    if left_git.get("dirty") is not False or right_git.get("dirty") is not False:
        raise ValueError("paired comparisons require clean M4 and Colab worktrees")
    commits_match = bool(left_git.get("commit")) and left_git.get("commit") == right_git.get("commit")
    configs_match = bool(left_config.get("sha256")) and left_config.get("sha256") == right_config.get("sha256")
    seeds_match = left_seeds.get("seed") is not None and left_seeds.get("seed") == right_seeds.get("seed")
    if not commits_match or not configs_match or not seeds_match:
        raise ValueError("M4 and Colab runs must use the same clean commit, config SHA-256 and seed")
    return {"same_clean_commit": True, "same_config_sha256": True, "same_seed": True}


def compare_runs(
    m4_json: Mapping[str, Any] | str | Path,
    colab_json: Mapping[str, Any] | str | Path,
) -> dict[str, Any]:
    """Compare $0 M4 and Colab metrics without presenting mock timings as model performance."""
    m4 = _load_record(m4_json)
    colab = _load_record(colab_json)
    if _contains_study_v3(m4) or _contains_study_v3(colab):
        raise ValueError("study-v3 records are excluded from this M4-vs-Colab comparison")
    _zero_cost_record(m4, label="M4")
    _zero_cost_record(colab, label="Colab")
    paired_baseline = _require_paired_baselines(m4, colab)
    model_match = _same_model_identity(m4, colab)
    comparisons: dict[str, Any] = {}
    for metric, path in _METRIC_PATHS.items():
        left = _number_or_none(_nested(m4, path), label=f"M4 {metric}")
        right = _number_or_none(_nested(colab, path), label=f"Colab {metric}")
        is_inference_metric = metric in {"tokens_per_s", "warm_latency_ms_p50"}
        comparable = left is not None and right is not None
        if is_inference_metric and model_match is not True:
            comparable = False
        delta = right - left if comparable else None
        percent = (delta / left * 100.0) if comparable and left != 0 else None
        comparisons[metric] = {
            "m4": left,
            "colab": right,
            "colab_minus_m4": delta,
            "percent_change_from_m4": percent,
            "status": "comparable" if comparable else "unavailable_or_model_mismatch" if is_inference_metric else "unavailable",
            "kind": "local_model_inference" if is_inference_metric else "mock_pipeline_or_report",
        }
    return {
        "schema_version": "react.m4_colab_comparison.v1",
        "runs": {
            "m4": {"run_id": m4.get("run_id"), "git": m4.get("git"), "platform": m4.get("platform")},
            "colab": {"run_id": colab.get("run_id"), "git": colab.get("git"), "platform": colab.get("platform")},
        },
        "paired_baseline": paired_baseline,
        "model_identity_match": model_match,
        "metrics": comparisons,
        "cost_usd": 0,
        "live_gate": False,
        "interpretation": "Mock pipeline and report timings are infrastructure measurements, not model performance.",
    }


def _write_json(path: str | Path | None, value: Mapping[str, Any]) -> None:
    text = json.dumps(value, indent=2, sort_keys=True) + "\n"
    if path is None:
        print(text, end="")
        return
    target = Path(path)
    if target.exists():
        raise FileExistsError(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    print(text, end="")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    preflight = commands.add_parser("check", help="inspect Python, hardware, extras and $0 safety")
    preflight.add_argument("--json-out", type=Path)
    compare = commands.add_parser("compare", help="compare two existing $0 benchmark JSON files")
    compare.add_argument("--m4", type=Path, required=True)
    compare.add_argument("--colab", type=Path, required=True)
    compare.add_argument("--json-out", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            report = collect_preflight()
            _write_json(args.json_out, report)
            return 0 if report["ready_for_mock_benchmark"] else 1
        result = compare_runs(args.m4, args.colab)
        _write_json(args.json_out, result)
        return 0
    except (OSError, ValueError, sqlite3.Error) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
