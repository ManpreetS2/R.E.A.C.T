"""TEMPORARY branch only: run the in-memory flag check on each CI system. The flag constant stays False."""
import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.skipif(os.environ.get("REACT_MEASURING") == "1", reason="already measuring")
def test_measure():
    root = Path(__file__).resolve().parents[2]
    done = subprocess.run([sys.executable, str(root / "scripts" / "check_live_flag_tests.py")], capture_output=True, text=True,
                          env={**os.environ, "REACT_MEASURING": "1"}, cwd=root)
    print(done.stdout[-6000:], done.stderr[-2000:])
    assert done.returncode == 0
