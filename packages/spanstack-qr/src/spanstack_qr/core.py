"""Pure-Python QR Code encoder (ISO/IEC 18004 subset).

Scope: byte mode only, error-correction levels L/M/Q/H, versions 1-10,
automatic version and mask selection (spec penalty rules), format and
version information, Reed-Solomon error correction over GF(256).
Decoding is intentionally not provided.
"""

from __future__ import annotations

from dataclasses import dataclass

MIN_VERSION = 1
MAX_VERSION = 10

# Error-correction codewords per block, indexed [level][version]; index 0 unused.
_ECC_PER_BLOCK = {
    "L": (-1, 7, 10, 15, 20, 26, 18, 20, 24, 30, 18),
    "M": (-1, 10, 16, 26, 18, 24, 16, 18, 22, 22, 26),
    "Q": (-1, 13, 22, 18, 26, 18, 24, 18, 22, 20, 24),
    "H": (-1, 17, 28, 22, 16, 22, 28, 26, 26, 24, 28),
}
# Number of error-correction blocks, indexed [level][version].
_NUM_BLOCKS = {
    "L": (-1, 1, 1, 1, 1, 1, 2, 2, 2, 2, 4),
    "M": (-1, 1, 1, 1, 2, 2, 4, 4, 4, 5, 5),
    "Q": (-1, 1, 1, 2, 2, 4, 4, 6, 6, 8, 8),
    "H": (-1, 1, 1, 2, 4, 4, 4, 5, 6, 8, 8),
}
# Alignment pattern centre coordinates per version (index 0 unused).
_ALIGNMENT_POSITIONS = (
    (),
    (),
    (6, 18),
    (6, 22),
    (6, 26),
    (6, 30),
    (6, 34),
    (6, 22, 38),
    (6, 24, 42),
    (6, 26, 46),
    (6, 28, 50),
)
# Two-bit error-correction level indicators used in format information.
_ECL_FORMAT_BITS = {"L": 0b01, "M": 0b00, "Q": 0b11, "H": 0b10}
_LEVEL_ORDER = ("L", "M", "Q", "H")  # weakest to strongest


class QrError(ValueError):
    """Base class for QR encoding errors."""


class QrCapacityError(QrError):
    """The payload does not fit in the requested version range / EC level."""


def _check_level(level: str) -> str:
    level = str(level).upper()
    if level not in _ECC_PER_BLOCK:
        raise QrError(f"error_correction must be one of L/M/Q/H, got {level!r}")
    return level


def _check_version(version: int) -> int:
    if not isinstance(version, int) or isinstance(version, bool):
        raise QrError(f"version must be an int, got {version!r}")
    if not MIN_VERSION <= version <= MAX_VERSION:
        raise QrError(f"version must be {MIN_VERSION}-{MAX_VERSION}, got {version}")
    return version


def total_codewords(version: int) -> int:
    """Total (data + error-correction) codewords for a version."""
    _check_version(version)
    result = (16 * version + 128) * version + 64
    if version >= 2:
        num_align = version // 7 + 2
        result -= (25 * num_align - 10) * num_align - 55
        if version >= 7:
            result -= 36  # version information blocks
    return result // 8


def data_codewords(version: int, error_correction: str = "M") -> int:
    """Number of data codewords available at a version / EC level."""
    _check_version(version)
    level = _check_level(error_correction)
    return total_codewords(version) - _ECC_PER_BLOCK[level][version] * _NUM_BLOCKS[level][version]


def byte_capacity(version: int, error_correction: str = "M") -> int:
    """Maximum payload bytes (byte mode) that fit at a version / EC level."""
    _check_version(version)
    count_bits = 8 if version <= 9 else 16
    return (data_codewords(version, error_correction) * 8 - 4 - count_bits) // 8


def format_bits(error_correction: str, mask: int) -> int:
    """The 15-bit format information value for an EC level and mask (0-7)."""
    level = _check_level(error_correction)
    if not 0 <= mask <= 7:
        raise QrError(f"mask must be 0-7, got {mask}")
    data = _ECL_FORMAT_BITS[level] << 3 | mask
    rem = data
    for _ in range(10):
        rem = (rem << 1) ^ ((rem >> 9) * 0x537)
    return ((data << 10) | rem) ^ 0x5412


def version_bits(version: int) -> int:
    """The 18-bit version information value (only present for version >= 7)."""
    _check_version(version)
    if version < 7:
        raise QrError("version information exists only for version >= 7")
    rem = version
    for _ in range(12):
        rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
    return version << 12 | rem


# --- GF(256) arithmetic, primitive polynomial x^8+x^4+x^3+x^2+1 (0x11D) ---

_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]
del _x, _i


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def reed_solomon_divisor(degree: int) -> list[int]:
    """Generator polynomial coefficients (highest degree first, leading 1 omitted)."""
    if degree < 1:
        raise QrError("degree must be >= 1")
    result = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for j in range(len(result)):
            result[j] = _gf_mul(result[j], root)
            if j + 1 < len(result):
                result[j] ^= result[j + 1]
        root = _gf_mul(root, 0x02)
    return result


def reed_solomon_remainder(data: bytes, divisor: list[int]) -> bytes:
    """Error-correction codewords for ``data`` under a generator ``divisor``."""
    result = [0] * len(divisor)
    for byte in data:
        factor = byte ^ result.pop(0)
        result.append(0)
        for i, coef in enumerate(divisor):
            result[i] ^= _gf_mul(coef, factor)
    return bytes(result)


class _BitBuffer:
    def __init__(self) -> None:
        self.bits: list[int] = []

    def append(self, value: int, length: int) -> None:
        if length < 0 or value >> length:
            raise QrError("value does not fit in bit length")
        for i in range(length - 1, -1, -1):
            self.bits.append((value >> i) & 1)

    def __len__(self) -> int:
        return len(self.bits)

    def to_bytes(self) -> bytes:
        out = bytearray(len(self.bits) // 8)
        for i, bit in enumerate(self.bits):
            out[i >> 3] |= bit << (7 - (i & 7))
        return bytes(out)


def _data_codewords_for(payload: bytes, version: int, level: str) -> bytes:
    capacity_bits = data_codewords(version, level) * 8
    buf = _BitBuffer()
    buf.append(0b0100, 4)  # byte mode indicator
    buf.append(len(payload), 8 if version <= 9 else 16)
    for byte in payload:
        buf.append(byte, 8)
    if len(buf) > capacity_bits:
        raise QrCapacityError(
            f"{len(payload)} bytes do not fit in version {version}-{level} "
            f"(capacity {byte_capacity(version, level)} bytes)"
        )
    # Terminator, byte alignment, then alternating pad bytes 0xEC / 0x11.
    buf.append(0, min(4, capacity_bits - len(buf)))
    buf.append(0, (-len(buf)) % 8)
    pad = 0xEC
    while len(buf) < capacity_bits:
        buf.append(pad, 8)
        pad ^= 0xEC ^ 0x11
    return buf.to_bytes()


def _interleave_with_ecc(data: bytes, version: int, level: str) -> bytes:
    """Split data into blocks, compute ECC per block, interleave both."""
    num_blocks = _NUM_BLOCKS[level][version]
    ecc_len = _ECC_PER_BLOCK[level][version]
    raw = total_codewords(version)
    num_short = num_blocks - raw % num_blocks
    short_len = raw // num_blocks
    divisor = reed_solomon_divisor(ecc_len)
    blocks: list[bytes] = []
    eccs: list[bytes] = []
    offset = 0
    for i in range(num_blocks):
        data_len = short_len - ecc_len + (0 if i < num_short else 1)
        block = data[offset : offset + data_len]
        offset += data_len
        blocks.append(block)
        eccs.append(reed_solomon_remainder(block, divisor))
    out = bytearray()
    for i in range(max(len(b) for b in blocks)):
        for block in blocks:
            if i < len(block):
                out.append(block[i])
    for i in range(ecc_len):
        for ecc in eccs:
            out.append(ecc[i])
    return bytes(out)


def _mask_bit(mask: int, row: int, col: int) -> bool:
    if mask == 0:
        return (row + col) % 2 == 0
    if mask == 1:
        return row % 2 == 0
    if mask == 2:
        return col % 3 == 0
    if mask == 3:
        return (row + col) % 3 == 0
    if mask == 4:
        return (row // 2 + col // 3) % 2 == 0
    if mask == 5:
        return (row * col) % 2 + (row * col) % 3 == 0
    if mask == 6:
        return ((row * col) % 2 + (row * col) % 3) % 2 == 0
    return ((row + col) % 2 + (row * col) % 3) % 2 == 0


class _Matrix:
    """Mutable module grid; ``None`` = not yet drawn (data area)."""

    def __init__(self, version: int) -> None:
        self.version = version
        self.size = version * 4 + 17
        self.modules: list[list[bool | None]] = [[None] * self.size for _ in range(self.size)]
        self.function: list[list[bool]] = [[False] * self.size for _ in range(self.size)]
        self._draw_function_patterns()

    def _set_function(self, x: int, y: int, dark: bool) -> None:
        if 0 <= x < self.size and 0 <= y < self.size:
            self.modules[y][x] = dark
            self.function[y][x] = True

    def _draw_function_patterns(self) -> None:
        size = self.size
        # Timing patterns.
        for i in range(size):
            self._set_function(6, i, i % 2 == 0)
            self._set_function(i, 6, i % 2 == 0)
        # Finder patterns with separators.
        for cx, cy in ((3, 3), (size - 4, 3), (3, size - 4)):
            for dy in range(-4, 5):
                for dx in range(-4, 5):
                    dist = max(abs(dx), abs(dy))
                    self._set_function(cx + dx, cy + dy, dist != 2 and dist != 4)
        # Alignment patterns (skipping the three finder corners).
        positions = _ALIGNMENT_POSITIONS[self.version]
        for i, cy in enumerate(positions):
            for j, cx in enumerate(positions):
                if (i, j) in ((0, 0), (0, len(positions) - 1), (len(positions) - 1, 0)):
                    continue
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        self._set_function(cx + dx, cy + dy, max(abs(dx), abs(dy)) != 1)
        # Reserve format information (drawn for real once the mask is known)
        # and, for version >= 7, the version information blocks.
        self.draw_format_bits(0)
        if self.version >= 7:
            self._draw_version_bits()

    def draw_format_bits(self, mask: int, level: str = "M") -> None:
        bits = format_bits(level, mask)
        size = self.size

        def bit(i: int) -> bool:
            return ((bits >> i) & 1) != 0

        for i in range(6):
            self._set_function(8, i, bit(i))
        self._set_function(8, 7, bit(6))
        self._set_function(8, 8, bit(7))
        self._set_function(7, 8, bit(8))
        for i in range(9, 15):
            self._set_function(14 - i, 8, bit(i))
        for i in range(8):
            self._set_function(size - 1 - i, 8, bit(i))
        for i in range(8, 15):
            self._set_function(8, size - 15 + i, bit(i))
        self._set_function(8, size - 8, True)  # dark module

    def _draw_version_bits(self) -> None:
        bits = version_bits(self.version)
        for i in range(18):
            dark = ((bits >> i) & 1) != 0
            self._set_function(self.size - 11 + i % 3, i // 3, dark)
            self._set_function(i // 3, self.size - 11 + i % 3, dark)

    def place_data(self, codewords: bytes, mask: int) -> None:
        size = self.size
        total_bits = len(codewords) * 8
        i = 0
        right = size - 1
        while right >= 1:
            if right == 6:
                right = 5  # skip the vertical timing column
            for vert in range(size):
                for j in range(2):
                    x = right - j
                    upward = ((right + 1) & 2) == 0
                    y = size - 1 - vert if upward else vert
                    if not self.function[y][x]:
                        bit = False
                        if i < total_bits:
                            bit = ((codewords[i >> 3] >> (7 - (i & 7))) & 1) != 0
                        if _mask_bit(mask, y, x):
                            bit = not bit
                        self.modules[y][x] = bit
                        i += 1
            right -= 2

    def penalty_score(self) -> int:
        """Total mask-evaluation penalty (spec rules 1-4; lower is better)."""
        size = self.size
        modules = self.modules
        result = 0
        # Rule 1 (runs) and rule 3 (finder-like patterns), rows then columns.
        for transpose in (False, True):
            for a in range(size):
                run_color = False
                run_len = 0
                history = [0] * 7
                for b in range(size):
                    dark = modules[b][a] if transpose else modules[a][b]
                    if dark == run_color:
                        run_len += 1
                        if run_len == 5:
                            result += 3
                        elif run_len > 5:
                            result += 1
                    else:
                        self._add_history(run_len, history)
                        if not run_color:
                            result += self._count_patterns(history) * 40
                        run_color = bool(dark)
                        run_len = 1
                result += self._terminate(run_color, run_len, history) * 40
        # Rule 2: 2x2 blocks of the same colour.
        for y in range(size - 1):
            for x in range(size - 1):
                colour = modules[y][x]
                if (
                    colour == modules[y][x + 1]
                    and colour == modules[y + 1][x]
                    and colour == modules[y + 1][x + 1]
                ):
                    result += 3
        # Rule 4: deviation of the dark-module ratio from 50%.
        dark_count = sum(1 for row in modules for cell in row if cell)
        total = size * size
        k = (abs(dark_count * 20 - total * 10) + total - 1) // total - 1
        result += max(k, 0) * 10
        return result

    def _add_history(self, run: int, history: list[int]) -> None:
        if history[0] == 0:
            run += self.size  # pad with a virtual light border
        history.pop()
        history.insert(0, run)

    @staticmethod
    def _count_patterns(history: list[int]) -> int:
        n = history[1]
        core = (
            n > 0
            and history[2] == n
            and history[3] == n * 3
            and history[4] == n
            and history[5] == n
        )
        if not core:
            return 0
        count = 0
        if history[0] >= n * 4 and history[6] >= n:
            count += 1
        if history[6] >= n * 4 and history[0] >= n:
            count += 1
        return count

    def _terminate(self, run_color: bool, run_len: int, history: list[int]) -> int:
        if run_color:
            self._add_history(run_len, history)
            run_len = 0
        run_len += self.size  # virtual light border
        self._add_history(run_len, history)
        return self._count_patterns(history)


@dataclass(frozen=True)
class QrCode:
    """An encoded QR symbol. ``modules[y][x]`` is True for dark modules."""

    version: int
    error_correction: str
    mask: int
    modules: tuple[tuple[bool, ...], ...]
    payload: bytes = b""

    @property
    def size(self) -> int:
        return len(self.modules)

    def module(self, x: int, y: int) -> bool:
        """Darkness of the module at column ``x``, row ``y`` (0-based)."""
        if not (0 <= x < self.size and 0 <= y < self.size):
            raise IndexError(f"module coordinates out of range: ({x}, {y})")
        return self.modules[y][x]

    def to_svg(self, **kwargs: object) -> str:
        from spanstack_qr.render import to_svg

        return to_svg(self, **kwargs)  # type: ignore[arg-type]

    def to_terminal(self, **kwargs: object) -> str:
        from spanstack_qr.render import to_terminal

        return to_terminal(self, **kwargs)  # type: ignore[arg-type]

    def to_png(self, **kwargs: object) -> bytes:
        from spanstack_qr.render import to_png_bytes

        return to_png_bytes(self, **kwargs)  # type: ignore[arg-type]


def encode(
    data: str | bytes,
    error_correction: str = "M",
    *,
    min_version: int = MIN_VERSION,
    max_version: int = MAX_VERSION,
    mask: int | None = None,
    boost_error_correction: bool = False,
) -> QrCode:
    """Encode ``data`` (str is UTF-8 encoded) as a byte-mode QR symbol.

    The smallest version in ``[min_version, max_version]`` that fits is
    chosen. With ``boost_error_correction`` the EC level is raised as far
    as possible without increasing the version. ``mask`` forces a mask
    pattern (0-7); by default the lowest-penalty mask is selected.
    """
    if isinstance(data, str):
        payload = data.encode("utf-8")
    elif isinstance(data, (bytes, bytearray, memoryview)):
        payload = bytes(data)
    else:
        raise QrError(f"data must be str or bytes, got {type(data).__name__}")
    level = _check_level(error_correction)
    _check_version(min_version)
    _check_version(max_version)
    if min_version > max_version:
        raise QrError("min_version must be <= max_version")
    if mask is not None and not 0 <= mask <= 7:
        raise QrError(f"mask must be 0-7, got {mask}")

    version = None
    for candidate in range(min_version, max_version + 1):
        if len(payload) <= byte_capacity(candidate, level):
            version = candidate
            break
    if version is None:
        raise QrCapacityError(
            f"{len(payload)} bytes exceed version {max_version}-{level} capacity "
            f"of {byte_capacity(max_version, level)} bytes"
        )
    if boost_error_correction:
        for stronger in _LEVEL_ORDER[_LEVEL_ORDER.index(level) + 1 :]:
            if len(payload) <= byte_capacity(version, stronger):
                level = stronger
            else:
                break

    data_cw = _data_codewords_for(payload, version, level)
    codewords = _interleave_with_ecc(data_cw, version, level)

    best: tuple[int, int, _Matrix] | None = None
    for candidate_mask in range(8) if mask is None else (mask,):
        matrix = _Matrix(version)
        matrix.place_data(codewords, candidate_mask)
        matrix.draw_format_bits(candidate_mask, level)
        penalty = matrix.penalty_score()
        if best is None or penalty < best[0]:
            best = (penalty, candidate_mask, matrix)
    assert best is not None
    _, chosen_mask, matrix = best
    modules = tuple(tuple(bool(cell) for cell in row) for row in matrix.modules)
    return QrCode(
        version=version,
        error_correction=level,
        mask=chosen_mask,
        modules=modules,
        payload=payload,
    )
