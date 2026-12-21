import binascii
import struct
import sys
import types
import zlib

import pytest
from spanstack_image import (
    ImageFormat,
    InvalidImageError,
    PillowAdapter,
    RasterImage,
    UnsupportedImageError,
    decode_bmp,
    decode_image,
    decode_png,
    decode_ppm,
    detect_format,
    dimensions,
    encode_bmp,
    encode_image,
    encode_png,
    encode_ppm,
    image_info,
    strip_jpeg_exif,
)


def _jpeg(width=640, height=480, *, exif=True, progressive=False):
    def segment(marker, payload):
        return b"\xff" + bytes([marker]) + struct.pack(">H", len(payload) + 2) + payload

    parts = [b"\xff\xd8", segment(0xE0, b"JFIF\x00\x01\x01")]
    if exif:
        parts.append(segment(0xE1, b"Exif\x00\x00" + b"\x00" * 20))
        parts.append(segment(0xE1, b"http://ns.adobe.com/xap/1.0/\x00<x/>"))
    sof = 0xC2 if progressive else 0xC0
    parts.append(segment(sof, struct.pack(">BHHB", 8, height, width, 3) + b"\x01\x22\x00" * 3))
    parts.append(segment(0xDA, b"\x03\x01\x00\x02\x11\x03\x11\x00\x3f\x00"))
    parts.append(b"\x11\x22\xff\x00\x33\xff\xd9")  # entropy data incl. stuffed FF
    return b"".join(parts)


def _webp_vp8x(width, height):
    payload = (
        b"\x00\x00\x00\x00" + (width - 1).to_bytes(3, "little") + (height - 1).to_bytes(3, "little")
    )
    chunk = b"VP8X" + struct.pack("<I", len(payload)) + payload
    return b"RIFF" + struct.pack("<I", 4 + len(chunk)) + b"WEBP" + chunk


def _webp_vp8l(width, height):
    packed = (width - 1) | ((height - 1) << 14)
    payload = b"\x2f" + packed.to_bytes(4, "little")
    chunk = b"VP8L" + struct.pack("<I", len(payload)) + payload
    return b"RIFF" + struct.pack("<I", 4 + len(chunk)) + b"WEBP" + chunk


def _webp_vp8(width, height):
    payload = b"\x00\x00\x00\x9d\x01\x2a" + struct.pack("<HH", width, height)
    chunk = b"VP8 " + struct.pack("<I", len(payload)) + payload
    return b"RIFF" + struct.pack("<I", 4 + len(chunk)) + b"WEBP" + chunk


def test_detect_and_dimensions_all_formats():
    png = encode_png(RasterImage(3, 2, "RGB", bytes(18)))
    gif = b"GIF89a" + struct.pack("<HH", 17, 9) + b"\x00" * 10
    bmp = encode_bmp(RasterImage(5, 4, "RGB", bytes(60)))
    ppm = encode_ppm(RasterImage(6, 1, "RGB", bytes(18)))
    assert detect_format(png) is ImageFormat.PNG
    assert dimensions(png) == (3, 2)
    assert detect_format(_jpeg()) is ImageFormat.JPEG
    assert dimensions(_jpeg(640, 480)) == (640, 480)
    assert image_info(_jpeg(progressive=True)).extra["progressive"] is True
    assert detect_format(gif) is ImageFormat.GIF
    assert dimensions(gif) == (17, 9)
    assert dimensions(_webp_vp8x(1024, 768)) == (1024, 768)
    assert dimensions(_webp_vp8l(33, 65)) == (33, 65)
    assert dimensions(_webp_vp8(320, 240)) == (320, 240)
    assert image_info(_webp_vp8l(2, 2)).extra["variant"] == "lossless"
    assert dimensions(bmp) == (5, 4)
    assert dimensions(ppm) == (6, 1)
    assert detect_format(b"not an image") is None
    with pytest.raises(InvalidImageError):
        image_info(b"not an image")


@pytest.mark.parametrize(
    "mode,pixels",
    [
        ("L", bytes([0, 128, 255, 64])),
        ("RGB", bytes(range(12))),
        ("RGBA", bytes(range(16))),
    ],
)
def test_png_roundtrip_modes(mode, pixels):
    image = RasterImage(2, 2, mode, pixels)
    decoded = decode_png(encode_png(image))
    assert decoded == image
    assert image_info(encode_png(image)).mode == mode


def _png_with_rows(width, height, color_type, rows, bit_depth=8, interlace=0):
    def chunk(kind, payload):
        crc = binascii.crc32(kind + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, bit_depth, color_type, 0, 0, interlace)
    raw = b"".join(bytes([filter_type]) + row for filter_type, row in rows)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def test_png_decode_all_filters():
    # 2x5 gray; each row uses a different filter, hand-encoded.
    # True rows: [10,20] [30,40] [50,60] [70,80] [90,100]
    rows = [
        (0, bytes([10, 20])),  # none
        (1, bytes([30, 10])),  # sub: 30, 40-30
        (2, bytes([20, 20])),  # up: 50-30, 60-40
        (3, bytes([45, 15])),  # avg: 70-(0+50)//2, 80-(70+60)//2
        (4, bytes([20, 10])),  # paeth: up (70), then left (90)
    ]
    image = decode_png(_png_with_rows(2, 5, 0, rows))
    assert list(image.pixels) == [10, 20, 30, 40, 50, 60, 70, 80, 90, 100]


def test_png_unsupported_subsets_raise():
    with pytest.raises(UnsupportedImageError):
        decode_png(_png_with_rows(1, 1, 3, [(0, b"\x00")]))  # palette
    with pytest.raises(UnsupportedImageError):
        decode_png(_png_with_rows(1, 1, 2, [(0, bytes(6))], bit_depth=16))
    with pytest.raises(UnsupportedImageError):
        decode_png(_png_with_rows(1, 1, 2, [(0, bytes(3))], interlace=1))
    corrupt = bytearray(encode_png(RasterImage(1, 1, "RGB", bytes(3))))
    corrupt[-16] ^= 0xFF  # break IDAT CRC/payload
    with pytest.raises((InvalidImageError, UnsupportedImageError)):
        decode_png(bytes(corrupt))


def test_jpeg_exif_strip_removes_app1_only():
    original = _jpeg()
    stripped = strip_jpeg_exif(original)
    assert b"Exif" not in stripped
    assert b"xap" not in stripped  # XMP is APP1 too
    assert b"JFIF" in stripped
    assert dimensions(stripped) == (640, 480)
    assert stripped.endswith(b"\x11\x22\xff\x00\x33\xff\xd9")  # scan data verbatim
    assert strip_jpeg_exif(_jpeg(exif=False)) == _jpeg(exif=False)
    with pytest.raises(InvalidImageError):
        strip_jpeg_exif(b"\x89PNG\r\n\x1a\n")


def test_resize_nearest_and_bilinear():
    image = RasterImage(2, 1, "L", bytes([0, 100]))
    assert list(image.resize(4, 1, method="nearest").pixels) == [0, 0, 100, 100]
    bilinear = image.resize(4, 1, method="bilinear")
    assert list(bilinear.pixels) == [0, 25, 75, 100]
    down = RasterImage(4, 1, "RGB", bytes([255, 0, 0, 0, 255, 0, 0, 0, 255, 9, 9, 9]))
    # Nearest uses centre sampling: 4 -> 2 picks source pixels 1 and 3.
    assert down.resize(2, 1, method="nearest").get_pixel(0, 0) == (0, 255, 0)
    assert down.resize(2, 1, method="nearest").get_pixel(1, 0) == (9, 9, 9)
    with pytest.raises(UnsupportedImageError):
        image.resize(2, 2, method="lanczos")


def test_thumbnail_preserves_aspect_and_never_enlarges():
    image = RasterImage(400, 200, "RGB", bytes(400 * 200 * 3))
    thumb = image.thumbnail(100, 100)
    assert (thumb.width, thumb.height) == (100, 50)
    assert image.thumbnail(800, 800) is image
    small = RasterImage(3, 3, "L", bytes(9)).thumbnail(2, 2)
    assert (small.width, small.height) == (2, 2)


def test_ppm_roundtrip_and_p3_and_resize():
    image = RasterImage(2, 2, "RGB", bytes(range(12)))
    assert decode_ppm(encode_ppm(image)) == image
    p3 = b"P3\n# comment\n2 1\n255\n255 0 0  0 255 0\n"
    decoded = decode_ppm(p3)
    assert decoded.get_pixel(1, 0) == (0, 255, 0)
    assert decoded.resize(1, 1, method="nearest").width == 1
    with pytest.raises(UnsupportedImageError):
        decode_ppm(b"P6\n1 1\n65535\n" + bytes(6))
    # Gray replicates, alpha drops (documented).
    assert decode_ppm(encode_ppm(RasterImage(1, 1, "L", b"\x07"))).pixels == bytes([7, 7, 7])


def test_bmp_roundtrip_padding_and_resize():
    image = RasterImage(3, 2, "RGB", bytes(range(18)))  # 9-byte rows -> padded
    encoded = encode_bmp(image)
    assert decode_bmp(encoded) == image
    assert image_info(encoded).extra["bits_per_pixel"] == 24
    resized = decode_bmp(encoded).resize(6, 4, method="nearest")
    assert (resized.width, resized.height) == (6, 4)
    rgba = RasterImage(1, 1, "RGBA", bytes([1, 2, 3, 4]))
    assert decode_bmp(encode_bmp(rgba)).pixels == bytes([1, 2, 3])


def test_generic_dispatch_and_unsupported_formats():
    image = RasterImage(2, 1, "RGB", bytes(6))
    for fmt in ("png", "ppm", "bmp"):
        assert decode_image(encode_image(image, fmt)).width == 2
    with pytest.raises(UnsupportedImageError):
        decode_image(_jpeg())
    with pytest.raises(UnsupportedImageError):
        encode_image(image, "jpeg")
    with pytest.raises(UnsupportedImageError):
        encode_image(image, "tiff")


def test_raster_validation_and_convert():
    with pytest.raises(InvalidImageError):
        RasterImage(2, 2, "RGB", bytes(3))
    red = RasterImage(1, 1, "RGB", bytes([255, 0, 0]))
    assert red.convert("L").pixels == bytes([76])
    assert red.convert("RGBA").pixels == bytes([255, 0, 0, 255])
    with pytest.raises(IndexError):
        red.get_pixel(5, 0)


# -- Pillow adapter, TESTED-MOCK via fake module injection -------------------


class _FakePillowImage:
    def __init__(self, size=(800, 600), fmt="JPEG", mode="RGB"):
        self.size = size
        self.format = fmt
        self.mode = mode
        self.saved = None
        self.converted_to = None

    def resize(self, size):
        return _FakePillowImage(size, self.format, self.mode)

    def thumbnail(self, size):
        scale = min(size[0] / self.size[0], size[1] / self.size[1], 1.0)
        self.size = (round(self.size[0] * scale), round(self.size[1] * scale))

    def convert(self, mode):
        clone = _FakePillowImage(self.size, self.format, mode)
        clone.converted_to = mode
        return clone

    def save(self, fp, format=None):  # noqa: A002 - Pillow's parameter name
        self.saved = format
        fp.write(f"fake-{format}-{self.size[0]}x{self.size[1]}-{self.mode}".encode())


def _fake_pillow(image):
    module = types.SimpleNamespace(open=lambda fp: image)
    return types.SimpleNamespace(Image=module)


def test_pillow_adapter_with_fake_module():
    image = _FakePillowImage()
    adapter = PillowAdapter(module=_fake_pillow(image))
    info = adapter.info(b"whatever")
    assert (info.format, info.width, info.height) == (ImageFormat.JPEG, 800, 600)
    assert adapter.resize(b"x", 100, 50) == b"fake-JPEG-100x50-RGB"
    assert adapter.convert(b"x", "png") == b"fake-PNG-800x600-RGB"

    thumb_image = _FakePillowImage()
    thumb_adapter = PillowAdapter(module=_fake_pillow(thumb_image))
    assert thumb_adapter.thumbnail(b"x", 200, 200) == b"fake-JPEG-200x150-RGB"

    rgba = _FakePillowImage(mode="RGBA", fmt="PNG")
    jpeg = PillowAdapter(module=_fake_pillow(rgba)).convert(b"x", "jpeg")
    assert jpeg == b"fake-JPEG-800x600-RGB"  # alpha converted away for JPEG


def test_pillow_adapter_missing_or_bad_module(monkeypatch):
    monkeypatch.setitem(sys.modules, "PIL", None)  # import PIL -> ImportError
    with pytest.raises(UnsupportedImageError, match="Pillow is not installed"):
        PillowAdapter().info(b"x")
    with pytest.raises(UnsupportedImageError):
        PillowAdapter(module=object()).info(b"x")
    with pytest.raises(UnsupportedImageError):
        PillowAdapter(module=_fake_pillow(_FakePillowImage())).convert(b"x", "tiff")
