# Milestone 10 native parity: Rust vs Python fallback vs stdlib definitions.
import json
import math
import random
import struct

import pytest
from spanstack_runtime import (
    base64_decode,
    base64_encode,
    capabilities,
    compress_lz,
    cosine_similarity,
    crc32,
    decompress_lz,
    dumps_json,
    escape_json_string,
    groupby_aggregate,
    html_escape,
    native_available,
    parse_csv,
    slugify,
    url_decode,
    url_encode,
    vector_top_k,
)
from spanstack_runtime import native as native_mod

F = native_mod  # _fallback_* twins


def test_capabilities_lists_m10_functions():
    functions = capabilities()["functions"]
    for name in ("crc32", "compress_lz", "parse_csv", "vector_top_k", "groupby_aggregate"):
        assert name in functions


def test_crc32_parity_and_known_value():
    assert crc32(b"123456789") == 0xCBF43926
    for data in (b"", b"spanstack", bytes(range(256)) * 4):
        assert crc32(data) == F._fallback_crc32(data)


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Café au lait", "cafe-au-lait"),
        ("Naïve façade señor", "naive-facade-senor"),
        ("Zürich Ångström", "zurich-angstrom"),
        ("Łódź", "odz"),  # ł/ź: ź transliterates, ł has no ASCII decomposition
        ("e\u0301clair", "eclair"),
        ("Hello, Spanstack World!", "hello-spanstack-world"),
    ],
)
def test_slugify_transliteration_parity(text, expected):
    assert slugify(text) == expected
    assert slugify(text) == F._fallback_slugify(text)


JSON_CASES = [
    None,
    True,
    0,
    -17,
    2**62,
    1.0,
    2.5,
    0.1,
    1e16,
    1.5e-5,
    123456789.123456789,
    'café 😀 "quoted" \\ \n\t\u0001',
    [1, "two", 3.0, None, [True]],
    {"b": 1, "a": {"z": [1, 2], "y": "x"}},
    {"nested": [{"k": "v"}] * 3},
    (1, 2, 3),
]


@pytest.mark.parametrize("ensure_ascii", [False, True])
@pytest.mark.parametrize("sort_keys", [True, False])
def test_dumps_json_matches_stdlib(ensure_ascii, sort_keys):
    for case in JSON_CASES:
        expected = json.dumps(
            case, ensure_ascii=ensure_ascii, separators=(",", ":"), sort_keys=sort_keys
        )
        assert dumps_json(case, ensure_ascii=ensure_ascii, sort_keys=sort_keys) == expected
        assert F._fallback_dumps_json(case, ensure_ascii, sort_keys) == expected


def test_dumps_json_float_fuzz_parity():
    rng = random.Random(7)
    for _ in range(3000):
        value = struct.unpack("<d", struct.pack("<Q", rng.getrandbits(64)))[0]
        if math.isnan(value) or math.isinf(value):
            continue
        assert dumps_json([value]) == json.dumps([value], separators=(",", ":"))


def test_dumps_json_fallback_for_unsupported():
    assert dumps_json({1: "int key"}) == '{"1":"int key"}'
    assert dumps_json(2**80) == str(2**80)
    with pytest.raises(TypeError):
        dumps_json({1, 2})


def test_escape_json_string_parity():
    for text in ("plain", 'a"b\\c\nd', "café", "😀", "\u0001\u001f"):
        for ensure_ascii in (False, True):
            assert escape_json_string(text, ensure_ascii=ensure_ascii) == (
                F._fallback_escape_json_string(text, ensure_ascii)
            )


def test_lz_round_trip_and_byte_parity():
    samples = [
        b"",
        b"a",
        b"the quick brown fox jumps over the lazy dog. " * 20,
        bytes(range(256)) * 8,
        b"a" * 5000,
        random.Random(3).randbytes(2000),
    ]
    for data in samples:
        compressed = compress_lz(data)
        assert compressed == F._fallback_compress_lz(data)  # byte-identical
        assert decompress_lz(compressed) == data
        assert F._fallback_decompress_lz(compressed) == data
    text = b"the quick brown fox jumps over the lazy dog. " * 20
    assert len(compress_lz(text)) < len(text) // 2
    with pytest.raises(ValueError):
        decompress_lz(b"\x09")
    with pytest.raises(ValueError):
        decompress_lz(b"\x01\x05\x00\x03\x00")


CSV_CASES = [
    "a,b,c\n1,2,3\n",
    'a,"x,y","q""z"\r\n\r\nb,,c,',
    '"multi\nline",2',
    "",
    "single",
    'x"y,z',
    '"ab"cd,ef',
    "a\rb\r\nc\n",
]


def test_parse_csv_parity():
    for text in CSV_CASES:
        assert parse_csv(text) == F._fallback_parse_csv(text), repr(text)


def test_html_url_base64_parity():
    for text in ('<a href="x">&\'</a>', "plain", "a&b<c>d"):
        assert html_escape(text) == F._fallback_html_escape(text)
        assert html_escape(text, quote=False) == F._fallback_html_escape(text, False)
    for text, safe in (("a b/ç~", ""), ("a/b?c=d", "/"), ("100% sure+", "")):
        assert url_encode(text, safe=safe) == F._fallback_url_encode(text, safe)
    for text in ("a%20b%2F%C3%A7", "100%+sure%zz", "%41%42", "café"):
        assert url_decode(text) == F._fallback_url_decode(text)
    for data in (b"", b"f", b"foo", b"hello world", bytes(range(256))):
        encoded = base64_encode(data)
        assert encoded == F._fallback_base64_encode(data)
        assert base64_decode(encoded) == data
        assert base64_decode(encoded + "\n") == data
    with pytest.raises(ValueError):
        base64_decode("Zm9")


def test_cosine_topk_groupby_parity():
    a, b = [1.0, 2.0, 3.0], [4.0, 5.0, 6.0]
    assert cosine_similarity(a, b) == pytest.approx(F._fallback_cosine_similarity(a, b))
    assert cosine_similarity([0.0], [1.0]) == 0.0
    with pytest.raises(ValueError):
        cosine_similarity([1.0], [1.0, 2.0])

    vectors = [[0.0, 1.0], [1.0, 0.0], [1.0, 1.0], [2.0, 0.0]]
    top = vector_top_k([1.0, 0.0], vectors, k=3)
    assert [index for index, _ in top] == [1, 3, 2]  # tie broken by index
    fallback_top = F._fallback_vector_top_k([1.0, 0.0], vectors, 3)
    assert [i for i, _ in top] == [i for i, _ in fallback_top]
    assert [s for _, s in top] == pytest.approx([s for _, s in fallback_top])

    keys = ["a", "b", "a", "c", "b", "a"]
    values = [1.0, 10.0, 3.0, 5.0, 20.0, 2.0]
    for op in ("sum", "count", "mean", "min", "max"):
        result = groupby_aggregate(keys, values, op)
        assert result == F._fallback_groupby_aggregate(keys, values, op)
        assert list(result) == ["a", "b", "c"]  # first-seen order
    with pytest.raises(ValueError):
        groupby_aggregate(keys, values, "median")
    with pytest.raises(ValueError):
        groupby_aggregate(keys, [1.0], "sum")


def test_native_actually_used_when_available():
    # In CI/dev the extension is built via maturin; when it is absent the
    # fallback path is exercised instead and this test is informational.
    if native_available():
        assert native_mod._native is not None
        assert hasattr(native_mod._native, "dumps_json")
