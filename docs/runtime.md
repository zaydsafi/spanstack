# Spanstack Advanced Runtime (Milestone 10)

Milestone 10 is the runtime milestone: a bigger optional Rust native
extension, async concurrency utilities, queues, caching, multi-process
workers with a supervisor, monitoring hooks, memory tooling, a
language optimizer, HTTP/startup performance work, and a benchmark
suite (`benchmarks/`, [docs/benchmarks.md](benchmarks.md),
`benchmarks/RESULTS.md` (repository root)).

Honesty up front: **no "fastest framework" claim is made anywhere.**
Benchmarks are measured on one machine and reported with their
methodology, including the cases where the Python fallback or the
stdlib beats the Rust code. External frameworks (Django/FastAPI/…)
were **not** benchmarked — they are not installed here; see
RESULTS.md. Redis/RabbitMQ/Redis-cache/Memcached/OpenTelemetry are
**PLANNED** protocol stubs, not working integrations.

Packages are now 19: `spanstack-queues` and `spanstack-cache` join the 17
from Milestone 9. `spanstack doctor` checks all 19.

## Native extension (`spanstack-runtime` + Rust crates)

The optional PyO3 extension (`native/crates/spanstack-native`, built with
maturin) now exposes 20 utility functions, each with a Python fallback
of identical semantics in `spanstack_runtime.native`:

`checksum` (FNV-1a), `crc32`, `slugify`, `word_count`, `sum_squares`,
`compress`/`decompress` (RLE), `compress_lz`/`decompress_lz` (LZ77,
byte-identical fallback), `dumps_json`, `loads_json` (stdlib by
design), `escape_json_string`, `parse_csv`, `html_escape`,
`url_encode`/`url_decode`, `base64_encode`/`base64_decode`,
`cosine_similarity`, `vector_top_k`, `groupby_aggregate`.

Fallback behaviour:

- No native module installed → every function uses its Python twin.
  Nothing breaks; some things are slower, some are faster (below).
- `SPANSTACK_DISABLE_NATIVE=1` forces the fallback (benchmarking/debug).
- A stale native build missing a newer function falls back
  per-function, so an old extension never breaks a new package.
- `dumps_json` is byte-identical to `json.dumps` with compact
  separators for dict(str keys)/list/tuple/str/int(i64)/float/bool/
  None; anything else (int keys, big ints, custom objects) falls back
  to the stdlib encoder transparently. Slugify transliteration covers
  Latin letters with NFKD ASCII decompositions; letters without one
  (ø, æ, ß, ł) are dropped by both sides.

Measured reality (release build; see RESULTS.md for the actual run):
native wins big on `compress_lz` (~120x) and `checksum` (~60x,
pure-Python loops in the fallback), strongly on `slugify` (~19x),
`html_escape` (~3.4x), `vector_top_k` (~2.4x) and
`cosine_similarity` (~1.5x), ties on `base64_encode`, and **loses**
on `parse_csv` and `groupby_aggregate` (~0.41x; PyO3 conversion /
stdlib csv module) and badly on `crc32` (~0.09x; the fallback is
binascii's C implementation). That is documented rather than
hidden: use the native path where it measured faster, the fallback
is always correct.

Build it (release profile for meaningful performance):

```bash
uv run maturin develop --release --manifest-path native/crates/spanstack-native/Cargo.toml
uv run spanstack doctor   # native (Rust) yes (0.14.0-alpha)
```

Note: `uv sync` uninstalls `spanstack-native` (it is not in uv.lock);
re-run maturin after any sync.

`JSONResponse` uses the native `dumps_json` encoder when the
extension is present (probed optionally; `spanstack-http` stays
dependency-free), with `sort_keys=False` so response bytes are
identical to the stdlib form including key order; unsupported values
fall back to stdlib `default=str` semantics. On the benchmark
machine the native encoder measured ~2x faster than CPython's C
encoder on the small payload but **slower** (~0.5x / ~0.41x) on
medium/large payloads, so whether it helps depends on payload size;
it is kept because the bytes are identical and the option costs
nothing when the extension is absent, and the mixed result is
documented here so nobody mistakes it for a universal win.

## Async concurrency (`spanstack_runtime.concurrency`)

Structured concurrency and coordination primitives on stdlib asyncio:

- `StructuredTaskGroup` — task group collecting failures into
  `TaskGroupError`; outer cancellation is unwrapped, not collected.
- `timeout_scope(seconds)` — raises `SpanstackTimeoutError` on expiry.
- `shielded(awaitable)` — cancellation shielding helper.
- `Channel` — bounded async channel with close semantics
  (`QueueClosed`).
- `AsyncSemaphore` (timed acquire), `AsyncRateLimiter` (token bucket).
- `AsyncPool` — generic async resource pool with validate/close hooks
  (factory/validate run under the pool lock: keep them fast).
- `BackgroundTaskRegistry` — tracked background tasks with
  drain-with-deadline; `attach_to_app` wires it into app lifecycle.
- Async file I/O via threadpool (`read_file`/`write_file`/`append_file`).
- `EventLoopLagMonitor` — measures event-loop scheduling lag.
- `AsyncBridge` / `run_coroutine_threadsafe` / `sync_wait` — calling
  coroutines from synchronous code/threads.

## Queues (`spanstack-queues`)

```python
from spanstack_queues import Queue, SQLiteBackend

queue = Queue(SQLiteBackend("jobs.sqlite3"))


@queue.handler("send.email")
def send_email(payload): ...


queue.dispatch("send.email", {"to": "ada@example.com"}, priority=5)
queue.worker(concurrency=4).run_sync(once=True)
```

- Backends: in-memory and SQLite (persistent). Redis/RabbitMQ are
  **PLANNED** stubs raising `NotImplementedError`; the backend
  protocol is defined so they can be added without API changes.
- Priority, delay/ETA, retries with exponential backoff + jitter,
  per-job timeout, `unique_key` deduplication, dead-letter queue with
  retry-from-DLQ, visibility-timeout recovery of stuck jobs.
- Recurring cron jobs (5-field expressions; reuses the spanstack-data
  parser when importable, built-in fallback otherwise).
- Stats + lifecycle events (`queue.stats()`, `on_event` hook).
- CLI: `spanstack queue work|stats|failed|retry|flush` with `--db`,
  `--app module:attr`, `--once`, `--max-jobs`.
- Caveat: sync handlers run in a thread; a job timeout cannot kill
  that thread (documented, inherent to threads).

## Cache (`spanstack-cache`)

```python
from spanstack_cache import Cache, MemoryBackend

cache = Cache(MemoryBackend(), default_ttl=300)
cache.set("user:1", {"name": "Ada"})
cache.get("user:1")
cache.remember("expensive", 60, compute_value)  # stampede-protected
```

- Backends: memory LRU+TTL, file (atomic writes), SQLite, null.
  Redis/Memcached are **PLANNED** stubs.
- Tags with tag flushing, atomic counters, stampede protection
  (per-key lock + double-check), stale-while-revalidate.
- `HttpCacheMiddleware` (ETag/304) and a `QueryCache` ORM hook
  interface.
- Caveat: file/SQLite values are pickled — cache only your own data.

## Workers and supervisor

- `ManagedProcessPool` (`spanstack_runtime.process_pool`): named tasks
  via `@process_task`, per-task timeout (pool restart by default),
  restart-on-crash (`WorkerCrashError`, no silent retry),
  max-tasks-per-child via wrapper-level pool recycling. Fork on
  POSIX, spawn elsewhere (spawn needs `module:qualname` task names).
- `WorkerSupervisor` + CLI:

```bash
spanstack start --workers 4 --app app.main:app --port 8000
spanstack workers status
```

  Workers share one port via SO_REUSEPORT (Linux/BSD) or run
  port-per-worker with `--no-reuse-port`. The supervisor health-checks
  `GET /health` (status < 500 = alive; `--health-path none` for a TCP
  check), restarts crashed workers with backoff, drains on SIGTERM,
  prefixes worker logs, and writes a state file with per-worker
  pid/port/restarts/CPU/RSS (from `/proc`) that `spanstack workers
  status` reads.
- Caveat: workers serve through the stdlib dev server
  (ThreadingHTTPServer). That is fine for simple deployments and
  development; production should still use a real ASGI server behind
  a reverse proxy.

## Monitoring (`spanstack_runtime.metrics`)

- `MetricsRegistry`: counters, gauges, histograms with labels,
  thread-safe; Prometheus text exposition format.
- `observability_app` / `app = mount_observability(app)` (wrapper): `/metrics`,
  `/health/live`, `/health/ready` (sync or async readiness checks).
- `RequestMetricsMiddleware`: per-request count/latency recording.
- `TraceIdMiddleware`: propagates `x-request-id`/`x-trace-id` into a
  contextvar (`get_trace_id()` / `set_trace_id()`).
- **PLANNED**: OpenTelemetry export, distributed tracing spans,
  alerting. The trace-id header is correlation only, not tracing.

## Language optimizer (`spanstack_language.optimizer`)

Constant folding + dead-branch elimination over the AST, on by
default for `run_source`/`run_file`/`load_module`/`compile_source`
(and imported `.spans` files):

- Literal arithmetic/string/comparison folding with interpreter
  semantics (`&&`/`||` yield Bool, String+non-String stays an error).
- Anything that would raise at runtime (division by zero, type
  errors) is **not** folded — the error still happens at runtime,
  catchable the same way. Folding is size-bounded so
  `"x" * 10**9` cannot blow up compile time.
- `if`/`while`/ternary with a literal (side-effect-free) condition
  keep only the taken branch; `false && expr` / `true || expr` drop
  `expr` unevaluated; statements after return/break/continue/throw
  in a block are removed. Short-circuit forms that still evaluate
  one side evaluate it exactly once.
- Toggle: `optimize=False` per call, or `SPANSTACK_NO_OPTIMIZE=1`
  globally. The debugger path and `check_source` never optimize
  (stepping/diagnostics see the source as written).
- Runtime: member access uses a per-node inline cache (resolved
  member keyed by class identity + version; private checks still run
  every access) and classes cache their MRO/member lookups. Class
  definitions are treated as immutable once created.

Measured (RESULTS.md): the constant-heavy loop runs ~1.7x faster
with the optimizer on this machine; fib/loop/classes are unchanged
within noise, as expected — there is nothing to fold there.

## HTTP and startup performance

- Dev server: HTTP/1.1 keep-alive verified over a real socket (two
  requests, one connection; `Connection: close` honoured), chunked
  request bodies now decoded (previously unread, which would corrupt
  the next keep-alive request), `TCP_NODELAY` set on connections
  (headers/body are separate small writes; without it Nagle +
  delayed ACK added ~40 ms per keep-alive request on loopback —
  measured 26.8 req/s before the fix in the quick suite;
  1,826 req/s at concurrency 1 in the full RESULTS.md run),
  `serve(..., quiet=True)` suppresses per-request log lines.
  Concurrent handling is ThreadingHTTPServer (thread per connection,
  GIL-bound): throughput falls as concurrency rises on this machine,
  which the benchmark table shows plainly.
- Startup: CLI subcommand modules are imported lazily, so
  `import spanstack_cli.main` no longer pulls in every subcommand (and
  `spanstack_frontend` via dev/frontend). Measured on this machine:
  before 126.7 ms / 258 modules (single run), after ~27 ms median /
  88 modules (5 fresh processes); `spanstack --version` ~54 ms wall.
  `spanstack doctor` intentionally imports all 19 packages.
  Other package imports for reference (median of 5, warm cache):
  `spanstack_core` ~116 ms, `spanstack_ai` ~96 ms, `spanstack_data` ~96 ms,
  `spanstack_studio` ~166 ms, `spanstack_runtime` ~104 ms.

## Memory tooling and tuning

`spanstack_runtime.memory`:

- `rss_bytes()` / `peak_rss_bytes()` — resident set size from
  `/proc/self/status` (Linux) with a `resource` fallback.
- `take_snapshot()` / `MemorySnapshot` — tracemalloc snapshots with
  `top()`, `diff(earlier)`, `growth_since(earlier)`.
- `deep_sizeof(obj)` — cycle-safe recursive size estimate.
- `assert_no_growth(max_growth_bytes=...)` / `LeakCheck` — test
  helper context manager that fails if traced memory grows beyond a
  bound (catches unbounded caches/registries).
- `memory_report()`, `format_bytes()`.

Bounded-cache audit (Milestone 10): every long-lived cache now has a
cap — template dict/file caches are LRU (`Environment(cache_size=128)`
each), the AI `Embedder` cache is LRU (`cache_size=1024`, 0 disables),
the route match cache caps at 1024 entries, the Studio log store is a
ring (`max_entries=1000` default), and `spanstack-cache` memory backend
is LRU+TTL. CSV/TSV/JSON export in `spanstack-data` streams row-by-row
to a path/file destination instead of building the whole export in
memory (byte-identical output).

Tuning guidance:

- Prefer tracemalloc diffs over RSS for leak hunting; RSS moves in
  allocator-arena steps and includes the native extension.
- Enable tracemalloc for diagnosis, not permanently in production
  (it adds per-allocation overhead).
- Size caches deliberately: template cache for your template count,
  embedding cache for your working set; watch hit rates via
  `spanstack-cache` stats where applicable.
- Stream large exports/reports to files; avoid materializing whole
  tables/exports as strings in request handlers.
- Workers multiply memory per process: budget RSS × workers, and use
  max-tasks-per-child / supervisor restarts to bound slow growth.
