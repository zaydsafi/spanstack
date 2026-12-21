import hashlib

import pytest

from spanstack_media import (
    AssetInUseError,
    DuplicateChecksumError,
    InMemoryStorage,
    InvalidAssetError,
    MediaLibrary,
    StorageError,
    UnknownAssetError,
    UnknownUsageError,
    VariantSpec,
    __version__,
    check_alt_text,
    sha256_hex,
    variant_plan,
)


def make_library():
    return MediaLibrary(storage=InMemoryStorage())


def register_image(library, name="hero.jpg", data=b"fake-jpeg-bytes", **kwargs):
    kwargs.setdefault("width", 3200)
    kwargs.setdefault("height", 1800)
    return library.register(name, "image/jpeg", data=data, **kwargs)


def test_version():
    assert __version__ == "0.23.0-alpha"


def test_register_from_bytes_computes_size_and_checksum():
    asset = register_image(make_library())
    assert asset.size == len(b"fake-jpeg-bytes")
    assert asset.checksum == hashlib.sha256(b"fake-jpeg-bytes").hexdigest()
    assert asset.id == "asset-1"
    assert asset.is_image and asset.extension == "jpg" and asset.stem == "hero"


def test_register_metadata_only():
    checksum = sha256_hex(b"elsewhere")
    asset = make_library().register("doc.pdf", "application/pdf", size=123, checksum=checksum)
    assert asset.size == 123 and asset.storage_key is None and not asset.is_image


def test_register_requires_data_or_size_and_checksum():
    with pytest.raises(InvalidAssetError):
        make_library().register("a.jpg", "image/jpeg")


def test_register_rejects_mismatched_size_and_checksum():
    library = make_library()
    with pytest.raises(InvalidAssetError):
        library.register("a.jpg", "image/jpeg", data=b"1234", size=99)
    with pytest.raises(InvalidAssetError):
        library.register("a.jpg", "image/jpeg", data=b"1234", checksum=sha256_hex(b"other"))


def test_register_validation_errors():
    library = make_library()
    with pytest.raises(InvalidAssetError):
        library.register("dir/a.jpg", "image/jpeg", data=b"x")
    with pytest.raises(InvalidAssetError):
        library.register("a.jpg", "not-a-mime", data=b"x")
    with pytest.raises(InvalidAssetError):
        library.register("a.jpg", "image/jpeg", data=b"x", width=100)  # height missing
    with pytest.raises(InvalidAssetError):
        library.register("a.jpg", "image/jpeg", size=-1, checksum=sha256_hex(b"x"))
    with pytest.raises(InvalidAssetError):
        library.register("a.jpg", "image/jpeg", size=1, checksum="xyz")


def test_dedupe_returns_existing_asset():
    library = make_library()
    first = register_image(library)
    second = register_image(library, name="copy.jpg")
    assert second.id == first.id
    assert len(library) == 1


def test_dedupe_disabled_raises():
    library = make_library()
    register_image(library)
    with pytest.raises(DuplicateChecksumError):
        register_image(library, name="copy.jpg", dedupe=False)


def test_storage_roundtrip_and_delete():
    storage = InMemoryStorage()
    library = MediaLibrary(storage=storage)
    asset = register_image(library, folder="blog")
    assert asset.storage_key == "blog/asset-1-hero.jpg"
    assert library.get_data(asset.id) == b"fake-jpeg-bytes"
    library.delete(asset.id)
    assert len(storage) == 0
    with pytest.raises(UnknownAssetError):
        library.get(asset.id)


def test_duck_typed_backend_accepted_and_bad_backend_rejected():
    class Backend:
        def __init__(self):
            self.store = {}

        def put(self, key, data):
            self.store[key] = data

        def get(self, key):
            return self.store[key]

        def delete(self, key):
            self.store.pop(key, None)

    library = MediaLibrary(storage=Backend())
    asset = register_image(library)
    assert library.get_data(asset.id) == b"fake-jpeg-bytes"
    with pytest.raises(StorageError):
        MediaLibrary(storage=object())


def test_get_data_without_storage_raises():
    library = MediaLibrary()
    asset = register_image(library)
    with pytest.raises(StorageError):
        library.get_data(asset.id)


def test_in_memory_storage_missing_key():
    with pytest.raises(StorageError):
        InMemoryStorage().get("nope")


def test_folders_normalized_and_created_with_parents():
    library = make_library()
    asset = register_image(library, folder="/blog//2026/")
    assert asset.folder == "blog/2026"
    library.create_folder("products/shoes")
    assert library.folders() == ("", "blog", "blog/2026", "products", "products/shoes")
    with pytest.raises(InvalidAssetError):
        library.create_folder("../escape")


def test_move_and_tags():
    library = make_library()
    asset = register_image(library, tags=["Hero", " hero "])
    assert asset.tags == frozenset({"hero"})
    library.move(asset.id, "archive")
    library.add_tags(asset.id, "Banner")
    library.remove_tags(asset.id, "hero")
    assert asset.folder == "archive"
    assert asset.tags == frozenset({"banner"})
    assert library.all_tags() == ("banner",)


def test_variant_plan_scales_and_never_upscales():
    library = make_library()
    asset = register_image(library, folder="blog")
    plan = {v.name: v for v in variant_plan(asset)}
    assert (plan["thumbnail"].width, plan["thumbnail"].height) == (150, 84)
    assert (plan["medium"].width, plan["medium"].height) == (800, 450)
    assert (plan["large"].width, plan["large"].height) == (1600, 900)
    assert plan["thumbnail"].key == "blog/hero-thumbnail.jpg"
    assert plan["thumbnail"].status == "planned"
    small = register_image(library, name="small.jpg", data=b"small", width=100, height=50)
    thumb = variant_plan(small)[0]
    assert (thumb.width, thumb.height) == (100, 50)


def test_variant_plan_custom_spec_and_format():
    asset = register_image(make_library())
    (variant,) = variant_plan(asset, (VariantSpec("square", 400, 400, format="webp"),))
    assert variant.key == "hero-square.webp" and variant.format == "webp"


def test_variant_plan_without_dimensions_and_non_image():
    library = make_library()
    asset = library.register("mystery.png", "image/png", data=b"png")
    assert variant_plan(asset)[0].width is None
    doc = library.register("doc.pdf", "application/pdf", data=b"pdf")
    with pytest.raises(InvalidAssetError):
        variant_plan(doc)


def test_register_with_plan_variants():
    asset = register_image(make_library(), plan_variants=True)
    assert [v.name for v in asset.variants] == ["thumbnail", "medium", "large"]


def test_usage_attach_detach_and_unused():
    library = make_library()
    hero = register_image(library)
    other = register_image(library, name="other.jpg", data=b"other")
    library.attach(hero.id, "post", "42", role="hero")
    library.attach(hero.id, "post", "42", role="hero")  # idempotent
    assert len(library.usages_for(hero.id)) == 1
    assert library.assets_for_owner("post", "42") == (hero,)
    assert library.unused_assets() == (other,)
    assert library.detach(hero.id, "post", "42") == 1
    assert {a.id for a in library.unused_assets()} == {hero.id, other.id}
    with pytest.raises(UnknownUsageError):
        library.detach(hero.id, "post", "42")


def test_delete_protection_when_in_use_and_force():
    library = make_library()
    asset = register_image(library)
    library.attach(asset.id, "product", "sku-1")
    with pytest.raises(AssetInUseError):
        library.delete(asset.id)
    library.delete(asset.id, force=True)
    assert len(library) == 0
    # Checksum freed: same bytes can be registered again as a new asset.
    again = register_image(library)
    assert again.id != asset.id


def test_alt_text_missing_is_error():
    asset = register_image(make_library())
    (issue,) = check_alt_text(asset)
    assert issue.code == "missing_alt" and issue.severity == "error"


def test_alt_text_filename_as_alt():
    asset = register_image(make_library(), alt_text="hero")
    assert [i.code for i in check_alt_text(asset)] == ["filename_as_alt"]
    asset2 = register_image(make_library(), name="team-photo.jpg", alt_text="Team Photo")
    assert [i.code for i in check_alt_text(asset2)] == ["filename_as_alt"]


def test_alt_text_too_long_and_redundant_prefix():
    asset = register_image(make_library(), alt_text="Image of " + "a cat " * 40)
    codes = [i.code for i in check_alt_text(asset)]
    assert "alt_too_long" in codes and "redundant_prefix" in codes


def test_alt_text_decorative_rules():
    library = make_library()
    ok = register_image(library, decorative=True)
    assert check_alt_text(ok) == ()
    bad = register_image(library, name="b.jpg", data=b"b", decorative=True, alt_text="swirl")
    assert [i.code for i in check_alt_text(bad)] == ["decorative_with_alt"]


def test_alt_text_good_and_non_image_skipped():
    library = make_library()
    good = register_image(library, alt_text="Team reviewing the new dashboard")
    assert check_alt_text(good) == ()
    doc = library.register("doc.pdf", "application/pdf", data=b"pdf")
    assert check_alt_text(doc) == ()


def test_audit_accessibility_and_set_alt_text():
    library = make_library()
    bad = register_image(library)
    register_image(library, name="good.jpg", data=b"good", alt_text="A red bicycle")
    audit = library.audit_accessibility()
    assert list(audit) == [bad.id]
    library.set_alt_text(bad.id, "Sunset over the harbour")
    assert library.audit_accessibility() == {}


def test_search_filters():
    library = make_library()
    hero = register_image(library, folder="blog/2026", tags=["hero"], alt_text="Sunset hero")
    library.register("report.pdf", "application/pdf", data=b"r" * 5000, folder="docs")
    register_image(library, name="thumb.png", data=b"tiny", folder="blog")
    library.attach(hero.id, "post", "1")
    assert library.search("sunset") == (hero,)
    assert len(library.search(folder="blog")) == 2  # includes subfolder blog/2026
    assert library.search(tag="HERO") == (hero,)
    assert len(library.search(mime_prefix="image/")) == 2
    assert len(library.search(min_size=1000)) == 1
    assert len(library.search(max_size=20)) == 2
    assert hero not in library.search(unused_only=True)
    assert library.search("no-match") == ()
