"""Spanstack PWA: manifest, service worker, install metadata, Web Push."""

from spanstack_pwa.head import head_tags, install_prompt_snippet
from spanstack_pwa.manifest import (
    Icon,
    Manifest,
    manifest_json,
    validate_color,
    validate_manifest,
)
from spanstack_pwa.push import (
    MAX_PAYLOAD_BYTES,
    MockPushSender,
    PushMessage,
    PushResult,
    PushSender,
    PushSubscription,
    VapidKeyPair,
    b64url_decode,
    b64url_encode,
    build_push_request,
    generate_vapid_keys,
    parse_public_key,
    parse_subscription,
    subscription_fingerprint,
    validate_vapid_public_key,
    vapid_authorization_header,
    vapid_jwt,
    verify_signature,
)
from spanstack_pwa.service_worker import (
    OfflinePage,
    ServiceWorkerConfig,
    generate_service_worker,
    offline_page,
    register_service_worker_snippet,
)

__version__ = "0.25.0-alpha"

__all__ = [
    "MAX_PAYLOAD_BYTES",
    "Icon",
    "Manifest",
    "MockPushSender",
    "OfflinePage",
    "PushMessage",
    "PushResult",
    "PushSender",
    "PushSubscription",
    "ServiceWorkerConfig",
    "VapidKeyPair",
    "__version__",
    "b64url_decode",
    "b64url_encode",
    "build_push_request",
    "generate_service_worker",
    "generate_vapid_keys",
    "head_tags",
    "install_prompt_snippet",
    "manifest_json",
    "offline_page",
    "parse_public_key",
    "parse_subscription",
    "register_service_worker_snippet",
    "subscription_fingerprint",
    "validate_color",
    "validate_manifest",
    "validate_vapid_public_key",
    "vapid_authorization_header",
    "vapid_jwt",
    "verify_signature",
]
