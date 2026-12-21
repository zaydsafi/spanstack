"""Deterministic hash bucketing for experiments and flag rollouts."""

from __future__ import annotations

import hashlib

from .errors import InvalidExperimentError


def hash_bucket(key: str, unit_id: str, *, salt: str = "") -> float:
    """Stable bucket in ``[0, 1)`` for ``unit_id`` under ``key``.

    SHA-256 of ``salt|key|unit_id``; the first 8 bytes as a fraction of
    2**64. The same inputs always give the same bucket — across processes,
    restarts and machines — so assignment needs no stored state. Changing
    ``salt`` reshuffles everyone (use it to re-randomize a relaunched test).
    """
    if not key:
        raise InvalidExperimentError("key must be non-empty")
    if unit_id is None or str(unit_id) == "":
        raise InvalidExperimentError("unit_id must be non-empty")
    material = f"{salt}|{key}|{unit_id}"
    digest = hashlib.sha256(material.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") / 2**64


def in_rollout(key: str, unit_id: str, percentage: float, *, salt: str = "") -> bool:
    """True when ``unit_id`` falls in the first ``percentage`` of buckets.

    Monotonic: raising the percentage only ever adds units, never removes
    ones already included.
    """
    if not 0.0 <= percentage <= 100.0:
        raise InvalidExperimentError("percentage must be between 0 and 100")
    if percentage == 0.0:
        return False
    if percentage == 100.0:
        return True
    return hash_bucket(key, unit_id, salt=salt) < percentage / 100.0
