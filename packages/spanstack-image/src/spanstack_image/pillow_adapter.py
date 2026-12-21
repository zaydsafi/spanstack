# Optional Pillow adapter: full format support when Pillow is installed.
#
# Pillow is NOT a dependency.  Import is lazy and guarded: constructing
# PillowAdapter() never imports PIL; the first operation raises
# UnsupportedImageError with install guidance when Pillow is absent.
# A module can be injected (PillowAdapter(module=fake)) for testing or
# for embedding a vendored Pillow — the fake only needs an ``Image``
# attribute (or to be the Image module itself) with ``open``.
from __future__ import annotations

import io
from typing import Any

from spanstack_image.core import ImageFormat, ImageInfo, UnsupportedImageError

__all__ = ["PillowAdapter", "pillow_available"]

_FORMAT_NAMES = {
    ImageFormat.PNG: "PNG",
    ImageFormat.JPEG: "JPEG",
    ImageFormat.GIF: "GIF",
    ImageFormat.WEBP: "WEBP",
    ImageFormat.BMP: "BMP",
    ImageFormat.PPM: "PPM",
}
_FORMAT_BY_PILLOW_NAME = {name: fmt for fmt, name in _FORMAT_NAMES.items()}
_FORMAT_BY_PILLOW_NAME["JPG"] = ImageFormat.JPEG


def pillow_available() -> bool:
    try:
        import PIL.Image  # noqa: F401
    except ImportError:
        return False
    return True


class PillowAdapter:
    """Resize/thumbnail/convert via Pillow, when available."""

    def __init__(self, module: Any = None) -> None:
        # ``module`` may be the PIL package, PIL.Image itself, or a fake
        # with an ``Image`` attribute (tests inject a fake; no real
        # Pillow install is required to exercise this adapter).
        self._injected = module
        self._image_module: Any = None

    def _image(self) -> Any:
        if self._image_module is not None:
            return self._image_module
        if self._injected is not None:
            module = getattr(self._injected, "Image", self._injected)
            if not hasattr(module, "open"):
                raise UnsupportedImageError(
                    "injected Pillow module has no Image.open; cannot use the Pillow adapter"
                )
            self._image_module = module
            return module
        try:
            from PIL import Image
        except ImportError as exc:
            raise UnsupportedImageError(
                "Pillow is not installed; install it (pip install Pillow) for "
                "JPEG/GIF/WebP pixel operations, or stay within the stdlib subset"
            ) from exc
        self._image_module = Image
        return Image

    def _open(self, data: bytes) -> Any:
        return self._image().open(io.BytesIO(data))

    @staticmethod
    def _pillow_format(fmt: ImageFormat | str | None, fallback: str | None) -> str:
        if fmt is None:
            if fallback:
                return fallback
            raise UnsupportedImageError("no output format given and source format is unknown")
        if isinstance(fmt, ImageFormat):
            return _FORMAT_NAMES[fmt]
        upper = fmt.upper()
        if upper == "JPG":
            return "JPEG"
        if upper not in _FORMAT_BY_PILLOW_NAME:
            raise UnsupportedImageError(f"unsupported Pillow output format {fmt!r}")
        return upper

    def _save(self, image: Any, fmt: ImageFormat | str | None) -> bytes:
        pillow_format = self._pillow_format(fmt, getattr(image, "format", None))
        if pillow_format == "JPEG" and getattr(image, "mode", None) in ("RGBA", "LA", "P"):
            convert = getattr(image, "convert", None)
            if convert is not None:
                image = convert("RGB")
        buffer = io.BytesIO()
        image.save(buffer, format=pillow_format)
        return buffer.getvalue()

    def info(self, data: bytes) -> ImageInfo:
        image = self._open(data)
        pillow_name = (getattr(image, "format", "") or "").upper()
        fmt = _FORMAT_BY_PILLOW_NAME.get(pillow_name)
        if fmt is None:
            raise UnsupportedImageError(f"Pillow reported unknown format {pillow_name!r}")
        width, height = image.size
        return ImageInfo(fmt, int(width), int(height), getattr(image, "mode", None))

    def resize(
        self, data: bytes, width: int, height: int, *, fmt: ImageFormat | str | None = None
    ) -> bytes:
        if width <= 0 or height <= 0:
            raise UnsupportedImageError("resize dimensions must be positive")
        image = self._open(data)
        return self._save(image.resize((width, height)), fmt)

    def thumbnail(
        self, data: bytes, max_width: int, max_height: int, *, fmt: ImageFormat | str | None = None
    ) -> bytes:
        if max_width <= 0 or max_height <= 0:
            raise UnsupportedImageError("thumbnail bounds must be positive")
        image = self._open(data)
        thumbnail = getattr(image, "thumbnail", None)
        if thumbnail is not None:
            thumbnail((max_width, max_height))  # Pillow thumbnails in place
            return self._save(image, fmt)
        width, height = image.size
        scale = min(max_width / width, max_height / height, 1.0)
        resized = image.resize((max(1, round(width * scale)), max(1, round(height * scale))))
        return self._save(resized, fmt)

    def convert(self, data: bytes, fmt: ImageFormat | str) -> bytes:
        return self._save(self._open(data), fmt)
