# ADR 0003: Python orchestration, Rust optional acceleration

- Status: Accepted (Phase 1 foundation; still current at 0.24)
- Related: [../../architecture.md](../../architecture.md),
  [../../support-policy.md](../../support-policy.md)

## Context

Spanstack needs fast iteration and a huge surface area (82 Python
packages at 0.24) with zero runtime dependencies, plus credible
performance where it matters. Requiring a Rust toolchain for every
user would block adoption and complicate installation, especially
before any published wheels exist.

## Decision

**Python is the orchestration and implementation language** for the
framework (stdlib-first, ASGI). **Rust is optional acceleration**:
native crates (`native/crates/*`, PyO3/maturin) provide utilities
behind `spanstack_runtime`, and **every native function has an
identical Python fallback**. `SPANSTACK_DISABLE_NATIVE=1` forces
the fallback; a stale/missing native build degrades per-function
instead of failing. Benchmarks report wins and losses; neither
implementation is assumed faster.

## Consequences

- `uv sync` + Python is enough to run everything; Rust/Node are
  opt-in for acceleration, SDK tests, and frontend builds.
- Parity tests between native and fallback are a standing cost —
  accepted, because correctness must not depend on the toolchain.
- No prebuilt wheels are published; native use today means building
  from source. Declaring an MSRV and wheel matrix is pre-1.0 work.
- Not claimed: native/JIT/WASM backends for the `.spans` language
  (Planned), or any fastest-framework performance claim.

## Alternatives considered

- Rust core with Python bindings as the only path: rejected —
  installation friction and slower feature iteration.
- Pure Python with no native option: rejected — some utilities
  measurably benefit, and the native path proves the FFI story.
