# Spanstack Image core: an honest stdlib-only subset.
#
# Supported pixel operations (decode/encode/resize): PNG (8-bit
# gray/RGB/RGBA, non-interlaced), PPM (P6 write, P6/P3 read, maxval 255)
# and BMP (24-bit write, 24/32-bit uncompressed read).  JPEG/GIF/WebP/BMP
# headers are parsed for format + dimensions, and JPEG APP1 (EXIF/XMP)
# segments can be stripped without decoding.  Everything else raises
# UnsupportedImageError instead of pretending to work; use the optional
# Pillow adapter (spanstack_image.pillow_adapter) for full format support.
from __future__ import annotations

import binascii
import struct
import zlib
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

__all__ = [
    "ImageFormat",
    "ImageInfo",
    "InvalidImageError",
    "RasterImage",
    "UnsupportedImageError",
    "decode_bmp",
    "decode_image",
    "decode_png",
    "decode_ppm",
    "detect_format",
    "dimensions",
    "encode_bmp",
    "encode_image",
    "encode_png",
    "encode_ppm",
    "image_info",
    "strip_jpeg_exif",
]

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_MODES = {"L": 1, "RGB": 3, "RGBA": 4}
_PNG_COLOR_TYPES = {0: "L", 2: "RGB", 6: "RGBA"}
_PNG_COLOR_TYPE_FOR_MODE = {mode: code for code, mode in _PNG_COLOR_TYPES.items()}
# Start-of-frame markers (all except DHT C4, JPG C8, DAC CC).
_JPEG_SOF = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}


class UnsupportedImageError(ValueError):
    """The image/operation is outside the supported subset (see README)."""


class InvalidImageError(ValueError):
    """The bytes are not a well-formed image of the detected format."""


class ImageFormat(StrEnum):
    PNG = "png"
    JPEG = "jpeg"
    GIF = "gif"
    WEBP = "webp"
    BMP = "bmp"
    PPM = "ppm"


@dataclass(frozen=True)
class ImageInfo:
    format: ImageFormat
    width: int
    height: int
    mode: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RasterImage:
    """Decoded pixels: row-major, top-to-bottom, no row padding."""

    width: int
    height: int
    mode: str  # "L" | "RGB" | "RGBA"
    pixels: bytes

    def __post_init__(self) -> None:
        if self.mode not in _MODES:
            raise UnsupportedImageError(f"unsupported mode {self.mode!r}; use L, RGB or RGBA")
        if self.width <= 0 or self.height <= 0:
            raise InvalidImageError("image dimensions must be positive")
        expected = self.width * self.height * _MODES[self.mode]
        if len(self.pixels) != expected:
            raise InvalidImageError(
                f"pixel buffer is {len(self.pixels)} bytes, expected {expected} "
                f"for {self.width}x{self.height} {self.mode}"
            )

    @property
    def channels(self) -> int:
        return _MODES[self.mode]

    def get_pixel(self, x: int, y: int) -> tuple[int, ...]:
        if not (0 <= x < self.width and 0 <= y < self.height):
            raise IndexError(f"pixel ({x}, {y}) outside {self.width}x{self.height}")
        start = (y * self.width + x) * self.channels
        return tuple(self.pixels[start : start + self.channels])

    def resize(self, width: int, height: int, *, method: str = "bilinear") -> RasterImage:
        """Resize to exactly ``width`` x ``height`` (nearest or bilinear)."""
        if width <= 0 or height <= 0:
            raise InvalidImageError("resize dimensions must be positive")
        if method not in ("nearest", "bilinear"):
            raise UnsupportedImageError(f"unsupported resize method {method!r}")
        if (width, height) == (self.width, self.height):
            return self
        channels = self.channels
        src = self.pixels
        out = bytearray(width * height * channels)
        x_scale = self.width / width
        y_scale = self.height / height
        for dy in range(height):
            for dx in range(width):
                dst = (dy * width + dx) * channels
                if method == "nearest":
                    sx = min(self.width - 1, int((dx + 0.5) * x_scale))
                    sy = min(self.height - 1, int((dy + 0.5) * y_scale))
                    start = (sy * self.width + sx) * channels
                    out[dst : dst + channels] = src[start : start + channels]
                else:
                    fx = min(max((dx + 0.5) * x_scale - 0.5, 0.0), self.width - 1.0)
                    fy = min(max((dy + 0.5) * y_scale - 0.5, 0.0), self.height - 1.0)
                    x0, y0 = int(fx), int(fy)
                    x1, y1 = min(x0 + 1, self.width - 1), min(y0 + 1, self.height - 1)
                    tx, ty = fx - x0, fy - y0
                    for c in range(channels):
                        top = (
                            src[(y0 * self.width + x0) * channels + c] * (1 - tx)
                            + src[(y0 * self.width + x1) * channels + c] * tx
                        )
                        bottom = (
                            src[(y1 * self.width + x0) * channels + c] * (1 - tx)
                            + src[(y1 * self.width + x1) * channels + c] * tx
                        )
                        out[dst + c] = round(top * (1 - ty) + bottom * ty)
        return RasterImage(width, height, self.mode, bytes(out))

    def thumbnail(
        self, max_width: int, max_height: int, *, method: str = "bilinear"
    ) -> RasterImage:
        """Shrink to fit within the box, preserving aspect; never enlarges."""
        if max_width <= 0 or max_height <= 0:
            raise InvalidImageError("thumbnail bounds must be positive")
        scale = min(max_width / self.width, max_height / self.height, 1.0)
        if scale >= 1.0:
            return self
        width = max(1, round(self.width * scale))
        height = max(1, round(self.height * scale))
        return self.resize(width, height, method=method)

    def convert(self, mode: str) -> RasterImage:
        """Convert between L/RGB/RGBA (alpha dropped or set opaque)."""
        if mode not in _MODES:
            raise UnsupportedImageError(f"unsupported mode {mode!r}")
        if mode == self.mode:
            return self
        out = bytearray(self.width * self.height * _MODES[mode])
        src = self.pixels
        for i in range(self.width * self.height):
            pixel = src[i * self.channels : (i + 1) * self.channels]
            if self.mode == "L":
                rgb = (pixel[0], pixel[0], pixel[0])
                alpha = 255
            elif self.mode == "RGB":
                rgb = (pixel[0], pixel[1], pixel[2])
                alpha = 255
            else:
                rgb = (pixel[0], pixel[1], pixel[2])
                alpha = pixel[3]
            if mode == "L":
                # ITU-R BT.601 luma, integer approximation.
                out[i] = (299 * rgb[0] + 587 * rgb[1] + 114 * rgb[2]) // 1000
            elif mode == "RGB":
                out[i * 3 : i * 3 + 3] = bytes(rgb)
            else:
                out[i * 4 : i * 4 + 4] = bytes((*rgb, alpha))
        return RasterImage(self.width, self.height, mode, bytes(out))


# ---------------------------------------------------------------------------
# Format detection + header parsing
# ---------------------------------------------------------------------------


def detect_format(data: bytes) -> ImageFormat | None:
    """Detect the format from magic bytes; ``None`` when unrecognised."""
    if data.startswith(_PNG_SIGNATURE):
        return ImageFormat.PNG
    if data[:3] == b"\xff\xd8\xff":
        return ImageFormat.JPEG
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return ImageFormat.GIF
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ImageFormat.WEBP
    if data[:2] == b"BM" and len(data) >= 26:
        return ImageFormat.BMP
    if data[:2] in (b"P6", b"P3") and len(data) > 2 and data[2:3].isspace():
        return ImageFormat.PPM
    return None


def _require(data: bytes, fmt: ImageFormat) -> None:
    detected = detect_format(data)
    if detected is None:
        raise InvalidImageError("unrecognised image format (bad magic bytes)")
    if detected is not fmt:
        raise InvalidImageError(f"expected {fmt.value} data, detected {detected.value}")


def _png_chunks(data: bytes) -> list[tuple[bytes, bytes]]:
    _require(data, ImageFormat.PNG)
    chunks: list[tuple[bytes, bytes]] = []
    pos = len(_PNG_SIGNATURE)
    while pos + 8 <= len(data):
        (length,) = struct.unpack_from(">I", data, pos)
        chunk_type = data[pos + 4 : pos + 8]
        start, end = pos + 8, pos + 8 + length
        if end + 4 > len(data):
            raise InvalidImageError(f"truncated PNG chunk {chunk_type!r}")
        payload = data[start:end]
        (crc,) = struct.unpack_from(">I", data, end)
        if binascii.crc32(chunk_type + payload) & 0xFFFFFFFF != crc:
            raise InvalidImageError(f"PNG chunk {chunk_type.decode('latin-1')} CRC mismatch")
        chunks.append((chunk_type, payload))
        pos = end + 4
        if chunk_type == b"IEND":
            break
    if not chunks or chunks[0][0] != b"IHDR":
        raise InvalidImageError("PNG missing IHDR chunk")
    return chunks


def _png_ihdr(data: bytes) -> tuple[int, int, int, int, int]:
    ihdr = _png_chunks(data)[0][1]
    if len(ihdr) != 13:
        raise InvalidImageError("malformed PNG IHDR")
    width, height = struct.unpack_from(">II", ihdr, 0)
    bit_depth, color_type, _compression, _filter, interlace = ihdr[8:13]
    return width, height, bit_depth, color_type, interlace


def _jpeg_segments(data: bytes) -> list[tuple[int, int, int]]:
    """(marker, segment_start, segment_end) for header segments before SOS.

    ``segment_start`` points at the 0xFF; ``segment_end`` is exclusive.
    Standalone markers (SOI, RSTn, TEM) have no payload.  Scanning stops
    at SOS (start of scan) because entropy-coded data follows.
    """
    _require(data, ImageFormat.JPEG)
    segments: list[tuple[int, int, int]] = []
    pos = 0
    while pos + 1 < len(data):
        if data[pos] != 0xFF:
            raise InvalidImageError(f"expected JPEG marker at offset {pos}")
        marker = data[pos + 1]
        while marker == 0xFF:  # padding bytes before a marker
            pos += 1
            if pos + 1 >= len(data):
                raise InvalidImageError("truncated JPEG marker")
            marker = data[pos + 1]
        if marker == 0x00 or marker == 0xD8 or 0xD0 <= marker <= 0xD7 or marker == 0x01:
            segments.append((marker, pos, pos + 2))
            pos += 2
            continue
        if pos + 4 > len(data):
            raise InvalidImageError("truncated JPEG segment header")
        (length,) = struct.unpack_from(">H", data, pos + 2)
        if length < 2 or pos + 2 + length > len(data):
            raise InvalidImageError("truncated JPEG segment")
        segments.append((marker, pos, pos + 2 + length))
        pos += 2 + length
        if marker == 0xDA:  # SOS: compressed data follows, stop scanning
            break
        if marker == 0xD9:  # EOI
            break
    return segments


def _jpeg_info(data: bytes) -> ImageInfo:
    for marker, start, _end in _jpeg_segments(data):
        if marker in _JPEG_SOF:
            precision = data[start + 4]
            height, width = struct.unpack_from(">HH", data, start + 5)
            components = data[start + 9]
            mode = {1: "L", 3: "RGB", 4: "CMYK"}.get(components)
            return ImageInfo(
                ImageFormat.JPEG,
                width,
                height,
                mode,
                {"precision": precision, "components": components, "progressive": marker == 0xC2},
            )
    raise InvalidImageError("JPEG has no start-of-frame segment")


def _webp_info(data: bytes) -> ImageInfo:
    if len(data) < 21:
        raise InvalidImageError("truncated WebP header")
    fourcc = data[12:16]
    payload = data[20:]
    if fourcc == b"VP8X":
        if len(payload) < 10:
            raise InvalidImageError("truncated VP8X chunk")
        width = int.from_bytes(payload[4:7], "little") + 1
        height = int.from_bytes(payload[7:10], "little") + 1
        return ImageInfo(ImageFormat.WEBP, width, height, None, {"variant": "extended"})
    if fourcc == b"VP8L":
        if len(payload) < 5 or payload[0] != 0x2F:
            raise InvalidImageError("malformed VP8L chunk")
        packed = int.from_bytes(payload[1:5], "little")
        return ImageInfo(
            ImageFormat.WEBP,
            (packed & 0x3FFF) + 1,
            ((packed >> 14) & 0x3FFF) + 1,
            None,
            {"variant": "lossless"},
        )
    if fourcc == b"VP8 ":
        if len(payload) < 10 or payload[3:6] != b"\x9d\x01\x2a":
            raise InvalidImageError("malformed VP8 chunk")
        width = struct.unpack_from("<H", payload, 6)[0] & 0x3FFF
        height = struct.unpack_from("<H", payload, 8)[0] & 0x3FFF
        return ImageInfo(ImageFormat.WEBP, width, height, None, {"variant": "lossy"})
    raise UnsupportedImageError(f"unsupported WebP chunk {fourcc!r}")


def _bmp_header(data: bytes) -> tuple[int, int, int, int, bool]:
    """(width, height, bits_per_pixel, data_offset, top_down)."""
    _require(data, ImageFormat.BMP)
    (data_offset,) = struct.unpack_from("<I", data, 10)
    (dib_size,) = struct.unpack_from("<I", data, 14)
    if dib_size == 12:  # BITMAPCOREHEADER
        width, height = struct.unpack_from("<HH", data, 18)
        (bpp,) = struct.unpack_from("<H", data, 24)
        return width, height, bpp, data_offset, False
    if dib_size >= 40:
        width, raw_height = struct.unpack_from("<ii", data, 18)
        (bpp,) = struct.unpack_from("<H", data, 28)
        return abs(width), abs(raw_height), bpp, data_offset, raw_height < 0
    raise UnsupportedImageError(f"unsupported BMP DIB header size {dib_size}")


def _ppm_tokens(data: bytes, count: int) -> tuple[list[bytes], int]:
    tokens: list[bytes] = []
    pos = 0
    while len(tokens) < count:
        while pos < len(data) and data[pos : pos + 1].isspace():
            pos += 1
        if pos < len(data) and data[pos : pos + 1] == b"#":
            while pos < len(data) and data[pos : pos + 1] not in (b"\n", b"\r"):
                pos += 1
            continue
        start = pos
        while pos < len(data) and not data[pos : pos + 1].isspace():
            pos += 1
        if start == pos:
            raise InvalidImageError("truncated PPM header")
        tokens.append(data[start:pos])
    # One single whitespace byte separates the header from binary data.
    if pos < len(data) and data[pos : pos + 1].isspace():
        pos += 1
    return tokens, pos


def image_info(data: bytes) -> ImageInfo:
    """Format + dimensions (+ mode/extra when the header carries them)."""
    fmt = detect_format(data)
    if fmt is None:
        raise InvalidImageError("unrecognised image format (bad magic bytes)")
    if fmt is ImageFormat.PNG:
        width, height, bit_depth, color_type, interlace = _png_ihdr(data)
        return ImageInfo(
            fmt,
            width,
            height,
            _PNG_COLOR_TYPES.get(color_type),
            {"bit_depth": bit_depth, "color_type": color_type, "interlaced": bool(interlace)},
        )
    if fmt is ImageFormat.JPEG:
        return _jpeg_info(data)
    if fmt is ImageFormat.GIF:
        if len(data) < 10:
            raise InvalidImageError("truncated GIF header")
        width, height = struct.unpack_from("<HH", data, 6)
        return ImageInfo(fmt, width, height, None, {"version": data[3:6].decode("ascii")})
    if fmt is ImageFormat.WEBP:
        return _webp_info(data)
    if fmt is ImageFormat.BMP:
        width, height, bpp, _offset, top_down = _bmp_header(data)
        mode = {24: "RGB", 32: "RGBA", 8: "L"}.get(bpp)
        return ImageInfo(fmt, width, height, mode, {"bits_per_pixel": bpp, "top_down": top_down})
    tokens, _pos = _ppm_tokens(data, 4)
    return ImageInfo(
        fmt,
        int(tokens[1]),
        int(tokens[2]),
        "RGB",
        {"maxval": int(tokens[3]), "magic": tokens[0].decode()},
    )


def dimensions(data: bytes) -> tuple[int, int]:
    info = image_info(data)
    return info.width, info.height


def strip_jpeg_exif(data: bytes) -> bytes:
    """Return the JPEG with every APP1 segment removed.

    APP1 carries EXIF and XMP, so both go; APP0/JFIF and all image data
    (including everything from SOS onward) are copied verbatim.  No
    re-encoding happens, so pixels are untouched.
    """
    segments = _jpeg_segments(data)
    out = bytearray()
    pos = 0
    for marker, start, end in segments:
        out += data[pos:start]
        if marker != 0xE1:  # APP1
            out += data[start:end]
        pos = end
        if marker == 0xDA:  # SOS: the rest is entropy-coded data + EOI
            out += data[pos:]
            return bytes(out)
    out += data[pos:]
    return bytes(out)


# ---------------------------------------------------------------------------
# PNG subset (8-bit L/RGB/RGBA, non-interlaced, all row filters)
# ---------------------------------------------------------------------------


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def decode_png(data: bytes) -> RasterImage:
    chunks = _png_chunks(data)
    width, height, bit_depth, color_type, interlace = _png_ihdr(data)
    if color_type not in _PNG_COLOR_TYPES:
        raise UnsupportedImageError(
            f"PNG color type {color_type} is outside the subset (only 0 gray, 2 RGB, 6 RGBA; "
            "palette/gray+alpha need Pillow)"
        )
    if bit_depth != 8:
        raise UnsupportedImageError(f"PNG bit depth {bit_depth} is outside the subset (only 8)")
    if interlace:
        raise UnsupportedImageError("interlaced (Adam7) PNG is outside the subset; use Pillow")
    if any(chunk_type == b"tRNS" for chunk_type, _ in chunks):
        raise UnsupportedImageError("PNG tRNS transparency is outside the subset; use Pillow")
    compressed = b"".join(payload for chunk_type, payload in chunks if chunk_type == b"IDAT")
    if not compressed:
        raise InvalidImageError("PNG has no IDAT chunk")
    try:
        raw = zlib.decompress(compressed)
    except zlib.error as exc:
        raise InvalidImageError(f"corrupt PNG image data: {exc}") from exc
    mode = _PNG_COLOR_TYPES[color_type]
    channels = _MODES[mode]
    stride = width * channels
    if len(raw) != height * (stride + 1):
        raise InvalidImageError(
            f"PNG pixel data is {len(raw)} bytes, expected {height * (stride + 1)}"
        )
    pixels = bytearray(height * stride)
    for y in range(height):
        filter_type = raw[y * (stride + 1)]
        row = raw[y * (stride + 1) + 1 : (y + 1) * (stride + 1)]
        out_row = memoryview(pixels)[y * stride : (y + 1) * stride]
        prev = pixels[(y - 1) * stride : y * stride] if y else bytes(stride)
        if filter_type == 0:
            out_row[:] = row
        elif filter_type in (1, 2, 3, 4):
            for i, value in enumerate(row):
                left = out_row[i - channels] if i >= channels else 0
                up = prev[i]
                up_left = prev[i - channels] if i >= channels else 0
                if filter_type == 1:
                    predictor = left
                elif filter_type == 2:
                    predictor = up
                elif filter_type == 3:
                    predictor = (left + up) // 2
                else:
                    predictor = _paeth(left, up, up_left)
                out_row[i] = (value + predictor) & 0xFF
        else:
            raise InvalidImageError(f"unknown PNG row filter {filter_type}")
    return RasterImage(width, height, mode, bytes(pixels))


def _png_chunk(chunk_type: bytes, payload: bytes) -> bytes:
    crc = binascii.crc32(chunk_type + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + chunk_type + payload + struct.pack(">I", crc)


def encode_png(image: RasterImage) -> bytes:
    stride = image.width * image.channels
    raw = bytearray()
    for y in range(image.height):
        raw.append(0)  # filter: none
        raw += image.pixels[y * stride : (y + 1) * stride]
    ihdr = struct.pack(
        ">IIBBBBB", image.width, image.height, 8, _PNG_COLOR_TYPE_FOR_MODE[image.mode], 0, 0, 0
    )
    return (
        _PNG_SIGNATURE
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + _png_chunk(b"IEND", b"")
    )


# ---------------------------------------------------------------------------
# PPM + BMP
# ---------------------------------------------------------------------------


def decode_ppm(data: bytes) -> RasterImage:
    _require(data, ImageFormat.PPM)
    tokens, pos = _ppm_tokens(data, 4)
    magic = tokens[0]
    width, height, maxval = int(tokens[1]), int(tokens[2]), int(tokens[3])
    if maxval != 255:
        raise UnsupportedImageError(f"PPM maxval {maxval} is outside the subset (only 255)")
    if magic == b"P6":
        pixels = data[pos : pos + width * height * 3]
        if len(pixels) != width * height * 3:
            raise InvalidImageError("truncated PPM pixel data")
        return RasterImage(width, height, "RGB", bytes(pixels))
    values = data[pos:].split()
    if len(values) < width * height * 3:
        raise InvalidImageError("truncated PPM pixel data")
    try:
        pixels = bytes(int(value) for value in values[: width * height * 3])
    except ValueError as exc:
        raise InvalidImageError(f"invalid P3 sample: {exc}") from exc
    return RasterImage(width, height, "RGB", pixels)


def encode_ppm(image: RasterImage) -> bytes:
    """P6 binary PPM.  Gray is replicated to RGB; alpha is dropped."""
    rgb = image.convert("RGB")
    header = f"P6\n{rgb.width} {rgb.height}\n255\n".encode("ascii")
    return header + rgb.pixels


def decode_bmp(data: bytes) -> RasterImage:
    width, height, bpp, data_offset, top_down = _bmp_header(data)
    (dib_size,) = struct.unpack_from("<I", data, 14)
    if dib_size < 40:
        raise UnsupportedImageError("BITMAPCOREHEADER BMP decode is outside the subset")
    (compression,) = struct.unpack_from("<I", data, 30)
    if compression != 0:
        raise UnsupportedImageError(f"compressed BMP (BI type {compression}) is not supported")
    if bpp not in (24, 32):
        raise UnsupportedImageError(f"BMP {bpp}bpp decode is outside the subset (only 24/32)")
    channels = bpp // 8
    stride = ((width * channels + 3) // 4) * 4
    if data_offset + stride * height > len(data):
        raise InvalidImageError("truncated BMP pixel data")
    mode = "RGB" if bpp == 24 else "RGBA"
    pixels = bytearray(width * height * channels)
    for row in range(height):
        src_row = row if top_down else height - 1 - row
        base = data_offset + src_row * stride
        for x in range(width):
            src = base + x * channels
            dst = (row * width + x) * channels
            pixels[dst] = data[src + 2]  # R (stored BGR[A])
            pixels[dst + 1] = data[src + 1]  # G
            pixels[dst + 2] = data[src]  # B
            if channels == 4:
                pixels[dst + 3] = data[src + 3]
    return RasterImage(width, height, mode, bytes(pixels))


def encode_bmp(image: RasterImage) -> bytes:
    """24-bit uncompressed BMP (bottom-up).  Alpha is dropped."""
    rgb = image.convert("RGB")
    stride = ((rgb.width * 3 + 3) // 4) * 4
    padding = b"\x00" * (stride - rgb.width * 3)
    rows = bytearray()
    for row in range(rgb.height - 1, -1, -1):
        base = row * rgb.width * 3
        for x in range(rgb.width):
            src = base + x * 3
            rows += bytes((rgb.pixels[src + 2], rgb.pixels[src + 1], rgb.pixels[src]))
        rows += padding
    data_offset = 14 + 40
    file_size = data_offset + len(rows)
    header = b"BM" + struct.pack("<IHHI", file_size, 0, 0, data_offset)
    dib = struct.pack(
        "<IiiHHIIiiII", 40, rgb.width, rgb.height, 1, 24, 0, len(rows), 2835, 2835, 0, 0
    )
    return header + dib + bytes(rows)


# ---------------------------------------------------------------------------
# Generic dispatch (subset only — everything else raises)
# ---------------------------------------------------------------------------


def decode_image(data: bytes) -> RasterImage:
    """Decode PNG/PPM/BMP (subset).  JPEG/GIF/WebP raise UnsupportedImageError."""
    fmt = detect_format(data)
    if fmt is ImageFormat.PNG:
        return decode_png(data)
    if fmt is ImageFormat.PPM:
        return decode_ppm(data)
    if fmt is ImageFormat.BMP:
        return decode_bmp(data)
    if fmt is None:
        raise InvalidImageError("unrecognised image format (bad magic bytes)")
    raise UnsupportedImageError(
        f"{fmt.value} pixel decoding is outside the stdlib subset; "
        "use the Pillow adapter (spanstack_image.pillow_adapter)"
    )


def encode_image(image: RasterImage, fmt: ImageFormat | str) -> bytes:
    """Encode as PNG/PPM/BMP.  Other formats raise UnsupportedImageError."""
    try:
        resolved = ImageFormat(fmt.lower() if isinstance(fmt, str) else fmt)
    except ValueError:
        raise UnsupportedImageError(f"unknown image format {fmt!r}") from None
    if resolved is ImageFormat.PNG:
        return encode_png(image)
    if resolved is ImageFormat.PPM:
        return encode_ppm(image)
    if resolved is ImageFormat.BMP:
        return encode_bmp(image)
    raise UnsupportedImageError(
        f"{resolved.value} encoding is outside the stdlib subset; "
        "use the Pillow adapter (spanstack_image.pillow_adapter)"
    )
