# PWA (`spanstack-pwa`, 0.16.0-alpha)

Progressive Web App helpers for Spanstack. Stdlib-only; no network I/O.

```python
from spanstack_pwa import (
    Icon,
    Manifest,
    generate_service_worker,
    head_tags,
    offline_page,
    generate_vapid_keys,
    parse_subscription,
    PushMessage,
    MockPushSender,
)

manifest = Manifest(
    name="Spanstack Tasks",
    short_name="Tasks",
    icons=[
        Icon("/icons/192.png", "192x192"),
        Icon("/icons/512.png", "512x512", purpose="any maskable"),
    ],
)
manifest.to_json()  # serve as /manifest.webmanifest
manifest.warnings()  # installability hints ([] = installable)

sw_js = generate_service_worker(version="v2", precache_urls=("/", "/app.css"))
head = head_tags(app_name="Tasks")  # <head> install metadata
offline = offline_page()  # branded offline fallback page

keys = generate_vapid_keys()  # P-256; keys.public_key goes to the browser
subscription = parse_subscription(request_json)  # browser PushSubscription.toJSON()
sender = MockPushSender()  # tests/dev; implement PushSender for real delivery
result = sender.send(subscription, PushMessage(title="Hello", body="World", url="/inbox"))
```

- **Manifest**: validated `Manifest`/`Icon` (display, orientation, hex
  colors, start_url within scope, icon sizes/purposes), `to_dict`/`to_json`,
  `warnings()`/`installable`, plus `validate_manifest(dict)` for untrusted JSON.
- **Service worker**: `generate_service_worker(ServiceWorkerConfig(...))` —
  versioned caches, precache + offline fallback, network-first pages,
  cache-first `/static/`+`/assets/`, stale-while-revalidate for other
  same-origin GETs, API/non-GET/cross-origin never cached, optional
  `skipWaiting`/`clients.claim`/navigation preload, push +
  notification-click handlers. `register_service_worker_snippet()` and
  `install_prompt_snippet(button_id)` emit the page-side scripts.
- **Push/VAPID**: pure-stdlib P-256 key generation (`VapidKeyPair`,
  base64url + SEC1/SPKI PEM), public-key curve validation, ES256 VAPID JWT
  + `Authorization` header, subscription parsing/validation, payload-size
  checked `PushMessage`, `build_push_request()`, `MockPushSender`.

Limits: the EC math is not constant-time (prefer an audited crypto library
for high-value production keys); RFC 8291 `aes128gcm` payload encryption
and HTTP delivery are the `PushSender` implementation's job —
`build_push_request()` returns final headers with the plaintext JSON
payload flagged `payload_encrypted=False`. Icons must be real files you
serve; this package does not generate icon images.
