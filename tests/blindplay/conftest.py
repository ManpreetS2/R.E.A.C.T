"""Shared safety net: no test may read or write the owner's real note about the live spending ledger. The live gate runs only
on Windows, so its other tests see Windows on every system; ``test_live_transport.py`` tests the refusal itself."""
from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def private_home_note(tmp_path_factory, monkeypatch):
    from rewardbench.blindplay import live_transport

    note = tmp_path_factory.mktemp("owner-home") / ".react-live-ledger.json"
    monkeypatch.setattr(live_transport, "_home_note", lambda: note, raising=False)
    return note


@pytest.fixture(autouse=True)
def gate_sees_windows(monkeypatch):
    from rewardbench.blindplay import live_transport

    monkeypatch.setattr(live_transport, "_platform", lambda: "win32", raising=False)
