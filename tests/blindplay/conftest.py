"""Shared safety net: no test may read or write the owner's real note about the live spending ledger."""
from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def private_home_note(tmp_path_factory, monkeypatch):
    from rewardbench.blindplay import live_transport

    note = tmp_path_factory.mktemp("owner-home") / ".react-live-ledger.json"
    monkeypatch.setattr(live_transport, "_home_note", lambda: note, raising=False)
    return note
