# Media library (`spanstack-media`)

Status: **TESTED** (0.21.0-alpha). Package README is the source; mirrored here.

Media asset registry for Spanstack: asset metadata (filename, MIME type,
size, SHA-256 checksum, optional dimensions), folders/tags, variant
*plans*, usage tracking with delete protection, alt-text/accessibility
checks, checksum dedupe, search/filter, and a duck-typed storage backend
protocol (`put`/`get`/`delete`) with an in-memory implementation.
Stdlib only, no network, no persistence.

```python
from spanstack_media import InMemoryStorage, MediaLibrary

library = MediaLibrary(storage=InMemoryStorage())
asset = library.register(
    "hero.jpg",
    "image/jpeg",
    data=b"...bytes...",
    width=3200,
    height=1800,
    folder="blog/2026",
    tags=["Hero"],
    alt_text="Team reviewing the new dashboard",
    plan_variants=True,
)
asset.variants  # thumbnail/medium/large descriptors (planned, not rendered)
library.attach(asset.id, "post", "42", role="hero")
library.unused_assets()  # assets attached to nothing
library.delete(asset.id)  # raises AssetInUseError while attached
library.audit_accessibility()  # {asset_id: (AltTextIssue, ...)}
library.search("hero", mime_prefix="image/", tag="hero")
```

Re-registering identical bytes returns the existing asset (dedupe by
checksum; pass `dedupe=False` to raise instead). Assets can also be
registered metadata-only with `size=` + `checksum=` and no bytes.

## Honest limits

- **No image processing.** Variant support is descriptors/plans only
  (target dimensions + suggested storage key); nothing decodes, resizes
  or transcodes. Dimensions are caller-supplied, never probed from bytes.
- **In-memory registry.** Metadata, folders and usages live in the
  process; there is no database persistence, and `InMemoryStorage` loses
  bytes on restart. Real deployments plug their own storage backend
  (any object with `put`/`get`/`delete`) and persist metadata elsewhere.
- Alt-text checks are heuristics (missing, filename-as-alt, length,
  redundant prefix, decorative-with-alt) — they cannot judge whether alt
  text actually describes the image.
- No virus scanning, EXIF handling, signed URLs, CDN or upload transport.
