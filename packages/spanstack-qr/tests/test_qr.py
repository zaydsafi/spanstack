# spanstack-qr: encoder structure, spec tables, renderers.
import struct
import zlib

import pytest
from spanstack_qr import (
    QrCapacityError,
    QrError,
    byte_capacity,
    data_codewords,
    encode,
    format_bits,
    reed_solomon_divisor,
    reed_solomon_remainder,
    to_png_bytes,
    to_svg,
    to_terminal,
    total_codewords,
    version_bits,
)

# Published byte-mode capacities, versions 1-10 (ISO/IEC 18004 table).
CAPACITIES = {
    "L": [17, 32, 53, 78, 106, 134, 154, 192, 230, 271],
    "M": [14, 26, 42, 62, 84, 106, 122, 152, 180, 213],
    "Q": [11, 20, 32, 46, 60, 74, 86, 108, 130, 151],
    "H": [7, 14, 24, 34, 44, 58, 64, 84, 98, 119],
}
# Published 15-bit format information strings, [level][mask].
FORMAT_STRINGS = {
    "L": [
        "111011111000100",
        "111001011110011",
        "111110110101010",
        "111100010011101",
        "110011000101111",
        "110001100011000",
        "110110001000001",
        "110100101110110",
    ],
    "M": [
        "101010000010010",
        "101000100100101",
        "101111001111100",
        "101101101001011",
        "100010111111001",
        "100000011001110",
        "100111110010111",
        "100101010100000",
    ],
    "Q": [
        "011010101011111",
        "011000001101000",
        "011111100110001",
        "011101000000110",
        "010010010110100",
        "010000110000011",
        "010111011011010",
        "010101111101101",
    ],
    "H": [
        "001011010001001",
        "001001110111110",
        "001110011100111",
        "001100111010000",
        "000011101100010",
        "000001001010101",
        "000110100001100",
        "000100000111011",
    ],
}
ALIGNMENT = {2: (6, 18), 5: (6, 30), 7: (6, 22, 38), 10: (6, 28, 50)}


def test_byte_capacities_match_published_table():
    for level, expected in CAPACITIES.items():
        assert [byte_capacity(v, level) for v in range(1, 11)] == expected


def test_total_and_data_codewords():
    assert [total_codewords(v) for v in range(1, 11)] == [
        26,
        44,
        70,
        100,
        134,
        172,
        196,
        242,
        292,
        346,
    ]
    assert data_codewords(1, "L") == 19
    assert data_codewords(1, "H") == 9
    assert data_codewords(10, "L") == 274


def test_format_bits_match_published_table():
    for level, strings in FORMAT_STRINGS.items():
        for mask, expected in enumerate(strings):
            assert f"{format_bits(level, mask):015b}" == expected


def test_version_bits_known_values():
    assert f"{version_bits(7):018b}" == "000111110010010100"
    assert f"{version_bits(10):018b}" == "001010010011010011"
    with pytest.raises(QrError):
        version_bits(6)


def test_auto_version_selection():
    assert encode("HELLO WORLD", "Q").version == 1
    assert encode("x" * 17, "L").version == 1
    assert encode("x" * 18, "L").version == 2
    assert encode("x" * 271, "L").version == 10
    assert encode("", "M").version == 1
    qr = encode("hi", "M", min_version=5)
    assert qr.version == 5 and qr.size == 37


def test_capacity_errors():
    with pytest.raises(QrCapacityError):
        encode("x" * 272, "L")
    with pytest.raises(QrCapacityError):
        encode("x" * 20, "L", max_version=1)
    with pytest.raises(QrError):
        encode("hi", "Z")
    with pytest.raises(QrError):
        encode("hi", "M", mask=8)
    with pytest.raises(QrError):
        encode(123)  # type: ignore[arg-type]


def test_finder_patterns_and_separators():
    qr = encode("HELLO WORLD", "Q")
    for ox, oy in ((0, 0), (qr.size - 7, 0), (0, qr.size - 7)):
        for dy in range(7):
            for dx in range(7):
                dist = max(abs(dx - 3), abs(dy - 3))
                assert qr.module(ox + dx, oy + dy) == (dist != 2), (ox + dx, oy + dy)
    # Separators around the top-left finder are light.
    assert all(not qr.module(i, 7) for i in range(8))
    assert all(not qr.module(7, i) for i in range(8))


def test_timing_and_dark_module():
    qr = encode("timing check payload", "M")
    for i in range(8, qr.size - 8):
        assert qr.module(i, 6) == (i % 2 == 0)
        assert qr.module(6, i) == (i % 2 == 0)
    assert qr.module(8, qr.size - 8) is True  # dark module


def test_alignment_patterns():
    for version, positions in ALIGNMENT.items():
        qr = encode("a", "L", min_version=version)
        for cy in positions:
            for cx in positions:
                if (cx, cy) in ((6, 6), (positions[-1], 6), (6, positions[-1])):
                    continue
                assert qr.module(cx, cy) is True
                assert qr.module(cx - 2, cy - 2) is True
                assert qr.module(cx - 1, cy) is False


def test_format_information_placed_in_matrix():
    for level in "LMQH":
        qr = encode("format placement", level)
        bits = format_bits(level, qr.mask)
        # First copy, read back cell by cell.
        read = 0
        cells = [(8, i) for i in range(6)] + [(8, 7), (8, 8), (7, 8)]
        cells += [(14 - i, 8) for i in range(9, 15)]
        for i, (x, y) in enumerate(cells):
            read |= int(qr.module(x, y)) << i
        assert read == bits
        # Second copy.
        read2 = 0
        cells2 = [(qr.size - 1 - i, 8) for i in range(8)]
        cells2 += [(8, qr.size - 15 + i) for i in range(8, 15)]
        for i, (x, y) in enumerate(cells2):
            read2 |= int(qr.module(x, y)) << i
        assert read2 == bits


def test_version_information_placed_in_matrix():
    qr = encode("v", "L", min_version=7)
    bits = version_bits(7)
    for i in range(18):
        expected = ((bits >> i) & 1) != 0
        assert qr.module(qr.size - 11 + i % 3, i // 3) == expected
        assert qr.module(i // 3, qr.size - 11 + i % 3) == expected


def test_deterministic_and_mask_override():
    a = encode("deterministic?", "M")
    b = encode("deterministic?", "M")
    assert a == b
    forced = encode("deterministic?", "M", mask=3)
    assert forced.mask == 3
    assert forced.modules != a.modules or a.mask == 3


def test_boost_error_correction():
    qr = encode("HELLO", "L", boost_error_correction=True)
    assert qr.version == 1 and qr.error_correction == "H"  # 5 bytes fit V1-H
    qr2 = encode("x" * 17, "L", boost_error_correction=True)
    assert qr2.version == 1 and qr2.error_correction == "L"


def test_utf8_and_bytes_payload():
    assert encode("héllo", "M").payload == "héllo".encode()
    assert encode(b"\x00\xff\x10", "M").payload == b"\x00\xff\x10"
    assert encode("héllo", "M").modules == encode("héllo".encode(), "M").modules


def test_reed_solomon_syndrome_is_zero():
    for degree in (7, 10, 18, 28):
        divisor = reed_solomon_divisor(degree)
        data = bytes(range(1, 40))
        ecc = reed_solomon_remainder(data, divisor)
        assert len(ecc) == degree
        assert reed_solomon_remainder(data + ecc, divisor) == bytes(degree)


# --- Independent extraction: unmask, read zigzag, deinterleave, verify. ---


def _function_map(qr):
    size = qr.size
    fn = [[False] * size for _ in range(size)]
    for i in range(size):
        fn[6][i] = fn[i][6] = True
    for ox, oy in ((0, 0), (size - 8, 0), (0, size - 8)):
        for dy in range(8):
            for dx in range(8):
                if 0 <= ox + dx < size and 0 <= oy + dy < size:
                    fn[oy + dy][ox + dx] = True
    for i in range(9):
        fn[8][i] = fn[i][8] = True
    for i in range(8):
        fn[8][size - 1 - i] = True
        fn[size - 1 - i][8] = True
    positions = {
        1: (),
        2: (6, 18),
        3: (6, 22),
        4: (6, 26),
        5: (6, 30),
        6: (6, 34),
        7: (6, 22, 38),
        8: (6, 24, 42),
        9: (6, 26, 46),
        10: (6, 28, 50),
    }
    pos = positions[qr.version]
    for cy in pos:
        for cx in pos:
            if (cx, cy) in ((6, 6), (pos[-1], 6), (6, pos[-1])):
                continue
            for dy in range(-2, 3):
                for dx in range(-2, 3):
                    fn[cy + dy][cx + dx] = True
    if qr.version >= 7:
        for i in range(6):
            for j in range(3):
                fn[i][size - 11 + j] = fn[size - 11 + j][i] = True
    return fn


def _mask_bit(mask, row, col):
    return [
        (row + col) % 2 == 0,
        row % 2 == 0,
        col % 3 == 0,
        (row + col) % 3 == 0,
        (row // 2 + col // 3) % 2 == 0,
        (row * col) % 2 + (row * col) % 3 == 0,
        ((row * col) % 2 + (row * col) % 3) % 2 == 0,
        ((row + col) % 2 + (row * col) % 3) % 2 == 0,
    ][mask]


def _extract_codewords(qr):
    fn = _function_map(qr)
    bits = []
    right = qr.size - 1
    while right >= 1:
        if right == 6:
            right = 5
        for vert in range(qr.size):
            for j in range(2):
                x = right - j
                y = qr.size - 1 - vert if ((right + 1) & 2) == 0 else vert
                if not fn[y][x]:
                    bit = qr.module(x, y)
                    if _mask_bit(qr.mask, y, x):
                        bit = not bit
                    bits.append(int(bit))
        right -= 2
    out = bytearray()
    for i in range(0, len(bits) // 8 * 8, 8):
        byte = 0
        for bit in bits[i : i + 8]:
            byte = byte << 1 | bit
        out.append(byte)
    return bytes(out), bits[len(out) * 8 :]


def _deinterleave(codewords, block_data_lens, ecc_len):
    blocks = [bytearray() for _ in block_data_lens]
    idx = 0
    for i in range(max(block_data_lens)):
        for b, length in enumerate(block_data_lens):
            if i < length:
                blocks[b].append(codewords[idx])
                idx += 1
    eccs = [bytearray() for _ in block_data_lens]
    for _ in range(ecc_len):
        for b in range(len(blocks)):
            eccs[b].append(codewords[idx])
            idx += 1
    assert idx == len(codewords)
    return [bytes(b) for b in blocks], [bytes(e) for e in eccs]


def _payload_from_data(data, version):
    bits = "".join(f"{byte:08b}" for byte in data)
    assert bits[:4] == "0100"  # byte mode
    count_len = 8 if version <= 9 else 16
    count = int(bits[4 : 4 + count_len], 2)
    start = 4 + count_len
    return bytes(int(bits[start + i * 8 : start + i * 8 + 8], 2) for i in range(count))


@pytest.mark.parametrize(
    ("payload", "level", "block_lens", "ecc_len"),
    [
        (b"HELLO WORLD", "Q", [13], 13),  # version 1, single block
        (b"A" * 60, "Q", [15, 15, 16, 16], 18),  # version 5, mixed block sizes
        (b"B" * 260, "L", [68, 68, 69, 69], 18),  # version 10, 16-bit count
        (b"C" * 60, "H", [13, 13, 13, 13, 14], 26),  # version 7-H
    ],
)
def test_extracted_codewords_round_trip(payload, level, block_lens, ecc_len):
    qr = encode(payload, level)
    codewords, remainder = _extract_codewords(qr)
    assert len(codewords) == total_codewords(qr.version)
    assert all(bit == 0 for bit in remainder)
    blocks, eccs = _deinterleave(codewords, block_lens, ecc_len)
    divisor = reed_solomon_divisor(ecc_len)
    for block, ecc in zip(blocks, eccs, strict=True):
        assert reed_solomon_remainder(block, divisor) == ecc
    assert _payload_from_data(b"".join(blocks), qr.version) == payload


def test_hello_world_data_codewords_known_vector():
    # Byte-mode bitstream for "HELLO WORLD" at V1-Q, packed by hand:
    # 0100 | 00001011 | ASCII bytes | terminator+pad to 13 codewords.
    qr = encode("HELLO WORLD", "Q")
    codewords, _ = _extract_codewords(qr)
    assert codewords[:13].hex() == "40b48454c4c4f20574f524c440"
    assert codewords[13:].hex() == "2bf52427abc618b9c42954c59f"


def test_hello_world_matrix_snapshot():
    # Regression snapshot (structural spec checks above are the authority).
    qr = encode("HELLO WORLD", "Q")
    rows = ["".join("#" if c else "." for c in row) for row in qr.modules]
    assert qr.mask == 7
    assert rows[0] == "#######.#..#..#######"
    assert rows[8] == ".#.#.####..#####.##.#"
    assert rows[-1] == "#######...#.#..#.###."


def test_svg_renderer():
    qr = encode("svg", "M")
    svg = to_svg(qr, scale=4, border=2)
    assert svg.startswith("<svg ")
    assert 'viewBox="0 0 25 25"' in svg
    assert 'width="100"' in svg
    assert "<path " in svg and svg.endswith("</svg>")
    assert qr.to_svg() == to_svg(qr)
    with pytest.raises(QrError):
        to_svg(qr, dark='red" onload="x')


def test_terminal_renderer():
    qr = encode("term", "M")
    text = to_terminal(qr, border=2)
    lines = text.split("\n")
    assert len(lines) == (qr.size + 4 + 1) // 2
    assert any("█" in line or "▀" in line for line in lines)
    ansi = to_terminal(qr, border=1, ansi=True)
    assert "\x1b[40m" in ansi and "\x1b[47m" in ansi and "\x1b[0m" in ansi
    assert len(ansi.split("\n")) == qr.size + 2


def test_png_renderer():
    qr = encode("png", "M")
    png = to_png_bytes(qr, scale=3, border=4)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    # Parse chunks, verify CRCs and IHDR dimensions.
    offset = 8
    idat = b""
    dims = None
    while offset < len(png):
        (length,) = struct.unpack(">I", png[offset : offset + 4])
        tag = png[offset + 4 : offset + 8]
        data = png[offset + 8 : offset + 8 + length]
        (crc,) = struct.unpack(">I", png[offset + 8 + length : offset + 12 + length])
        assert crc == zlib.crc32(tag + data) & 0xFFFFFFFF
        if tag == b"IHDR":
            dims = struct.unpack(">II", data[:8])
            assert data[8] == 8 and data[9] == 0  # 8-bit grayscale
        if tag == b"IDAT":
            idat += data
        offset += 12 + length
    expected_dim = (qr.size + 8) * 3
    assert dims == (expected_dim, expected_dim)
    raw = zlib.decompress(idat)
    assert len(raw) == expected_dim * (expected_dim + 1)
    # Quiet zone corner is light, finder corner module is dark.
    assert raw[1] == 255
    finder_row = 4 * 3
    assert raw[finder_row * (expected_dim + 1) + 1 + 4 * 3] == 0
    assert qr.to_png(scale=1, border=0)[:8] == b"\x89PNG\r\n\x1a\n"
