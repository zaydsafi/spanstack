# Milestone 10 bounded-cache audit: studio log store ring cap.
from __future__ import annotations

from spanstack_studio.logs import LogStore


def test_log_store_bounded() -> None:
    store = LogStore(max_entries=10)
    for i in range(100):
        store.info("test", f"entry {i}")
    entries = store.query(limit=1000)
    assert len(entries) == 10
    assert entries[-1]["message"] == "entry 99"
    assert entries[0]["message"] == "entry 90"
