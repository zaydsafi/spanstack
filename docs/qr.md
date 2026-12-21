# QR codes (`spanstack-qr`, 0.16.0-alpha)

Pure-Python QR Code encoder. Stdlib-only, no dependencies.

```python
from spanstack_qr import encode

qr = encode("https://example.com", error_correction="M")  # auto version + mask
qr.version, qr.mask, qr.size
qr.module(0, 0)  # True = dark module
qr.to_svg(scale=8)  # SVG string (quiet zone included)
qr.to_terminal()  # Unicode half-blocks
qr.to_terminal(ansi=True)
qr.to_png(scale=8)  # grayscale PNG bytes
```

- Byte mode only (str is UTF-8 encoded; bytes pass through), EC levels
  `L`/`M`/`Q`/`H`, versions 1-10 (max 271 bytes at V10-L), automatic
  smallest-version selection (`min_version`/`max_version` to constrain),
  mask selection by the spec penalty rules (or force `mask=0..7`),
  `boost_error_correction=True` raises the EC level within the version.
- Reed-Solomon over GF(256), format/version information, alignment and
  timing patterns per ISO/IEC 18004. `byte_capacity()`, `format_bits()`,
  `version_bits()`, `reed_solomon_divisor/remainder` are exported.
- Renderers: SVG (single path), terminal (half-block or ANSI), and a
  minimal grayscale PNG written via `zlib`/`struct`. All take `border`
  (quiet zone, default 4; terminal default 2).

Limits: no decoding; no numeric/alphanumeric/kanji segment optimisation
(byte mode for everything, so payloads are larger than optimal for
digits-only text); no ECI, structured append, or Micro QR; versions
above 10 are not supported. Oversized payloads raise `QrCapacityError`.
