"""The LunarLander example scripts must run with video recording switched off."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

pytest.importorskip("gymnasium")
pytest.importorskip("Box2D")

EXAMPLES = Path(__file__).resolve().parents[2] / "examples" / "lunarlander"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"_example_{name}", EXAMPLES / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_development_validation_runs_without_video(tmp_path, monkeypatch):
    script = _load("run_development_validation")
    monkeypatch.setattr(script, "ADDITIONAL_COUNT", 1)  # one seed is enough to exercise the script
    monkeypatch.setattr(sys, "argv", ["run_development_validation.py", "--no-video", "--output", str(tmp_path)])

    script.main()

    document = json.loads((tmp_path / "development_validation.json").read_text(encoding="utf-8"))
    assert document["held_out_seeds_used"] is False
    assert [row["name"] for row in document["demonstrations"]] == ["random_crash", "weak_failure", "revised_behavior"]
    assert not list(tmp_path.rglob("*.mp4"))
