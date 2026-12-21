# Image processing (`spanstack-image`) — SUBSET, TESTED

Format detection + dimensions (PNG/JPEG/GIF/WebP/BMP/PPM), JPEG EXIF strip, PNG subset codec (8-bit L/RGB/RGBA non-interlaced) + resize/thumbnail, PPM/BMP read/write, Pillow-optional adapter (TESTED-MOCK). Unsupported operations raise `UnsupportedImageError` — never faked. Format matrix in package README.
