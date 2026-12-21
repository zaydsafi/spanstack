"""Chunking, document loaders, embedding batching/cache and vector stores."""

from __future__ import annotations

import array
import csv
import hashlib
import io
import json
import math
import re
import sqlite3
import threading
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

# --------------------------------------------------------------------------- #
# Chunking
# --------------------------------------------------------------------------- #
_SENTENCE_RE = re.compile(r"[^.!?\n]+[.!?]+|\S[^.!?\n]*$", re.MULTILINE)


def chunk_text(text: str, *, chunk_size: int = 800, overlap: int = 100) -> list[str]:
    """Sentence-aware chunking: pack sentences up to ``chunk_size`` chars,
    carrying roughly ``overlap`` chars of trailing context into the next chunk.
    Over-long sentences are hard-split."""
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    if not 0 <= overlap < chunk_size:
        raise ValueError("overlap must be >= 0 and < chunk_size")
    sentences = [s.strip() for s in _SENTENCE_RE.findall(text) if s.strip()]
    if not sentences:
        return []
    pieces: list[str] = []
    for sentence in sentences:
        while len(sentence) > chunk_size:
            pieces.append(sentence[:chunk_size])
            sentence = sentence[chunk_size - overlap :] if overlap else sentence[chunk_size:]
        if sentence:
            pieces.append(sentence)
    chunks: list[str] = []
    current = ""
    for piece in pieces:
        candidate = f"{current} {piece}".strip() if current else piece
        if len(candidate) <= chunk_size:
            current = candidate
            continue
        if current:
            chunks.append(current)
            tail = current[-overlap:] if overlap else ""
            # start next chunk at a word boundary inside the overlap tail
            if tail and " " in tail:
                tail = tail.split(" ", 1)[1]
            current = f"{tail} {piece}".strip() if tail else piece
            if len(current) > chunk_size:
                current = piece
        else:
            current = piece
    if current:
        chunks.append(current)
    return chunks


# --------------------------------------------------------------------------- #
# Documents + loaders
# --------------------------------------------------------------------------- #
@dataclass
class Document:
    text: str
    metadata: dict[str, Any] = field(default_factory=dict)
    id: str | None = None
    source: str | None = None


def load_text(path: str | Path) -> list[Document]:
    p = Path(path)
    return [
        Document(text=p.read_text(encoding="utf-8"), metadata={"source": str(p)}, source=str(p))
    ]


def load_markdown(path: str | Path) -> list[Document]:
    docs = load_text(path)
    title = re.search(r"^#\s+(.+)$", docs[0].text, re.MULTILINE)
    if title:
        docs[0].metadata["title"] = title.group(1).strip()
    return docs


def load_json(path: str | Path) -> list[Document]:
    p = Path(path)
    data = json.loads(p.read_text(encoding="utf-8"))
    items = data if isinstance(data, list) else [data]
    docs = []
    for i, item in enumerate(items):
        if isinstance(item, Mapping):
            text = str(item.get("text") or item.get("content") or json.dumps(item))
            metadata = {k: v for k, v in item.items() if k not in ("text", "content")}
        else:
            text, metadata = str(item), {}
        docs.append(
            Document(text=text, metadata={"source": str(p), "index": i, **metadata}, source=str(p))
        )
    return docs


def load_csv(path: str | Path, *, text_columns: Sequence[str] | None = None) -> list[Document]:
    p = Path(path)
    docs = []
    with p.open(newline="", encoding="utf-8") as handle:
        for i, row in enumerate(csv.DictReader(handle)):
            columns = text_columns or list(row.keys())
            text = " ".join(f"{c}: {row.get(c, '')}" for c in columns).strip()
            docs.append(
                Document(text=text, metadata={"source": str(p), "row": i, **row}, source=str(p))
            )
    return docs


_LOADERS = {
    ".txt": load_text,
    ".md": load_markdown,
    ".markdown": load_markdown,
    ".json": load_json,
    ".csv": load_csv,
}


def load_directory(path: str | Path, *, recursive: bool = True) -> list[Document]:
    root = Path(path)
    files = sorted(root.rglob("*") if recursive else root.glob("*"))
    docs: list[Document] = []
    for file in files:
        loader = _LOADERS.get(file.suffix.lower())
        if loader is not None and file.is_file():
            docs.extend(loader(file))
    return docs


def load_file(path: str | Path) -> list[Document]:
    loader = _LOADERS.get(Path(path).suffix.lower())
    if loader is None:
        raise ValueError(f"unsupported document type {Path(path).suffix!r}")
    return loader(path)


# --------------------------------------------------------------------------- #
# Embedding batching + cache
# --------------------------------------------------------------------------- #
class Embedder:
    """Wraps an AIClient (or provider) with batching and a content-hash cache.

    The cache is a bounded LRU (``cache_size`` entries, default 1024;
    Milestone 10) so embedding unbounded distinct texts cannot grow
    memory without limit.  ``cache_size=0`` disables caching.
    """

    def __init__(
        self,
        client: Any,
        *,
        batch_size: int = 32,
        model: str | None = None,
        cache_size: int = 1024,
    ) -> None:
        self.client = client
        self.batch_size = batch_size
        self.model = model
        self.cache_size = max(0, cache_size)
        self.cache: OrderedDict[str, list[float]] = OrderedDict()

    def _key(self, text: str) -> str:
        return hashlib.sha256(f"{self.model or ''}\0{text}".encode()).hexdigest()

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        results: list[list[float] | None] = [None] * len(texts)
        missing: list[tuple[int, str]] = []
        for i, text in enumerate(texts):
            key = self._key(text)
            cached = self.cache.get(key)
            if cached is not None:
                self.cache.move_to_end(key)
                results[i] = cached
            else:
                missing.append((i, text))
        for start in range(0, len(missing), self.batch_size):
            batch = missing[start : start + self.batch_size]
            vectors = self._embed_batch([t for _, t in batch])
            if len(vectors) != len(batch):
                raise ValueError("embedding provider returned wrong vector count")
            for (i, text), vector in zip(batch, vectors, strict=True):
                if self.cache_size:
                    key = self._key(text)
                    self.cache[key] = vector
                    self.cache.move_to_end(key)
                    while len(self.cache) > self.cache_size:
                        self.cache.popitem(last=False)
                results[i] = vector
        return [r if r is not None else [] for r in results]

    def embed_one(self, text: str) -> list[float]:
        return self.embed([text])[0]

    def _embed_batch(self, texts: list[str]) -> list[list[float]]:
        result = self.client.embed(texts, model=self.model)
        return result.vectors


def content_hash(text: str, namespace: str = "") -> str:
    return hashlib.sha256(f"{namespace}\0{text}".encode()).hexdigest()


# --------------------------------------------------------------------------- #
# Vector stores
# --------------------------------------------------------------------------- #
@dataclass
class VectorRecord:
    id: str
    vector: list[float]
    text: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    namespace: str = "default"


@dataclass
class SearchResult:
    record: VectorRecord
    score: float


def cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b):
        raise ValueError(f"vector dimension mismatch: {len(a)} vs {len(b)}")
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


def _matches(metadata: Mapping[str, Any], filters: Mapping[str, Any] | None) -> bool:
    if not filters:
        return True
    return all(metadata.get(key) == value for key, value in filters.items())


@runtime_checkable
class VectorStore(Protocol):
    def upsert(self, records: Sequence[VectorRecord]) -> int: ...
    def query(
        self,
        vector: Sequence[float],
        *,
        top_k: int = 5,
        namespace: str = "default",
        filters: Mapping[str, Any] | None = None,
    ) -> list[SearchResult]: ...
    def delete(self, ids: Sequence[str], *, namespace: str = "default") -> int: ...
    def count(self, namespace: str = "default") -> int: ...
    def exists(self, record_id: str, namespace: str = "default") -> bool: ...
    def all(self, namespace: str = "default") -> list[VectorRecord]: ...


class InMemoryVectorStore:
    def __init__(self) -> None:
        self._records: dict[tuple[str, str], VectorRecord] = {}
        self._lock = threading.Lock()

    def upsert(self, records: Sequence[VectorRecord]) -> int:
        with self._lock:
            for record in records:
                self._records[(record.namespace, record.id)] = record
        return len(records)

    def query(
        self,
        vector: Sequence[float],
        *,
        top_k: int = 5,
        namespace: str = "default",
        filters: Mapping[str, Any] | None = None,
    ) -> list[SearchResult]:
        results = [
            SearchResult(record=r, score=cosine_similarity(vector, r.vector))
            for (ns, _), r in list(self._records.items())
            if ns == namespace and _matches(r.metadata, filters)
        ]
        results.sort(key=lambda s: -s.score)
        return results[:top_k]

    def delete(self, ids: Sequence[str], *, namespace: str = "default") -> int:
        removed = 0
        with self._lock:
            for record_id in ids:
                if self._records.pop((namespace, record_id), None) is not None:
                    removed += 1
        return removed

    def count(self, namespace: str = "default") -> int:
        return sum(1 for ns, _ in self._records if ns == namespace)

    def exists(self, record_id: str, namespace: str = "default") -> bool:
        return (namespace, record_id) in self._records

    def all(self, namespace: str = "default") -> list[VectorRecord]:
        return [r for (ns, _), r in self._records.items() if ns == namespace]


class SQLiteVectorStore:
    """SQLite-backed store (stdlib sqlite3; vectors as float64 blobs, cosine
    computed in Python — fine for small/medium corpora, not a ANN index)."""

    def __init__(self, path: str | Path = ":memory:") -> None:
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._lock = threading.Lock()
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS ai_vectors ("
            "namespace TEXT, id TEXT, text TEXT, metadata TEXT, vector BLOB, "
            "PRIMARY KEY (namespace, id))"
        )
        self._conn.commit()

    @staticmethod
    def _pack(vector: Sequence[float]) -> bytes:
        return array.array("d", vector).tobytes()

    @staticmethod
    def _unpack(blob: bytes) -> list[float]:
        values = array.array("d")
        values.frombytes(blob)
        return list(values)

    def upsert(self, records: Sequence[VectorRecord]) -> int:
        with self._lock:
            self._conn.executemany(
                "INSERT OR REPLACE INTO ai_vectors VALUES (?,?,?,?,?)",
                [
                    (r.namespace, r.id, r.text, json.dumps(r.metadata), self._pack(r.vector))
                    for r in records
                ],
            )
            self._conn.commit()
        return len(records)

    def _rows(self, namespace: str) -> list[VectorRecord]:
        cursor = self._conn.execute(
            "SELECT id, text, metadata, vector FROM ai_vectors WHERE namespace = ?", (namespace,)
        )
        return [
            VectorRecord(
                id=row[0],
                text=row[1],
                metadata=json.loads(row[2] or "{}"),
                vector=self._unpack(row[3]),
                namespace=namespace,
            )
            for row in cursor.fetchall()
        ]

    def query(
        self,
        vector: Sequence[float],
        *,
        top_k: int = 5,
        namespace: str = "default",
        filters: Mapping[str, Any] | None = None,
    ) -> list[SearchResult]:
        results = [
            SearchResult(record=r, score=cosine_similarity(vector, r.vector))
            for r in self._rows(namespace)
            if _matches(r.metadata, filters)
        ]
        results.sort(key=lambda s: -s.score)
        return results[:top_k]

    def delete(self, ids: Sequence[str], *, namespace: str = "default") -> int:
        with self._lock:
            cursor = self._conn.executemany(
                "DELETE FROM ai_vectors WHERE namespace = ? AND id = ?",
                [(namespace, i) for i in ids],
            )
            self._conn.commit()
            return cursor.rowcount if cursor.rowcount and cursor.rowcount > 0 else 0

    def count(self, namespace: str = "default") -> int:
        row = self._conn.execute(
            "SELECT COUNT(*) FROM ai_vectors WHERE namespace = ?", (namespace,)
        ).fetchone()
        return int(row[0])

    def exists(self, record_id: str, namespace: str = "default") -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM ai_vectors WHERE namespace = ? AND id = ?", (namespace, record_id)
        ).fetchone()
        return row is not None

    def all(self, namespace: str = "default") -> list[VectorRecord]:
        return self._rows(namespace)

    def close(self) -> None:
        self._conn.close()


def ingest_documents(
    store: VectorStore,
    embedder: Embedder,
    documents: Sequence[Document],
    *,
    namespace: str = "default",
    chunk_size: int = 800,
    overlap: int = 100,
) -> int:
    """Chunk + embed + upsert documents, deduplicated by content hash.
    Returns the number of new chunks stored."""
    pending: list[tuple[str, str, dict[str, Any]]] = []
    for doc in documents:
        for i, chunk in enumerate(chunk_text(doc.text, chunk_size=chunk_size, overlap=overlap)):
            record_id = content_hash(chunk, namespace)
            if store.exists(record_id, namespace):
                continue
            metadata = {**doc.metadata, "chunk_index": i}
            if doc.source:
                metadata.setdefault("source", doc.source)
            pending.append((record_id, chunk, metadata))
    if not pending:
        return 0
    vectors = embedder.embed([chunk for _, chunk, _ in pending])
    records = [
        VectorRecord(id=rid, vector=vector, text=chunk, metadata=metadata, namespace=namespace)
        for (rid, chunk, metadata), vector in zip(pending, vectors, strict=True)
    ]
    store.upsert(records)
    return len(records)


def dumps_records(records: Sequence[VectorRecord]) -> str:
    """JSON export helper (debugging/inspection)."""
    buffer = io.StringIO()
    json.dump(
        [
            {
                "id": r.id,
                "namespace": r.namespace,
                "text": r.text,
                "metadata": r.metadata,
                "dim": len(r.vector),
            }
            for r in records
        ],
        buffer,
        indent=2,
    )
    return buffer.getvalue()
