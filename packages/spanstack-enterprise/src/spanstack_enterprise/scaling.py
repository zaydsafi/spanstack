# Scaling helpers (brief Part 16): config validation, replica routing,
# pool presets, a shared-cache rate limiter, a small local load tester,
# Kubernetes manifest templates and capacity estimation.
#
# Honesty notes: manifests are structural templates (generated, not
# cluster-tested); capacity numbers are arithmetic under stated
# assumptions, not guarantees; the load tester is a bounded local
# sanity tool, not a benchmarking suite.
from __future__ import annotations

import math
import os
import re
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any

__all__ = [
    "DistributedRateLimiter",
    "NoHealthyReplicaError",
    "PoolPresets",
    "ReplicaRouter",
    "capacity_plan",
    "get_pool_preset",
    "kubernetes_manifests",
    "load_test",
    "recommend_workers",
    "validate_scaling_config",
]

_LOCAL_BACKENDS = {"memory", "in-memory", "inmemory", "local", "process", "dict", "none", ""}


# --------------------------------------------------------------------------
# Configuration validation
# --------------------------------------------------------------------------


def _config_value(config: dict[str, Any], *names: str) -> Any:
    for name in names:
        if name in config:
            return config[name]
    return None


def validate_scaling_config(config: dict[str, Any]) -> list[str]:
    """Return scaling issues/warnings for a deployment config dict.

    Recognised keys (aliases in parentheses): ``workers``,
    ``cache_backend`` (``cache``), ``queue_backend`` (``queue``),
    ``session_backend`` (``sessions``), ``stateless_sessions``,
    ``sticky_sessions``, ``secret`` (``secret_key``), ``debug``,
    ``environment`` (``env``). Messages are prefixed ``[error]``,
    ``[warning]`` or ``[info]``; an empty list means no issues found
    by these checks (not a proof the deployment scales).
    """
    issues: list[str] = []
    workers_raw = _config_value(config, "workers", "replicas", "instances")
    try:
        workers = int(workers_raw) if workers_raw is not None else 1
    except (TypeError, ValueError):
        workers = 1
        issues.append(f"[error] workers must be an integer, got {workers_raw!r}")
    if workers < 1:
        issues.append("[error] workers must be at least 1")

    cache_backend = _config_value(config, "cache_backend", "cache")
    queue_backend = _config_value(config, "queue_backend", "queue")
    session_backend = _config_value(config, "session_backend", "sessions")
    stateless = _config_value(config, "stateless_sessions", "stateless")
    if workers > 1:
        if cache_backend is None or str(cache_backend).lower() in _LOCAL_BACKENDS:
            issues.append(
                "[error] workers > 1 requires a shared cache backend "
                "(e.g. redis/memcached/database), not per-process memory: "
                "instances would see different cached values"
            )
        if queue_backend is None or str(queue_backend).lower() in _LOCAL_BACKENDS:
            issues.append(
                "[error] workers > 1 requires a shared queue backend "
                "(e.g. redis/database/broker), not an in-process queue: "
                "jobs enqueued on one instance must be visible to workers"
            )
        if stateless is False or (
            session_backend is not None and str(session_backend).lower() in _LOCAL_BACKENDS
        ):
            issues.append(
                "[error] sessions must be stateless (signed cookies) or "
                "stored in a shared backend when workers > 1; per-process "
                "session memory loses logins between instances"
            )
    if config.get("sticky_sessions"):
        issues.append(
            "[info] sticky sessions are not required when sessions are "
            "stateless/shared; relying on stickiness hides state bugs and "
            "unbalances load -- prefer removing it"
        )
    secret = _config_value(config, "secret", "secret_key", "app_secret")
    if not secret:
        issues.append(
            "[error] no secret configured: set a strong shared secret "
            "(same value on every instance) via environment/secret store"
        )
    elif len(str(secret)) < 16:
        issues.append("[warning] secret is shorter than 16 characters; use a longer random value")
    environment = str(_config_value(config, "environment", "env") or "").lower()
    if config.get("debug"):
        if environment in ("production", "prod"):
            issues.append("[error] debug must be off in production")
        else:
            issues.append("[warning] debug is on; ensure it is off in production")
    return issues


# --------------------------------------------------------------------------
# Replica routing
# --------------------------------------------------------------------------


class NoHealthyReplicaError(RuntimeError):
    """Raised when every replica is unhealthy or marked down."""


class ReplicaRouter:
    """Round-robin over healthy replicas with manual overrides.

    Replicas may be dicts (``{"name": ..., "health": callable, ...}``)
    or objects with ``name``/``health`` attributes. ``health`` is
    called on each pick; returning falsy or raising marks the replica
    unhealthy for that pick. ``mark_unhealthy``/``mark_healthy`` apply
    a manual override (e.g. from a circuit breaker) until cleared.
    ``pick()`` returns the original replica object/dict and raises
    :class:`NoHealthyReplicaError` when none are healthy -- which is
    also the failover behaviour: a down primary is simply skipped.
    """

    def __init__(self, replicas: list[Any]) -> None:
        if not replicas:
            raise ValueError("at least one replica is required")
        self._replicas = list(replicas)
        self._names = [self._name_of(replica, index) for index, replica in enumerate(replicas)]
        if len(set(self._names)) != len(self._names):
            raise ValueError(f"replica names must be unique: {self._names}")
        self._marked_down: set[str] = set()
        self._cursor = 0
        self._lock = threading.Lock()

    @staticmethod
    def _name_of(replica: Any, index: int) -> str:
        name = replica.get("name") if isinstance(replica, dict) else getattr(replica, "name", None)
        return str(name) if name else f"replica-{index}"

    def _is_healthy(self, index: int) -> bool:
        if self._names[index] in self._marked_down:
            return False
        replica = self._replicas[index]
        health = (
            replica.get("health") if isinstance(replica, dict) else getattr(replica, "health", None)
        )
        if health is None:
            return True
        if not callable(health):
            return bool(health)
        try:
            return bool(health())
        except Exception:  # noqa: BLE001 - a failing health check means down
            return False

    def healthy_names(self) -> list[str]:
        return [name for index, name in enumerate(self._names) if self._is_healthy(index)]

    def status(self) -> list[dict[str, Any]]:
        return [
            {
                "name": name,
                "healthy": self._is_healthy(index),
                "marked_down": name in self._marked_down,
            }
            for index, name in enumerate(self._names)
        ]

    def pick(self) -> Any:
        with self._lock:
            total = len(self._replicas)
            for offset in range(total):
                index = (self._cursor + offset) % total
                if self._is_healthy(index):
                    self._cursor = (index + 1) % total
                    return self._replicas[index]
        raise NoHealthyReplicaError(
            f"no healthy replicas (all {len(self._replicas)} down: {self._names})"
        )

    def mark_unhealthy(self, name: str) -> None:
        if name not in self._names:
            raise KeyError(f"unknown replica {name!r}")
        self._marked_down.add(name)

    def mark_healthy(self, name: str) -> None:
        if name not in self._names:
            raise KeyError(f"unknown replica {name!r}")
        self._marked_down.discard(name)


# --------------------------------------------------------------------------
# Pool presets / worker recommendation
# --------------------------------------------------------------------------

_POOL_PRESETS: dict[str, dict[str, Any]] = {
    "small": {
        "pool_size": 5,
        "max_overflow": 5,
        "pool_timeout_seconds": 30,
        "pool_recycle_seconds": 1800,
        "statement_timeout_ms": 5000,
    },
    "medium": {
        "pool_size": 20,
        "max_overflow": 20,
        "pool_timeout_seconds": 30,
        "pool_recycle_seconds": 1800,
        "statement_timeout_ms": 10000,
    },
    "large": {
        "pool_size": 50,
        "max_overflow": 50,
        "pool_timeout_seconds": 60,
        "pool_recycle_seconds": 900,
        "statement_timeout_ms": 30000,
    },
}


def get_pool_preset(name: str) -> dict[str, Any]:
    """Database connection-pool preset (``small``/``medium``/``large``).

    Starting points only: total connections = workers x (pool_size +
    max_overflow) must stay under the database's connection limit.
    """
    try:
        return dict(_POOL_PRESETS[name.lower()])
    except KeyError:
        raise ValueError(
            f"Unknown pool preset {name!r}; expected one of {sorted(_POOL_PRESETS)}"
        ) from None


class PoolPresets:
    """Namespace wrapper around :func:`get_pool_preset`."""

    presets = _POOL_PRESETS

    @staticmethod
    def get(name: str) -> dict[str, Any]:
        return get_pool_preset(name)

    @staticmethod
    def names() -> list[str]:
        return sorted(_POOL_PRESETS)


def recommend_workers(cpu_count: int | None = None, workload: str = "io") -> int:
    """Heuristic worker count for one host.

    ``io`` (typical web app waiting on DB/network): ``2*cpu + 1``,
    capped at 32. ``cpu`` (compute-bound): one per core. ``mixed``:
    ``cpu + 1``. Memory per worker and downstream connection limits
    usually bind first -- measure before trusting this.
    """
    cpus = cpu_count if cpu_count is not None else (os.cpu_count() or 1)
    cpus = max(1, int(cpus))
    kind = workload.lower()
    if kind == "cpu":
        return cpus
    if kind == "mixed":
        return cpus + 1
    if kind == "io":
        return min(32, 2 * cpus + 1)
    raise ValueError(f"Unknown workload {workload!r}; expected 'io', 'cpu' or 'mixed'")


# --------------------------------------------------------------------------
# Distributed rate limiter (shared cache, fixed window)
# --------------------------------------------------------------------------


class DistributedRateLimiter:
    """Fixed-window rate limiter backed by a shared cache.

    The cache is duck-typed ``get``/``set`` with optional
    ``increment(key, amount, ttl=...)`` (spanstack-cache's ``Cache`` has
    it). When ``increment`` exists it is used -- atomicity then depends
    on the backend (spanstack-cache memory/file/SQLite backends lock or
    transact; a network backend must provide atomic increment for the
    limit to hold exactly across processes). Without ``increment`` the
    get/set path has a read-modify-write race: concurrent callers can
    under-count, so the effective limit is approximate. Two limiter
    instances sharing one cache share one limit (the point of the
    class); instances with separate in-process caches do not.

    Fixed windows allow up to 2x the limit across a window boundary;
    use a sliding-window/token-bucket limiter if that matters.
    """

    def __init__(
        self,
        cache: Any,
        limit: int,
        window_seconds: float,
        prefix: str = "ratelimit",
    ) -> None:
        if limit < 1:
            raise ValueError("limit must be at least 1")
        if window_seconds <= 0:
            raise ValueError("window_seconds must be positive")
        self.cache = cache
        self.limit = int(limit)
        self.window_seconds = float(window_seconds)
        self.prefix = prefix

    def _window(self, now: float | datetime | None) -> tuple[float, float]:
        if now is None:
            moment = time.time()
        elif isinstance(now, datetime):
            moment = now.timestamp()
        else:
            moment = float(now)
        start = math.floor(moment / self.window_seconds) * self.window_seconds
        return start, start + self.window_seconds

    def allow(self, key: str, now: float | datetime | None = None) -> tuple[bool, int, float]:
        """Record one attempt; return ``(allowed, remaining, reset_at)``.

        Every attempt counts, including rejected ones. ``reset_at`` is
        the epoch time the current window ends.
        """
        start, reset_at = self._window(now)
        cache_key = f"{self.prefix}:{key}:{int(start)}"
        ttl = max(1.0, reset_at - (time.time() if now is None else self._moment(now)))
        count = self._increment(cache_key, ttl)
        allowed = count <= self.limit
        remaining = max(0, self.limit - int(count))
        return allowed, remaining, reset_at

    @staticmethod
    def _moment(now: float | datetime) -> float:
        return now.timestamp() if isinstance(now, datetime) else float(now)

    def _increment(self, cache_key: str, ttl: float) -> float:
        increment = getattr(self.cache, "increment", None)
        if callable(increment):
            try:
                return float(increment(cache_key, 1, ttl=ttl))
            except TypeError:
                return float(increment(cache_key))
        current = self.cache.get(cache_key, 0) or 0
        count = float(current) + 1
        try:
            self.cache.set(cache_key, count, ttl=ttl)
        except TypeError:
            self.cache.set(cache_key, count)
        return count

    def peek(self, key: str, now: float | datetime | None = None) -> int:
        """Current count in the window without recording an attempt."""
        start, _ = self._window(now)
        value = self.cache.get(f"{self.prefix}:{key}:{int(start)}", 0) or 0
        return int(float(value))


# --------------------------------------------------------------------------
# Small local load test
# --------------------------------------------------------------------------


def _percentile(sorted_values: list[float], fraction: float) -> float:
    if not sorted_values:
        return 0.0
    index = min(len(sorted_values) - 1, max(0, math.ceil(fraction * len(sorted_values)) - 1))
    return sorted_values[index]


def load_test(
    url_or_callable: str | Callable[[], Any],
    requests: int = 100,
    concurrency: int = 10,
    timeout: float = 5.0,
) -> dict[str, Any]:
    """Bounded local load test against a callable or a URL (GET).

    A callable is invoked with no arguments from worker threads; a
    return value with ``status_code >= 400`` counts as an error, as
    does raising. Requests are capped at 10,000 and concurrency at
    100 -- this is a sanity tool, not a benchmark suite, and results
    from one machine do not predict production behaviour.
    """
    total_requests = min(10_000, max(1, int(requests)))
    workers = min(100, max(1, int(concurrency)))

    def run_once() -> None:
        if callable(url_or_callable):
            result = url_or_callable()
            status = getattr(result, "status_code", None)
            if isinstance(status, int) and status >= 400:
                raise RuntimeError(f"HTTP {status}")
        else:
            request = urllib.request.Request(str(url_or_callable), method="GET")
            with urllib.request.urlopen(request, timeout=timeout) as response:
                response.read()
                if response.status >= 400:
                    raise RuntimeError(f"HTTP {response.status}")

    latencies: list[float] = []
    errors: list[str] = []
    lock = threading.Lock()

    def timed() -> None:
        started = time.perf_counter()
        try:
            run_once()
        except Exception as exc:  # noqa: BLE001 - counted, not raised
            with lock:
                errors.append(str(exc) or type(exc).__name__)
        finally:
            with lock:
                latencies.append((time.perf_counter() - started) * 1000.0)

    started_at = time.perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(lambda _: timed(), range(total_requests)))
    duration = max(time.perf_counter() - started_at, 1e-9)
    latencies.sort()
    return {
        "requests": total_requests,
        "concurrency": workers,
        "errors": len(errors),
        "error_samples": errors[:5],
        "duration_seconds": round(duration, 4),
        "throughput_rps": round(total_requests / duration, 2),
        "latency_ms": {
            "min": round(latencies[0], 3) if latencies else 0.0,
            "mean": round(sum(latencies) / len(latencies), 3) if latencies else 0.0,
            "p50": round(_percentile(latencies, 0.50), 3),
            "p95": round(_percentile(latencies, 0.95), 3),
            "p99": round(_percentile(latencies, 0.99), 3),
            "max": round(latencies[-1], 3) if latencies else 0.0,
        },
    }


# --------------------------------------------------------------------------
# Kubernetes manifest templates
# --------------------------------------------------------------------------


def kubernetes_manifests(
    app_name: str,
    image: str,
    replicas: int = 3,
    port: int = 8000,
    namespace: str = "default",
) -> dict[str, str]:
    """Structural Kubernetes YAML templates (NOT cluster-tested).

    Returns ``{deployment, service, hpa, configmap}`` YAML strings.
    Probes hit ``/health/live`` and ``/health/ready`` -- the app must
    serve those. No secret values are embedded: ``SECRET_KEY`` is
    referenced from a ``<app>-secret`` Secret you create separately,
    and non-secret config comes from the ConfigMap. Review resources,
    image tags and namespaces before applying anywhere real.
    """
    if not re.fullmatch(r"[a-z0-9]([-a-z0-9]*[a-z0-9])?", app_name):
        raise ValueError(f"app_name must be a DNS label, got {app_name!r}")
    if replicas < 1:
        raise ValueError("replicas must be at least 1")
    header = (
        "# Generated by Spanstack scaling helpers: structural template,\n"
        "# NOT cluster-tested. Review before applying.\n"
    )
    deployment = (
        header
        + f"""apiVersion: apps/v1
kind: Deployment
metadata:
  name: {app_name}
  namespace: {namespace}
  labels:
    app: {app_name}
spec:
  replicas: {replicas}
  selector:
    matchLabels:
      app: {app_name}
  template:
    metadata:
      labels:
        app: {app_name}
    spec:
      containers:
        - name: {app_name}
          image: {image}
          ports:
            - containerPort: {port}
          envFrom:
            - configMapRef:
                name: {app_name}-config
          env:
            - name: SECRET_KEY
              valueFrom:
                secretKeyRef:
                  name: {app_name}-secret
                  key: secret-key
          resources:
            requests:
              cpu: "250m"
              memory: "256Mi"
            limits:
              cpu: "1000m"
              memory: "512Mi"
          livenessProbe:
            httpGet:
              path: /health/live
              port: {port}
            initialDelaySeconds: 10
            periodSeconds: 10
          readinessProbe:
            httpGet:
              path: /health/ready
              port: {port}
            initialDelaySeconds: 5
            periodSeconds: 5
          securityContext:
            runAsNonRoot: true
            allowPrivilegeEscalation: false
            capabilities:
              drop: ["ALL"]
"""
    )
    service = (
        header
        + f"""apiVersion: v1
kind: Service
metadata:
  name: {app_name}
  namespace: {namespace}
  labels:
    app: {app_name}
spec:
  type: ClusterIP
  selector:
    app: {app_name}
  ports:
    - name: http
      port: 80
      targetPort: {port}
"""
    )
    hpa = (
        header
        + f"""apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  name: {app_name}
  namespace: {namespace}
spec:
  scaleTargetRef:
    apiVersion: apps/v1
    kind: Deployment
    name: {app_name}
  minReplicas: {replicas}
  maxReplicas: {replicas * 3}
  metrics:
    - type: Resource
      resource:
        name: cpu
        target:
          type: Utilization
          averageUtilization: 70
"""
    )
    configmap = (
        header
        + f"""apiVersion: v1
kind: ConfigMap
metadata:
  name: {app_name}-config
  namespace: {namespace}
data:
  APP_ENV: "production"
  PORT: "{port}"
  LOG_LEVEL: "info"
  # Non-secret configuration only. Secrets belong in a Secret
  # (referenced by the Deployment), never in this ConfigMap.
"""
    )
    return {
        "deployment": deployment,
        "service": service,
        "hpa": hpa,
        "configmap": configmap,
    }


# --------------------------------------------------------------------------
# Capacity estimation
# --------------------------------------------------------------------------


def capacity_plan(
    users: int,
    requests_per_user_day: float,
    avg_response_ms: float,
    *,
    peak_factor: float = 3.0,
    target_utilization: float = 0.7,
    requests_per_worker_second: float | None = None,
    avg_response_kb: float | None = None,
) -> dict[str, Any]:
    """Estimate request volume and worker count under stated assumptions.

    Arithmetic, not a guarantee: average RPS spreads the day evenly,
    peak RPS multiplies by ``peak_factor``, in-flight concurrency uses
    Little's law (``peak_rps x response_time``), and workers assume
    each handles ``requests_per_worker_second`` -- defaulting to one
    in-flight request at a time (``1000 / avg_response_ms``) -- at
    ``target_utilization`` headroom. Real capacity depends on the
    database, payloads, caching and traffic shape; load-test to verify.
    """
    if users < 0 or requests_per_user_day < 0:
        raise ValueError("users and requests_per_user_day must be non-negative")
    if avg_response_ms <= 0:
        raise ValueError("avg_response_ms must be positive")
    if peak_factor < 1:
        raise ValueError("peak_factor must be at least 1")
    if not 0 < target_utilization <= 1:
        raise ValueError("target_utilization must be in (0, 1]")
    total_per_day = users * requests_per_user_day
    average_rps = total_per_day / 86_400
    peak_rps = average_rps * peak_factor
    concurrency = peak_rps * (avg_response_ms / 1000.0)
    per_worker = requests_per_worker_second or (1000.0 / avg_response_ms)
    workers = math.ceil(peak_rps / (per_worker * target_utilization)) if peak_rps else 0
    assumptions = [
        f"{users} users x {requests_per_user_day} requests/day = {total_per_day:,.0f} requests/day",
        f"peak traffic is {peak_factor}x the daily average",
        f"average response time {avg_response_ms} ms",
        f"one worker sustains {per_worker:.2f} requests/second"
        + ("" if requests_per_worker_second else " (one in-flight request at a time)"),
        f"workers sized at {target_utilization:.0%} target utilization",
        "estimate only -- verify with a load test against realistic data",
    ]
    plan: dict[str, Any] = {
        "users": users,
        "requests_per_day": total_per_day,
        "average_rps": round(average_rps, 3),
        "peak_rps": round(peak_rps, 3),
        "peak_concurrency": round(concurrency, 2),
        "requests_per_worker_second": round(per_worker, 3),
        "estimated_workers": max(workers, 1) if total_per_day else 0,
        "assumptions": assumptions,
    }
    if avg_response_kb is not None:
        plan["egress_gb_per_day"] = round(total_per_day * avg_response_kb / 1_000_000, 3)
        assumptions.append(f"average response size {avg_response_kb} KB")
    return plan
