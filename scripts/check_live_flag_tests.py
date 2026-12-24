"""Which blind-play tests fail when ``LIVE_CALLS_PERMITTED`` is True? **Sends nothing, needs no key, changes no file.**

    python scripts/check_live_flag_tests.py

Opens the flag in this process's memory only, blocks every connection that leaves this computer, runs ``tests/blindplay`` and
compares the failures with ``live_flag_failures.json``. It prints ``OK`` only if exactly the listed tests failed. On Windows and
macOS the sandbox and browser are required, so a missing one cannot hide a failure as a skip. Takes 10 to 30 minutes.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIST = Path(__file__).with_name("live_flag_failures.json")
LOCAL = ("127.0.0.1", "localhost", "::1")


def _block_the_network() -> None:
    for name in ("connect", "connect_ex"):
        real = getattr(socket.socket, name)

        def guarded(self, address, _real=real):
            if isinstance(address, tuple) and address[0] not in LOCAL:
                raise RuntimeError(f"blocked: a test tried to reach {address[0]}")
            return _real(self, address)

        setattr(socket.socket, name, guarded)


class _Failures:
    def __init__(self) -> None:
        self.names: set[str] = set()

    def _add(self, report) -> None:
        if report.failed:
            path, _, test = report.nodeid.partition("::")
            self.names.add("::".join(filter(None, (Path(path).name, test.split("[")[0]))))

    pytest_runtest_logreport = pytest_collectreport = _add


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--tests", type=Path, default=ROOT / "tests" / "blindplay")
    parser.add_argument("--list", type=Path, default=LIST)
    args = parser.parse_args(argv)
    sandboxed = sys.platform in ("win32", "darwin")
    if sandboxed:
        os.environ.update(REACT_REQUIRE_ISOLATION="1", REACT_REQUIRE_BROWSER="1")
    import pytest
    sys.path.insert(0, str(ROOT / "src"))
    from rewardbench.blindplay import model_gateway

    listed = json.loads(args.list.read_text(encoding="utf-8"))
    expected = set(listed["every_system"])
    if sandboxed:
        expected |= set(listed["windows_and_macos"])
    if sys.platform == "win32":
        expected |= set(listed["windows_only"])
    model_gateway.LIVE_CALLS_PERMITTED = True
    _block_the_network()
    seen = _Failures()
    code = pytest.main(["-q", "--tb=no", "-p", "no:cacheprovider", str(args.tests)], plugins=[seen])
    problems = [f"NOT LISTED: {name}" for name in sorted(seen.names - expected)]
    problems += [f"DID NOT FAIL: {name}" for name in sorted(expected - seen.names)]
    if code not in (0, 1) and not problems:
        problems = [f"pytest did not finish normally (exit code {int(code)})"]
    print("\n" + "\n".join(problems))
    print("STOP: the failures are not exactly the listed ones. Do not create a key." if problems
          else f"OK: exactly the {len(expected)} listed tests failed.")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
