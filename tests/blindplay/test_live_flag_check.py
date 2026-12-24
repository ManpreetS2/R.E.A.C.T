"""The check that only the listed tests fail when the live flag is open. Uses tiny sample tests, never the network."""
from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "check_live_flag_tests.py"
SAMPLE = """import socket
import pytest
from rewardbench.blindplay import model_gateway

def test_closed(): assert model_gateway.LIVE_CALLS_PERMITTED is False
@pytest.mark.parametrize("n", [1, 2])
def test_open(n): assert model_gateway.LIVE_CALLS_PERMITTED is True
def test_offline():
    for connect in (socket.socket().connect, socket.socket().connect_ex):
        with pytest.raises(RuntimeError, match="blocked"):
            connect(("192.0.2.1", 443))
"""


def _run(tmp_path, listed, sample=SAMPLE):
    (tmp_path / "test_sample.py").write_text(sample, encoding="utf-8")
    (tmp_path / "list.json").write_text(json.dumps({"every_system": listed, "windows_and_macos": [], "windows_only": []}), encoding="utf-8")
    return subprocess.run([sys.executable, str(SCRIPT), "--tests", str(tmp_path), "--list", str(tmp_path / "list.json")],
                          capture_output=True, text=True, timeout=120, cwd=tmp_path)


def test_only_listed_failures_are_ok(tmp_path):
    done = _run(tmp_path, ["test_sample.py::test_closed"])
    assert done.returncode == 0 and "OK" in done.stdout, done.stdout + done.stderr


@pytest.mark.parametrize("listed,sample,why", [
    ([], SAMPLE, "NOT LISTED: test_sample.py::test_closed"),
    (["test_sample.py::test_closed", "test_sample.py::test_open"], SAMPLE, "DID NOT FAIL: test_sample.py::test_open"),
    (["test_sample.py::test_closed"], "import nothing_like_this", "NOT LISTED: test_sample.py"),
])
def test_anything_else_stops_the_attempt(tmp_path, listed, sample, why):
    done = _run(tmp_path, listed, sample)
    assert done.returncode == 1 and why in done.stdout and "STOP" in done.stdout, done.stdout + done.stderr


def test_the_committed_list_names_real_tests():
    spec = importlib.util.spec_from_file_location("check_live_flag_tests", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    lists = json.loads(module.LIST.read_text(encoding="utf-8"))
    names = lists["every_system"] + lists["windows_and_macos"] + lists["windows_only"]
    assert len(names) == len(set(names)) > 0
    for name in names:
        file, test = name.split("::")
        assert re.search(rf"^def {test}\(", (ROOT / "tests" / "blindplay" / file).read_text(encoding="utf-8"), re.M), name
