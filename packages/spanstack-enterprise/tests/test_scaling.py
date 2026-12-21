import pytest
from spanstack_enterprise.scaling import (
    DistributedRateLimiter,
    NoHealthyReplicaError,
    PoolPresets,
    ReplicaRouter,
    capacity_plan,
    get_pool_preset,
    kubernetes_manifests,
    load_test,
    recommend_workers,
    validate_scaling_config,
)


def test_validate_scaling_config_flags_local_backends():
    issues = validate_scaling_config(
        {
            "workers": 4,
            "cache_backend": "memory",
            "queue_backend": "memory",
            "session_backend": "memory",
            "debug": True,
            "environment": "production",
        }
    )
    text = "\n".join(issues)
    assert "shared cache" in text
    assert "shared queue" in text
    assert "stateless" in text
    assert "no secret" in text
    assert "debug must be off" in text


def test_validate_scaling_config_clean_and_sticky_note():
    issues = validate_scaling_config(
        {
            "workers": 4,
            "cache_backend": "redis",
            "queue_backend": "redis",
            "stateless_sessions": True,
            "secret": "x" * 32,
            "debug": False,
            "environment": "production",
        }
    )
    assert issues == []
    issues = validate_scaling_config(
        {
            "workers": 2,
            "cache_backend": "redis",
            "queue_backend": "redis",
            "secret": "x" * 32,
            "sticky_sessions": True,
        }
    )
    assert any("sticky sessions are not required" in issue for issue in issues)
    # Single worker with local backends is fine.
    assert (
        validate_scaling_config({"workers": 1, "cache_backend": "memory", "secret": "x" * 32}) == []
    )


def test_replica_router_round_robin_and_failover():
    health = {"a": True, "b": True, "c": True}
    router = ReplicaRouter([{"name": name, "health": (lambda n=name: health[n])} for name in "abc"])
    assert [router.pick()["name"] for _ in range(3)] == ["a", "b", "c"]
    health["a"] = False  # primary down -> failover skips it
    picks = [router.pick()["name"] for _ in range(4)]
    assert "a" not in picks
    router.mark_unhealthy("b")
    assert router.pick()["name"] == "c"
    router.mark_healthy("b")
    health["c"] = False
    assert router.pick()["name"] == "b"
    health["b"] = False
    with pytest.raises(NoHealthyReplicaError):
        router.pick()
    with pytest.raises(KeyError):
        router.mark_unhealthy("nope")


def test_pool_presets_and_recommend_workers():
    assert get_pool_preset("small")["pool_size"] == 5
    assert PoolPresets.get("large")["pool_size"] > PoolPresets.get("medium")["pool_size"]
    preset = get_pool_preset("medium")
    preset["pool_size"] = 999  # copy: mutating must not leak
    assert get_pool_preset("medium")["pool_size"] != 999
    with pytest.raises(ValueError):
        get_pool_preset("huge")
    assert recommend_workers(4, "io") == 9
    assert recommend_workers(4, "cpu") == 4
    assert recommend_workers(4, "mixed") == 5
    assert recommend_workers(64, "io") == 32
    with pytest.raises(ValueError):
        recommend_workers(4, "bogus")


class DictCache:
    """Minimal get/set cache without increment (race-caveat path)."""

    def __init__(self):
        self.data = {}

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value, ttl=None):
        self.data[key] = value


def test_rate_limiter_shared_across_two_instances():
    from spanstack_cache import Cache, MemoryBackend

    cache = Cache(MemoryBackend(), default_ttl=60)
    first = DistributedRateLimiter(cache, limit=3, window_seconds=60)
    second = DistributedRateLimiter(cache, limit=3, window_seconds=60)
    now = 1_700_000_040.0  # aligned inside a 60s window
    results = [limiter.allow("user-1", now=now) for limiter in (first, second, first)]
    assert [allowed for allowed, _, _ in results] == [True, True, True]
    assert [remaining for _, remaining, _ in results] == [2, 1, 0]
    allowed, remaining, reset_at = second.allow("user-1", now=now)
    assert allowed is False and remaining == 0
    assert reset_at > now
    # A different key and the next window are unaffected.
    assert first.allow("user-2", now=now)[0] is True
    assert first.allow("user-1", now=reset_at + 1)[0] is True


def test_rate_limiter_get_set_fallback():
    cache = DictCache()
    limiter = DistributedRateLimiter(cache, limit=2, window_seconds=10)
    assert limiter.allow("k", now=100.0)[:2] == (True, 1)
    assert limiter.allow("k", now=101.0)[:2] == (True, 0)
    assert limiter.allow("k", now=102.0)[0] is False
    assert limiter.peek("k", now=102.0) == 3


def test_kubernetes_manifests():
    manifests = kubernetes_manifests(
        "my-app", "registry.example.com/my-app:1.2.3", replicas=3, port=8000
    )
    assert set(manifests) == {"deployment", "service", "hpa", "configmap"}
    deployment = manifests["deployment"]
    assert "replicas: 3" in deployment
    assert "/health/live" in deployment and "/health/ready" in deployment
    assert "registry.example.com/my-app:1.2.3" in deployment
    assert "secretKeyRef" in deployment
    assert "NOT cluster-tested" in deployment
    assert "targetPort: 8000" in manifests["service"]
    assert "minReplicas: 3" in manifests["hpa"]
    assert "maxReplicas: 9" in manifests["hpa"]
    # No secret values anywhere: only references / non-secret config.
    combined = "\n".join(manifests.values())
    assert "SECRET_KEY:" not in combined.replace("name: SECRET_KEY", "")
    assert "password" not in combined.lower()
    with pytest.raises(ValueError):
        kubernetes_manifests("Bad_Name", "img")


def test_capacity_plan_math():
    plan = capacity_plan(users=10_000, requests_per_user_day=100, avg_response_ms=100)
    assert plan["requests_per_day"] == 1_000_000
    assert plan["average_rps"] == pytest.approx(11.574, abs=0.01)
    assert plan["peak_rps"] == pytest.approx(34.722, abs=0.01)
    assert plan["peak_concurrency"] == pytest.approx(3.472, abs=0.01)
    # per-worker 10 rps at 70% -> ceil(34.722 / 7) = 5
    assert plan["estimated_workers"] == 5
    assert plan["assumptions"]
    explicit = capacity_plan(1000, 10, 50, requests_per_worker_second=100, avg_response_kb=20)
    assert explicit["egress_gb_per_day"] == pytest.approx(0.2)
    with pytest.raises(ValueError):
        capacity_plan(100, 10, 0)


def test_load_test_callable_small():
    calls = {"count": 0}

    def handler():
        calls["count"] += 1
        if calls["count"] % 10 == 0:
            raise RuntimeError("boom")
        return {"ok": True}

    result = load_test(handler, requests=50, concurrency=5)
    assert result["requests"] == 50
    assert result["errors"] == 5
    assert result["throughput_rps"] > 0
    assert result["latency_ms"]["p95"] >= result["latency_ms"]["p50"]
    assert result["latency_ms"]["max"] >= result["latency_ms"]["min"]

    class Response:
        status_code = 503

    result = load_test(lambda: Response(), requests=10, concurrency=2)
    assert result["errors"] == 10
