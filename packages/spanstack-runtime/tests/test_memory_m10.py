# Milestone 10 memory utilities + bounded-cache audit checks that live
# in packages without their own cap tests (route cache, studio logs are
# covered here via their public behaviour where importable, else in
# their own packages).
from __future__ import annotations

import tracemalloc

import pytest
from spanstack_runtime.memory import (
    LeakCheck,
    MemoryGrowthError,
    assert_no_growth,
    deep_sizeof,
    format_bytes,
    memory_report,
    peak_rss_bytes,
    rss_bytes,
    take_snapshot,
)


def test_format_bytes() -> None:
    assert format_bytes(0) == "0 B"
    assert format_bytes(512) == "512 B"
    assert format_bytes(1536) == "1.5 KiB"
    assert format_bytes(5 * 1024 * 1024) == "5.0 MiB"


def test_rss_readers() -> None:
    rss = rss_bytes()
    assert rss is None or rss > 0
    peak = peak_rss_bytes()
    assert peak is None or peak > 0
    assert rss_bytes(pid=999_999_999) is None


def test_deep_sizeof_containers_and_cycles() -> None:
    small = deep_sizeof({"a": [1, 2, 3]})
    big = deep_sizeof({"a": list(range(10_000))})
    assert big > small > 0
    cyclic: dict[str, object] = {}
    cyclic["self"] = cyclic
    assert deep_sizeof(cyclic) > 0  # terminates

    class Slotted:
        __slots__ = ("payload",)

        def __init__(self) -> None:
            self.payload = "x" * 1000

    assert deep_sizeof(Slotted()) > 1000


def test_snapshot_diff_and_growth() -> None:
    before = take_snapshot()
    held = [bytearray(1024) for _ in range(200)]
    after = take_snapshot()
    assert after.growth_since(before) > 100_000
    rows = after.diff(before, limit=3)
    assert rows and rows[0].size_diff_bytes > 0
    assert after.top(3)
    del held


def test_leak_check_passes_for_bounded_work() -> None:
    with assert_no_growth(max_growth_bytes=1024 * 1024) as check:
        for _ in range(50):
            data = [i * i for i in range(1000)]
            assert len(data) == 1000
    assert check.growth_bytes is not None


def test_leak_check_fails_for_unbounded_growth() -> None:
    sink: list[bytearray] = []
    with pytest.raises(MemoryGrowthError), LeakCheck(max_growth_bytes=10_000):
        sink.extend(bytearray(4096) for _ in range(100))
    assert sink  # growth was real, held outside the check


def test_memory_report() -> None:
    report = memory_report()
    assert "rss:" in report
    if not tracemalloc.is_tracing():
        take_snapshot()
    assert "traced:" in memory_report()
