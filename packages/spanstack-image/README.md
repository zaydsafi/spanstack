# spanstack-image

Image handling for Spanstack. **Stdlib-only subset** — what is not listed
as supported raises `UnsupportedImageError`; nothing is faked. For full
format support install Pillow and use `PillowAdapter` (import-guarded,
not a dependency).

## Format matrix

| Format | Detect | Dimensions | Decode pixels | Encode | Resize/thumbnail | Metadata |
|---|---|---|---|---|---|---|
| PNG | yes | yes | 8-bit gray/RGB/RGBA, non-interlaced, all row filters | yes (filter-none rows) | via `RasterImage` | — |
| JPEG | yes | yes (SOF) | **no** (Pillow) | **no** (Pillow) | **no** (Pillow) | `strip_jpeg_exif` removes APP1 (EXIF **and** XMP), no re-encode |
| GIF | yes | yes | **no** (Pillow) | **no** (Pillow) | **no** (Pillow) | — |
| WebP | yes | yes (VP8/VP8L/VP8X) | **no** (Pillow) | **no** (Pillow) | **no** (Pillow) | — |
| BMP | yes | yes (core + info headers) | 24/32-bit uncompressed, top-down or bottom-up | 24-bit (alpha dropped) | via `RasterImage` | — |
| PPM | yes | yes | P6 + P3, maxval 255 only | P6 (gray replicated, alpha dropped) | via `RasterImage` | — |

Outside the PNG subset — palette (color type 3), gray+alpha (4), 16-bit,
interlaced (Adam7), `tRNS` — raises `UnsupportedImageError`. Corrupt or
truncated data raises `InvalidImageError`. PNG chunk CRCs are verified.

## API

```python
from spanstack_image import (
    RasterImage,
    decode_image,
    detect_format,
    dimensions,
    encode_image,
    image_info,
    strip_jpeg_exif,
    PillowAdapter,
    pillow_available,
)

info = image_info(data)  # ImageInfo(format, width, height, mode, extra)
width, height = dimensions(data)  # header only, no pixel decode
clean = strip_jpeg_exif(jpeg)  # APP1 gone, pixels untouched

image = decode_image(png_bytes)  # RasterImage(width, height, mode, pixels)
small = image.thumbnail(320, 320)  # aspect preserved, never enlarges
exact = image.resize(100, 100, method="nearest")  # or "bilinear" (default)
out = encode_image(small, "png")  # png | ppm | bmp

if pillow_available():
    jpeg_thumb = PillowAdapter().thumbnail(jpeg, 320, 320, fmt="jpeg")
```

`RasterImage` modes are `L`, `RGB`, `RGBA`; `convert()` moves between
them (BT.601 luma for gray, alpha dropped or set opaque).
`PillowAdapter(module=...)` accepts an injected module (used by tests
with a fake — Pillow itself is never required by the test suite).
