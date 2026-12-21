# Spanstack Benchmarks — Methodology

The benchmark suite lives in `benchmarks/` and exists to replace
guesses with measurements. It is a development tool, not a marketing
asset: results are reported with machine specs, methodology and
caveats, losses are stated as plainly as wins, and **no claim is made
that Spanstack is faster than any other framework**.

## Running

From the repository root (the suite is located from the current
directory upwards, or via `SPANSTACK_BENCH_DIR`):

```bash
spanstack bench                     # all suites, full counts
spanstack bench http json native    # selected suites
spanstack bench --quick             # reduced counts, smoke run
spanstack bench --json results.json # raw JSON (gitignored; do not commit dumps)
spanstack bench --results-md benchmarks/RESULTS.md
python -m benchmarks --quick     # same thing without the CLI
```

Suites: `http` (in-process ASGI + real-socket dev server at
concurrency 1/10/50), `routing` (10/100/1000 routes, cache warm and
cold), `json` (encode/decode, small/medium/large, stdlib vs native vs
fallback), `native` (slugify/CSV/cosine/top-k/groupby/compression/
html-escape/base64/crc32/checksum, native vs Python fallback),
`template`, `validation`, `orm` (SQLite), `language` (fib/loop/
constant-heavy/classes, optimizer on vs off), `ai` (local embeddings
+ RAG retrieval), `data` (groupby/pivot), `queue` (memory+SQLite
dispatch, end-to-end work), `cache` (memory+SQLite get/set).

A full run is bounded to a few minutes on a small machine; `--quick`
divides iteration counts by roughly ten.

## Methodology

- **Warmup** before timing, then several **repetitions** per
  benchmark (5 full / 3 quick for micro benchmarks).
- Micro/throughput benchmarks time a batch of iterations per
  repetition; reported p50/p95/p99 are over the per-repetition mean
  per-op times, i.e. they describe run-to-run spread, not
  individual-call latency. HTTP rows collect true per-request
  latencies. Throughput is always ops / wall time, so it stays
  correct under concurrency.
- **Peak memory** is measured in a separate untimed run under
  `tracemalloc` (plus RSS before/after), so tracing overhead never
  pollutes timings.
- **Machine specs** (date, OS, CPU model/cores, RAM, Python, Rust,
  native extension version) are captured with every run and printed
  in the report.
- Native-vs-fallback pairs run identical inputs in the same process,
  calling the Rust function and its `_fallback_*` twin directly.
  The native extension should be a **release** build
  (`maturin develop --release ...`); a debug build's numbers are
  meaningless for comparison. RESULTS.md records the native version;
  check your build profile before trusting a local run.
- Inputs are deterministic (fixed seeds) so runs are comparable.

## Interpreting results

- Numbers describe the machine and moment that produced them.
  Shared/virtualized CPUs are noisy; treat differences under ~10%
  as inconclusive and re-run before concluding anything.
- The dev server is the stdlib ThreadingHTTPServer (GIL-bound,
  thread per connection). Socket rows measure that dev server on
  loopback, not a production ASGI deployment.
- SQLite rows are in-memory or local-file; they say nothing about
  networked databases.
- AI rows use the deterministic local provider (hashed embeddings,
  extractive RAG), not a real model.
- Language rows include parse + optimize + interpret per run.
- Where the Python fallback beats the native code (stdlib C
  implementations, PyO3 conversion costs), RESULTS.md says so.
  "Native" is not automatically "faster"; measure before choosing.

## External-framework comparison

**Not run.** Django/FastAPI/Flask/Starlette are not installed in this
environment, so no comparison numbers exist and none are claimed.
The harness can time any ASGI app the same way (`bench_latencies`
over a test client or socket loop) once those frameworks are
installed in a comparable environment: same machine, same payload,
same concurrency, each framework's production server, equivalent
middleware/features. Until that is done properly, any "faster than
X" statement would be invented, and this project does not invent
benchmarks.
