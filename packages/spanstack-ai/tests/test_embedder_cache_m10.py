# Milestone 10: embedding cache is bounded LRU.
from __future__ import annotations

from types import SimpleNamespace

from spanstack_ai.vectors import Embedder


class FakeClient:
    def __init__(self) -> None:
        self.calls = 0

    def embed(self, texts: list[str], model: str | None = None) -> SimpleNamespace:
        self.calls += 1
        return SimpleNamespace(vectors=[[float(len(t))] for t in texts])


def test_embedder_cache_bounded() -> None:
    client = FakeClient()
    embedder = Embedder(client, cache_size=3)
    embedder.embed([f"text-{i}" for i in range(10)])
    assert len(embedder.cache) == 3
    calls = client.calls
    embedder.embed(["text-9"])  # still cached (most recent)
    assert client.calls == calls
    embedder.embed(["text-0"])  # evicted -> provider called again
    assert client.calls == calls + 1
    assert len(embedder.cache) == 3


def test_embedder_cache_disabled() -> None:
    embedder = Embedder(FakeClient(), cache_size=0)
    embedder.embed(["a", "b"])
    assert len(embedder.cache) == 0
