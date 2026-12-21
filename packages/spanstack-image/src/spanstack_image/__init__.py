# Spanstack Image: honest stdlib-only subset (see README format matrix).
# PNG/PPM/BMP pixel ops, JPEG/GIF/WebP/BMP header parsing, JPEG EXIF
# strip, and an optional import-guarded Pillow adapter.
from spanstack_image.core import (
    ImageFormat,
    ImageInfo,
    InvalidImageError,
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
from spanstack_image.pillow_adapter import PillowAdapter, pillow_available

__version__ = "0.23.0-alpha"

__all__ = [
    "ImageFormat",
    "ImageInfo",
    "InvalidImageError",
    "PillowAdapter",
    "RasterImage",
    "UnsupportedImageError",
    "__version__",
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
    "pillow_available",
    "strip_jpeg_exif",
]
