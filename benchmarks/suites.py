"""Benchmark suites (Milestone 10).

Each suite is a function taking ``quick: bool`` and returning a list of
:class:`~benchmarks.harness.BenchResult`.  Counts are bounded so a full
run finishes in a few minutes on a small machine; ``--quick`` divides
iteration counts by ~10 for smoke runs.  Native-vs-fallback pairs call
the Rust implementation (when installed) and the ``_fallback_*`` twin
directly, so both numbers come from the same process and inputs.
"""

from __future__ import annotations

import http.client
import json
import random
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from benchmarks.harness import BenchResult, bench_latencies, bench_ops

__all__ = ["SUITES", "run_suites"]


def _n(quick: bool, base: int, minimum: int = 5) -> int:
    return max(minimum, base // 10) if quick else base


def _reps(quick: bool, base: int = 5) -> int:
    return 3 if quick else base


# -- HTTP ---------------------------------------------------------------------


def _hello_app() -> Any:
    from spanstack_core import Application

    app = Application("bench")

    @app.get("/")
    async def home() -> dict[str, str]:
        return {"hello": "world"}

    return app


def suite_http(quick: bool) -> list[BenchResult]:
    from spanstack_http import TestClient

    app = _hello_app()
    client = TestClient(app)
    results: list[BenchResult] = []

    def in_process() -> list[float]:
        latencies = []
        for _ in range(_n(quick, 300, 30)):
            start = time.perf_counter()
            response = client.get("/")
            latencies.append(time.perf_counter() - start)
            assert response.status_code == 200
        return latencies

    results.append(
        bench_latencies(
            "http",
            "hello-world in-process ASGI (TestClient)",
            in_process,
            repetitions=_reps(quick, 3),
            notes="full framework stack, no socket",
        )
    )

    # Real-socket dev server at concurrency 1/10/50 (keep-alive conns).
    from spanstack_cli.devserver import serve

    server = serve(app, host="127.0.0.1", port=0, quiet=True)
    port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        for concurrency in (1, 10, 50):
            base_per_worker = {1: 300, 10: 100, 50: 40}[concurrency]
            per_worker = _n(quick, base_per_worker, 20)

            def socket_run(
                concurrency: int = concurrency, per_worker: int = per_worker
            ) -> list[float]:
                latencies: list[float] = []
                lock = threading.Lock()

                def worker() -> None:
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                    local: list[float] = []
                    for _ in range(per_worker):
                        start = time.perf_counter()
                        conn.request("GET", "/")
                        response = conn.getresponse()
                        response.read()
                        local.append(time.perf_counter() - start)
                        assert response.status == 200
                    conn.close()
                    with lock:
                        latencies.extend(local)

                threads = [threading.Thread(target=worker) for _ in range(concurrency)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
                return latencies

            results.append(
                bench_latencies(
                    "http",
                    f"hello-world dev server socket concurrency={concurrency}",
                    socket_run,
                    repetitions=_reps(quick, 3),
                    notes="stdlib ThreadingHTTPServer, keep-alive, loopback",
                )
            )
    finally:
        server.shutdown()
        server.server_close()
    return results


# -- Routing --------------------------------------------------------------------


def suite_routing(quick: bool) -> list[BenchResult]:
    from spanstack_http.request import Request
    from spanstack_routing.router import Router

    results: list[BenchResult] = []
    for route_count in (10, 100, 1000):
        router = Router()

        async def handler(request: Any) -> dict[str, str]:
            return {"ok": "yes"}

        for i in range(route_count):
            router.add_route(f"/resource{i}/{{id:int}}", handler, methods=("GET",))
        # Match the LAST route (worst case for linear scan; cache warm).
        path = f"/resource{route_count - 1}/42"
        scope = {
            "type": "http",
            "method": "GET",
            "path": path,
            "query_string": b"",
            "headers": [(b"host", b"example.test")],
        }
        request = Request(scope)

        def warm_match(router: Router = router, request: Request = request) -> Any:
            return router._match(request)

        results.append(
            bench_ops(
                "routing",
                f"match last of {route_count} routes (cache warm)",
                warm_match,
                unit="match",
                iterations=_n(quick, 5000, 200),
                repetitions=_reps(quick),
            )
        )
        # Cold-ish: distinct paths defeat the match cache.
        counter = {"i": 0}

        def cold(
            router: Router = router,
            route_count: int = route_count,
            counter: dict[str, int] = counter,
            scope: dict[str, Any] = scope,
        ) -> Any:
            counter["i"] += 1
            cold_scope = dict(scope)
            cold_scope["path"] = f"/resource{route_count - 1}/{counter['i']}"
            return router._match(Request(cold_scope))

        results.append(
            bench_ops(
                "routing",
                f"match last of {route_count} routes (cache cold)",
                cold,
                unit="match",
                iterations=_n(quick, 1000, 50),
                repetitions=_reps(quick),
                notes="unique path per call; linear scan to last route",
            )
        )
    return results


# -- JSON -----------------------------------------------------------------------


def suite_json(quick: bool) -> list[BenchResult]:
    from spanstack_runtime import native as native_mod

    payloads: dict[str, Any] = {
        "small": {"hello": "world", "n": 42, "ok": True},
        "medium": {
            "users": [
                {"id": i, "name": f"user-{i}", "score": i * 1.5, "tags": ["a", "b"]}
                for i in range(50)
            ]
        },
        "large": {
            "rows": [
                {"id": i, "name": f"row-{i}", "value": i / 3, "flag": i % 2 == 0}
                for i in range(2000)
            ]
        },
    }
    results: list[BenchResult] = []
    for label, payload in payloads.items():

        def encode_stdlib(payload: Any = payload) -> str:
            return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=False)

        def encode_native(payload: Any = payload) -> str:
            return native_mod.dumps_json(payload, sort_keys=False)

        def encode_fallback(payload: Any = payload) -> str:
            return native_mod._fallback_dumps_json(payload, False, False)

        iterations = _n(quick, 2000 if label == "small" else 500 if label == "medium" else 50)
        results.append(
            bench_ops(
                "json",
                f"encode {label} stdlib",
                encode_stdlib,
                unit="encode",
                iterations=iterations,
                repetitions=_reps(quick),
            )
        )
        results.append(
            bench_ops(
                "json",
                f"encode {label} spanstack dumps_json (native if present)",
                encode_native,
                unit="encode",
                iterations=iterations,
                repetitions=_reps(quick),
                notes=f"native={'yes' if native_mod.native_available() else 'no (fallback)'}",
            )
        )
        results.append(
            bench_ops(
                "json",
                f"encode {label} python fallback",
                encode_fallback,
                unit="encode",
                iterations=iterations,
                repetitions=_reps(quick),
            )
        )
        text = json.dumps(payload)

        def decode_stdlib(text: str = text) -> Any:
            return json.loads(text)

        results.append(
            bench_ops(
                "json",
                f"decode {label} stdlib loads",
                decode_stdlib,
                unit="decode",
                iterations=iterations,
                repetitions=_reps(quick),
                notes="loads_json is stdlib by design (no native decoder)",
            )
        )
    return results


# -- Native utilities -------------------------------------------------------------


def suite_native(quick: bool) -> list[BenchResult]:
    from spanstack_runtime import native as m

    rng = random.Random(42)
    text = ("The Quick Brown Fox Jumps Over The Lazy Dog! " * 200).strip()
    csv_text = "id,name,value\n" + "\n".join(f"{i},name-{i},{i * 1.5}" for i in range(2000))
    dim = 384
    query = [rng.random() for _ in range(dim)]
    vectors = [[rng.random() for _ in range(dim)] for _ in range(500)]
    keys = [f"group-{i % 50}" for i in range(20000)]
    values = [rng.random() * 100 for _ in range(20000)]
    blob = (b"spanstack runtime benchmark payload " * 2000) + bytes(range(256)) * 20
    html = "<div class=\"x\">Tom & Jerry <b>bold</b> 'quotes'</div> " * 200

    pairs: list[tuple[str, Callable[[], Any], Callable[[], Any], int]] = [
        ("slugify (9k chars)", lambda: m.slugify(text), lambda: m._fallback_slugify(text), 1000),
        (
            "parse_csv (2000 rows)",
            lambda: m.parse_csv(csv_text),
            lambda: m._fallback_parse_csv(csv_text),
            200,
        ),
        (
            "cosine_similarity (384-dim)",
            lambda: m.cosine_similarity(query, vectors[0]),
            lambda: m._fallback_cosine_similarity(query, vectors[0]),
            5000,
        ),
        (
            "vector_top_k (500x384, k=10)",
            lambda: m.vector_top_k(query, vectors, 10),
            lambda: m._fallback_vector_top_k(query, vectors, 10),
            100,
        ),
        (
            "groupby_aggregate (20k rows)",
            lambda: m.groupby_aggregate(keys, values, "sum"),
            lambda: m._fallback_groupby_aggregate(keys, values, "sum"),
            200,
        ),
        (
            "compress_lz (~70KB)",
            lambda: m.compress_lz(blob),
            lambda: m._fallback_compress_lz(blob),
            100,
        ),
        (
            "html_escape (11k chars)",
            lambda: m.html_escape(html),
            lambda: m._fallback_html_escape(html, True),
            2000,
        ),
        (
            "base64_encode (~70KB)",
            lambda: m.base64_encode(blob),
            lambda: m._fallback_base64_encode(blob),
            1000,
        ),
        (
            "crc32 (~70KB)",
            lambda: m.crc32(blob),
            lambda: m._fallback_crc32(blob),
            2000,
        ),
        (
            "checksum FNV-1a (~70KB)",
            lambda: m.checksum(blob),
            lambda: m._fallback_checksum(blob),
            200,
        ),
    ]
    results: list[BenchResult] = []
    native_label = "native" if m.native_available() else "native (ABSENT - fallback path)"
    for name, native_fn, fallback_fn, iterations in pairs:
        results.append(
            bench_ops(
                "native",
                f"{name} [{native_label}]",
                native_fn,
                iterations=_n(quick, iterations),
                repetitions=_reps(quick),
            )
        )
        results.append(
            bench_ops(
                "native",
                f"{name} [python fallback]",
                fallback_fn,
                iterations=_n(quick, iterations),
                repetitions=_reps(quick),
            )
        )
    return results


# -- Template / validation --------------------------------------------------------


def suite_template(quick: bool) -> list[BenchResult]:
    from spanstack_templates import Environment

    env = Environment(
        {
            "page.html": (
                "<h1>{{ title }}</h1><ul>"
                "{% for user in users %}<li>{{ loop.index }}. {{ user.name }} "
                "({{ user.score }})</li>{% endfor %}</ul>"
                "{% if show_footer %}<footer>{{ footer }}</footer>{% endif %}"
            )
        }
    )
    context = {
        "title": "Benchmark",
        "users": [{"name": f"user-{i}", "score": i} for i in range(50)],
        "show_footer": True,
        "footer": "done",
    }
    return [
        bench_ops(
            "template",
            "render page (50-row loop, cached template)",
            lambda: env.render("page.html", context),
            unit="render",
            iterations=_n(quick, 1000),
            repetitions=_reps(quick),
        )
    ]


def suite_validation(quick: bool) -> list[BenchResult]:
    from spanstack_validation import Email, Integer, List, Schema, String

    schema = Schema(
        {
            "name": String(required=True, min_length=1, max_length=100),
            "age": Integer(required=True, min_value=0, max_value=150),
            "email": Email(required=True),
            "tags": List(String(), required=False),
        }
    )
    payload = {"name": "Ada", "age": 36, "email": "ada@example.com", "tags": ["a", "b"]}
    return [
        bench_ops(
            "validation",
            "validate 4-field schema (valid payload)",
            lambda: schema.validate(payload),
            unit="validate",
            iterations=_n(quick, 5000, 200),
            repetitions=_reps(quick),
        )
    ]


# -- ORM --------------------------------------------------------------------------


def suite_orm(quick: bool) -> list[BenchResult]:
    from spanstack_database import Database
    from spanstack_orm import IntegerField, Model, StringField

    database = Database("sqlite:///:memory:")
    Database.set_default(database)
    try:

        class BenchAuthor(Model):
            fillable = ["name", "age"]
            id = IntegerField(primary_key=True, auto_increment=True)
            name = StringField()
            age = IntegerField(default=0)

        BenchAuthor.create_table()
        for i in range(500):
            BenchAuthor.create(name=f"author-{i}", age=20 + (i % 60))
        return [
            bench_ops(
                "orm",
                "SQLite find by primary key",
                lambda: BenchAuthor.find(250),
                unit="query",
                iterations=_n(quick, 1000),
                repetitions=_reps(quick),
                notes="in-memory SQLite, 500 rows",
            ),
            bench_ops(
                "orm",
                "SQLite where age>=50 (list)",
                lambda: BenchAuthor.where("age", ">=", 50).get(),
                unit="query",
                iterations=_n(quick, 200),
                repetitions=_reps(quick),
            ),
            bench_ops(
                "orm",
                "SQLite count",
                lambda: BenchAuthor.count(),
                unit="query",
                iterations=_n(quick, 1000),
                repetitions=_reps(quick),
            ),
        ]
    finally:
        Database.set_default(None)


# -- Language ---------------------------------------------------------------------


def suite_language(quick: bool) -> list[BenchResult]:
    from spanstack_language import run_source

    programs = {
        "fib(18) recursion": """
            function fib(n) { if n < 2 { return n } return fib(n-1) + fib(n-2) }
            let r = fib(18)
        """,
        "loop 20k iterations": """
            let total = 0
            let i = 0
            while i < 20000 { total = total + i * 2 - 1; i = i + 1 }
        """,
        "constant-heavy loop 20k": """
            let total = 0
            let i = 0
            while i < 20000 {
                total = total + (2 * 3 + 10 / 2 - 1) * (100 - 99) + i
                i = i + 1
            }
        """,
        "classes/methods 5k calls": """
            class Counter {
                value: Int = 0
                function bump() { this.value = this.value + 1; return this.value }
            }
            let c = new Counter()
            let total = 0
            let i = 0
            while i < 5000 { total = total + c.bump(); i = i + 1 }
        """,
    }
    results: list[BenchResult] = []
    for name, source in programs.items():
        for optimize in (True, False):

            def run_program(source: str = source, optimize: bool = optimize) -> Any:
                return run_source(source, optimize=optimize)

            results.append(
                bench_ops(
                    "language",
                    f"{name} optimizer={'on' if optimize else 'off'}",
                    run_program,
                    unit="program run",
                    iterations=_n(quick, 10, 2),
                    repetitions=_reps(quick, 5),
                    warmup=1,
                    notes="parse+optimize+interpret per run",
                )
            )
    return results


# -- AI (local provider) ------------------------------------------------------------


def suite_ai(quick: bool) -> list[BenchResult]:
    from spanstack_ai import Embedder, InMemoryVectorStore, LocalProvider, RagPipeline

    provider = LocalProvider()
    texts = [
        f"Document {i} about topic {i % 20} with some benchmark words and numbers {i}"
        for i in range(100)
    ]
    results: list[BenchResult] = [
        bench_ops(
            "ai",
            "local embeddings (batch of 100 texts)",
            lambda: provider.embed(texts),
            unit="batch",
            iterations=_n(quick, 50, 5),
            repetitions=_reps(quick),
            notes="deterministic hashed embeddings, NOT a real model",
        )
    ]
    store = InMemoryVectorStore()
    pipeline = RagPipeline(provider, store, embedder=Embedder(provider, cache_size=0))
    pipeline.ingest_texts(
        [
            f"Chunk {i}: the runtime scheduler handles queue {i % 10} "
            f"with worker pool sizing and cache policy {i}"
            for i in range(200)
        ]
    )
    results.append(
        bench_ops(
            "ai",
            "RAG retrieve top-5 over 200 chunks (hybrid)",
            lambda: pipeline.retrieve("worker pool cache policy", top_k=5),
            unit="query",
            iterations=_n(quick, 100, 10),
            repetitions=_reps(quick),
            notes="local embeddings + BM25, in-memory store",
        )
    )
    return results


# -- Data ---------------------------------------------------------------------------


def suite_data(quick: bool) -> list[BenchResult]:
    from spanstack_data import Table

    rng = random.Random(7)
    table = Table.from_records(
        [
            {
                "region": f"region-{i % 20}",
                "product": f"product-{i % 10}",
                "amount": rng.random() * 1000,
                "qty": i % 7,
            }
            for i in range(10000)
        ]
    )
    return [
        bench_ops(
            "data",
            "group_by region sum(amount) (10k rows)",
            lambda: table.group_by("region", {"amount": "sum"}),
            unit="query",
            iterations=_n(quick, 100, 10),
            repetitions=_reps(quick),
        ),
        bench_ops(
            "data",
            "pivot region x product sum(amount) (10k rows)",
            lambda: table.pivot("region", "product", "amount", "sum"),
            unit="query",
            iterations=_n(quick, 50, 5),
            repetitions=_reps(quick),
        ),
    ]


# -- Queues / cache -------------------------------------------------------------------


def suite_queue(quick: bool) -> list[BenchResult]:
    from spanstack_queues import MemoryBackend, Queue, SQLiteBackend

    results: list[BenchResult] = []
    for label, backend_factory in (
        ("memory", lambda: MemoryBackend()),
        ("sqlite", lambda: SQLiteBackend(str(Path(tempfile.mkdtemp()) / "bench.db"))),
    ):
        queue = Queue(backend_factory())
        counter = {"i": 0}

        def dispatch(queue: Queue = queue, counter: dict[str, int] = counter) -> Any:
            counter["i"] += 1
            return queue.dispatch("bench.job", {"i": counter["i"]})

        results.append(
            bench_ops(
                "queue",
                f"dispatch ({label} backend)",
                dispatch,
                unit="job",
                iterations=_n(quick, 2000, 100),
                repetitions=_reps(quick),
                notes="enqueue only; queue grows during run",
            )
        )

    # End-to-end: dispatch N + work them off with the async worker.
    def end_to_end() -> list[float]:
        from spanstack_queues import MemoryBackend as MB
        from spanstack_queues import Queue as Q

        queue = Q(MB())
        done = {"n": 0}

        @queue.handler("bench.noop")
        def noop(payload: dict[str, Any]) -> None:
            done["n"] += 1

        total = _n(quick, 500, 50)
        for i in range(total):
            queue.dispatch("bench.noop", {"i": i})
        start = time.perf_counter()
        queue.worker(concurrency=4, poll_interval=0.001).run_sync(once=True)
        elapsed = time.perf_counter() - start
        assert done["n"] == total
        return [elapsed / total] * total

    results.append(
        bench_latencies(
            "queue",
            "dispatch+work end-to-end (memory, concurrency=4)",
            end_to_end,
            unit="job",
            repetitions=_reps(quick, 3),
            notes="per-job time is batch mean (worker drains the batch)",
        )
    )
    return results


def suite_cache(quick: bool) -> list[BenchResult]:
    from spanstack_cache import Cache, MemoryBackend, SQLiteBackend

    results: list[BenchResult] = []
    for label, backend in (
        ("memory", MemoryBackend()),
        ("sqlite", SQLiteBackend(str(Path(tempfile.mkdtemp()) / "cache.db"))),
    ):
        cache = Cache(backend)
        for i in range(1000):
            cache.set(f"key-{i}", {"value": i})
        counter = {"i": 0}

        def get_op(cache: Cache = cache, counter: dict[str, int] = counter) -> Any:
            counter["i"] += 1
            return cache.get(f"key-{counter['i'] % 1000}")

        def set_op(cache: Cache = cache, counter: dict[str, int] = counter) -> Any:
            counter["i"] += 1
            return cache.set(f"key-{counter['i'] % 1000}", {"value": counter["i"]})

        results.append(
            bench_ops(
                "cache",
                f"get hit ({label} backend)",
                get_op,
                unit="get",
                iterations=_n(quick, 5000, 200),
                repetitions=_reps(quick),
            )
        )
        results.append(
            bench_ops(
                "cache",
                f"set ({label} backend)",
                set_op,
                unit="set",
                iterations=_n(quick, 5000, 200),
                repetitions=_reps(quick),
            )
        )
    return results


SUITES: dict[str, Callable[[bool], list[BenchResult]]] = {
    "http": suite_http,
    "routing": suite_routing,
    "json": suite_json,
    "native": suite_native,
    "template": suite_template,
    "validation": suite_validation,
    "orm": suite_orm,
    "language": suite_language,
    "ai": suite_ai,
    "data": suite_data,
    "queue": suite_queue,
    "cache": suite_cache,
}


def run_suites(names: list[str] | None = None, *, quick: bool = False) -> list[BenchResult]:
    """Run the named suites (default: all), in registry order."""
    selected = names or list(SUITES)
    unknown = [name for name in selected if name not in SUITES]
    if unknown:
        raise ValueError(
            f"unknown benchmark suite(s): {', '.join(unknown)} (available: {', '.join(SUITES)})"
        )
    results: list[BenchResult] = []
    for name in selected:
        results.extend(SUITES[name](quick))
    return results
