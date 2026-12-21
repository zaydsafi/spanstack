import pytest
from spanstack_runtime import (
    capabilities,
    checksum,
    compress,
    decompress,
    dumps_json,
    loads_json,
    native_available,
    slugify,
    sum_squares,
    word_count,
)
from spanstack_runtime.native import (
    _fallback_checksum,
    _fallback_compress,
    _fallback_decompress,
    _fallback_slugify,
)


def test_checksum_known_value_and_fallback_parity():
    # FNV-1a 64 of empty input is the offset basis.
    assert checksum(b"") == "cbf29ce484222325"
    assert checksum("spanstack") == _fallback_checksum(b"spanstack")


def test_slugify():
    assert slugify("Hello, Spanstack World!") == "hello-spanstack-world"
    assert slugify("  --Already--Slugged--  ") == "already-slugged"
    assert _fallback_slugify("Café au lait") == "cafe-au-lait"


def test_word_count_and_sum_squares():
    assert word_count("Build Anything. Connect Everything.") == 4
    assert word_count("") == 0
    assert sum_squares([1.0, 2.0, 3.0]) == 14.0


def test_compress_round_trip_and_parity():
    data = b"aaaaabbbbbbbbbbbccccc" + bytes(range(256))
    assert decompress(compress(data)) == data
    assert compress(data) == _fallback_compress(data)
    assert _fallback_decompress(compress(data)) == data
    assert compress(b"") == b""
    with pytest.raises((ValueError, Exception)):
        decompress(b"\x01")


def test_json_helpers():
    assert dumps_json({"b": 1, "a": 2}) == '{"a":2,"b":1}'
    assert loads_json('{"a": 1}') == {"a": 1}


def test_capabilities_report():
    caps = capabilities()
    assert caps["native"] is native_available()
    assert caps["backend"] in ("rust", "python")
    assert "checksum" in caps["functions"]
