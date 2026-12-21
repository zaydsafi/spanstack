"""Privacy modes: IP anonymization, Do-Not-Track, cookieless visitor ids."""

from __future__ import annotations

import hashlib
import ipaddress
from dataclasses import dataclass
from datetime import UTC, datetime

from .errors import PrivacyError


def anonymize_ip(ip: str, *, ipv4_keep_octets: int = 3, ipv6_keep_bits: int = 48) -> str:
    """Zero the host part of an IP address.

    IPv4 keeps the first ``ipv4_keep_octets`` octets (default /24, so
    ``203.0.113.87`` becomes ``203.0.113.0``). IPv6 keeps the first
    ``ipv6_keep_bits`` bits (default /48). IPv4-mapped IPv6 addresses are
    anonymized as IPv4. Raises :class:`PrivacyError` for invalid input.
    """
    if not 0 <= ipv4_keep_octets <= 4:
        raise PrivacyError("ipv4_keep_octets must be between 0 and 4")
    if not 0 <= ipv6_keep_bits <= 128:
        raise PrivacyError("ipv6_keep_bits must be between 0 and 128")
    try:
        address = ipaddress.ip_address(ip.strip())
    except ValueError as exc:
        raise PrivacyError(f"invalid IP address: {ip!r}") from exc
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    if isinstance(address, ipaddress.IPv4Address):
        keep_bits = ipv4_keep_octets * 8
        total_bits = 32
    else:
        keep_bits = ipv6_keep_bits
        total_bits = 128
    if keep_bits == 0:
        masked = 0
    else:
        mask = ((1 << keep_bits) - 1) << (total_bits - keep_bits)
        masked = int(address) & mask
    return str(type(address)(masked))


def parse_dnt(value: str | bool | None) -> bool:
    """Interpret a ``DNT`` header value (``"1"``/``"true"`` mean do-not-track)."""
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    return value.strip().lower() in {"1", "true", "yes"}


def cookieless_visitor_id(
    ip: str,
    user_agent: str,
    *,
    salt: str,
    at: datetime | None = None,
    rotation_seconds: int = 86_400,
) -> str:
    """Derive a rotating, non-reversible visitor id without any cookie.

    The id is ``sha256(salt | window | ip | user_agent)`` truncated to 32 hex
    chars, where ``window`` is the start of the current ``rotation_seconds``
    epoch window (default: daily). The same visitor therefore gets a stable
    id inside one window and an unlinkable one in the next. The raw IP and
    user agent are inputs to the hash only; they are not stored by the
    tracker in cookieless mode. ``salt`` must be a server-side secret —
    without it the id space (IP + UA) is small enough to brute-force.
    """
    if not salt:
        raise PrivacyError("cookieless mode requires a non-empty salt")
    if rotation_seconds <= 0:
        raise PrivacyError("rotation_seconds must be positive")
    moment = at or datetime.now(UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    window = int(moment.timestamp()) // rotation_seconds
    material = f"{salt}|{window}|{ip.strip()}|{user_agent.strip()}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:32]


@dataclass(frozen=True)
class PrivacyConfig:
    """Privacy behaviour applied by :class:`~spanstack_analytics.Analytics`.

    Defaults are the privacy-preserving ones: IPs anonymized, DNT respected,
    cookies allowed (caller supplies ``visitor_id``). Set ``cookieless=True``
    (with a secret ``salt``) to derive visitor ids from IP + user agent
    instead of storing any identifier on the client.
    """

    anonymize_ips: bool = True
    ipv4_keep_octets: int = 3
    ipv6_keep_bits: int = 48
    respect_dnt: bool = True
    cookieless: bool = False
    salt: str = ""
    rotation_seconds: int = 86_400

    def __post_init__(self) -> None:
        if self.cookieless and not self.salt:
            raise PrivacyError("cookieless mode requires a non-empty salt")
        if self.rotation_seconds <= 0:
            raise PrivacyError("rotation_seconds must be positive")

    def should_track(self, dnt: str | bool | None) -> bool:
        """False when DNT is signalled and this config respects it."""
        return not (self.respect_dnt and parse_dnt(dnt))

    def process_ip(self, ip: str | None) -> str | None:
        """Anonymize ``ip`` if enabled; ``None`` passes through."""
        if ip is None:
            return None
        if not self.anonymize_ips:
            return ip
        return anonymize_ip(
            ip, ipv4_keep_octets=self.ipv4_keep_octets, ipv6_keep_bits=self.ipv6_keep_bits
        )

    def visitor_id_for(self, ip: str, user_agent: str, at: datetime | None = None) -> str:
        """Cookieless rotating id for a request (see :func:`cookieless_visitor_id`)."""
        return cookieless_visitor_id(
            ip, user_agent, salt=self.salt, at=at, rotation_seconds=self.rotation_seconds
        )
