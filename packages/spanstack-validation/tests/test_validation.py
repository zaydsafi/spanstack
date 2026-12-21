import asyncio
from datetime import date, datetime

import pytest
from spanstack_validation import (
    Any,
    Boolean,
    Date,
    Email,
    Integer,
    List,
    Nested,
    Number,
    Schema,
    String,
    Url,
    ValidationError,
    validate,
    validate_async,
    validate_request,
)


def test_required_and_cleaned_output():
    schema = Schema({"name": String(), "age": Integer()})
    assert schema.validate({"name": "  Ali ", "age": "42"}) == {"name": "Ali", "age": 42}
    with pytest.raises(ValidationError) as excinfo:
        schema.validate({"age": 3})
    assert "name" in excinfo.value.errors
    assert excinfo.value.messages
    assert "name" in str(excinfo.value)


def test_required_empty_string_counts_as_missing():
    schema = Schema({"name": String()})
    with pytest.raises(ValidationError) as excinfo:
        schema.validate({"name": "   "})
    assert "required" in excinfo.value.errors["name"][0]


def test_optional_omitted_and_defaults_applied():
    schema = Schema(
        {
            "nick": String(required=False),
            "role": String(required=False, default="user"),
            "tags": List(String(), required=False, default=list),
        }
    )
    first = schema.validate({})
    assert first == {"role": "user", "tags": []}
    first["tags"].append("x")
    assert schema.validate({})["tags"] == []  # callable default is fresh


def test_allow_none():
    schema = Schema({"nick": String(required=False, allow_none=True)})
    assert schema.validate({"nick": None}) == {"nick": None}
    strict = Schema({"nick": String(required=False)})
    assert not strict.is_valid({"nick": None})


def test_integer_coercion_and_bool_rejected():
    schema = Schema({"n": Integer()})
    assert schema.validate({"n": " -7 "}) == {"n": -7}
    assert schema.validate({"n": 4.0}) == {"n": 4}
    for bad in (True, "4.2", "abc", 4.5, [1]):
        assert not schema.is_valid({"n": bad}), bad


def test_number_coercion_and_range():
    schema = Schema({"price": Number(min_value=0, max_value=10)})
    assert schema.validate({"price": "2.5"}) == {"price": 2.5}
    assert schema.validate({"price": 3}) == {"price": 3.0}
    for bad in (-1, 11, "nan", "inf", True):
        assert not schema.is_valid({"price": bad}), bad
    with pytest.raises(ValidationError) as excinfo:
        schema.validate({"price": 99})
    assert "at most 10" in excinfo.value.errors["price"][0]


def test_boolean_coercion():
    schema = Schema({"flag": Boolean()})
    for raw, expected in [
        (True, True),
        ("yes", True),
        ("OFF", False),
        ("0", False),
        (1, True),
        (0, False),
    ]:
        assert schema.validate({"flag": raw}) == {"flag": expected}
    for bad in ("maybe", 2, []):
        assert not schema.is_valid({"flag": bad})


def test_string_constraints_and_pattern_fullmatch():
    schema = Schema({"code": String(min_length=2, max_length=4, pattern=r"[A-Z]+")})
    assert schema.validate({"code": "AB"}) == {"code": "AB"}
    for bad in ("A", "ABCDE", "Ab", "xABx"):
        assert not schema.is_valid({"code": bad}), bad


def test_string_choices_and_no_strip():
    schema = Schema(
        {"color": String(choices=["red", "blue"]), "raw": String(strip=False, required=False)}
    )
    assert schema.validate({"color": "red", "raw": " x "}) == {"color": "red", "raw": " x "}
    with pytest.raises(ValidationError) as excinfo:
        schema.validate({"color": "green"})
    assert "red, blue" in excinfo.value.errors["color"][0]


def test_email_and_url():
    schema = Schema({"email": Email(), "site": Url()})
    ok = {"email": "a.b@example.com", "site": "https://example.com/x?y=1"}
    assert schema.validate(ok) == ok
    for bad in (
        {"email": "nope", "site": "https://example.com"},
        {"email": "a@b", "site": "https://example.com"},
        {"email": "a@b.com", "site": "ftp://example.com"},
        {"email": "a@b.com", "site": "example.com"},
        {"email": "a@b.com", "site": "https://"},
    ):
        assert not schema.is_valid(bad), bad


def test_date_field():
    schema = Schema({"born": Date()})
    assert schema.validate({"born": "2000-01-31"}) == {"born": date(2000, 1, 31)}
    assert schema.validate({"born": date(2001, 2, 3)}) == {"born": date(2001, 2, 3)}
    assert schema.validate({"born": datetime(2001, 2, 3, 4, 5)}) == {"born": date(2001, 2, 3)}
    assert not schema.is_valid({"born": "31/01/2000"})
    assert not schema.is_valid({"born": 20000131})


def test_list_items_paths_and_bounds():
    schema = Schema({"tags": List(String(min_length=2), min_items=1, max_items=3)})
    assert schema.validate({"tags": ("ab", "cd")}) == {"tags": ["ab", "cd"]}
    with pytest.raises(ValidationError) as excinfo:
        schema.validate({"tags": ["ok", "x", 5]})
    assert set(excinfo.value.errors) == {"tags[1]", "tags[2]"}
    assert not schema.is_valid({"tags": []})
    assert not schema.is_valid({"tags": ["aa"] * 4})
    assert not schema.is_valid({"tags": "aa"})


def test_nested_paths():
    schema = Schema({"address": Nested({"city": String(), "zip": String(required=False)})})
    data = {"address": {"city": "Kabul", "zip": "1001"}}
    assert schema.validate(data) == data
    with pytest.raises(ValidationError) as excinfo:
        schema.validate({"address": {"zip": 5}})
    assert set(excinfo.value.errors) == {"address.city", "address.zip"}
    assert not schema.is_valid({"address": "Kabul"})


def test_nested_schema_object_and_list_of_nested():
    item = Schema({"qty": Integer(min_value=1)})
    schema = Schema({"items": List(Nested(item))})
    assert schema.validate({"items": [{"qty": "2"}]}) == {"items": [{"qty": 2}]}
    with pytest.raises(ValidationError) as excinfo:
        schema.validate({"items": [{"qty": 1}, {"qty": 0}]})
    assert "items[1].qty" in excinfo.value.errors


def test_unknown_modes():
    fields = {"name": String()}
    assert Schema(fields).validate({"name": "a", "extra": 1}) == {"name": "a"}
    assert Schema(fields, unknown="keep").validate({"name": "a", "extra": 1}) == {
        "name": "a",
        "extra": 1,
    }
    with pytest.raises(ValidationError) as excinfo:
        Schema(fields, unknown="raise").validate({"name": "a", "extra": 1})
    assert "extra" in excinfo.value.errors
    with pytest.raises(ValueError):
        Schema(fields, unknown="bogus")


def test_required_if_tuple_and_callable():
    schema = Schema(
        {
            "kind": String(choices=["person", "company"]),
            "tax_id": String(required=False, required_if=("kind", "company")),
            "guardian": String(required=False, required_if=lambda d: d.get("age", 99) < 18),
            "age": Integer(required=False),
        }
    )
    assert schema.is_valid({"kind": "person", "age": 30})
    assert not schema.is_valid({"kind": "company"})
    assert schema.is_valid({"kind": "company", "tax_id": "T1"})
    assert not schema.is_valid({"kind": "person", "age": 10})
    assert schema.is_valid({"kind": "person", "age": 10, "guardian": "Mom"})


def test_custom_validators_sync():
    def even(value):
        return value % 2 == 0 or "must be even"

    def not_equal_to_other(value, data):
        return value != data.get("other")

    schema = Schema(
        {
            "n": Integer(validators=[even]),
            "other": Integer(required=False),
            "m": Integer(required=False, validators=[not_equal_to_other]),
        }
    )
    assert schema.is_valid({"n": 4, "other": 1, "m": 2})
    with pytest.raises(ValidationError) as excinfo:
        schema.validate({"n": 3})
    assert excinfo.value.errors["n"] == ["must be even"]
    with pytest.raises(ValidationError) as excinfo:
        schema.validate({"n": 4, "other": 2, "m": 2})
    assert "invalid" in excinfo.value.errors["m"][0]


def test_async_validator_requires_validate_async():
    async def unique(value):
        await asyncio.sleep(0)
        return value != "taken" or "already taken"

    schema = Schema({"username": String(validators=[unique])})
    with pytest.raises(TypeError, match="validate_async"):
        schema.validate({"username": "free"})

    async def run():
        assert await schema.validate_async({"username": "free"}) == {"username": "free"}
        with pytest.raises(ValidationError):
            await schema.validate_async({"username": "taken"})

    asyncio.run(run())


def test_async_validator_inside_nested_and_list():
    async def positive(value):
        return value > 0

    schema = Schema({"box": Nested({"nums": List(Integer(validators=[positive]))})})

    async def run():
        assert await schema.validate_async({"box": {"nums": [1, 2]}}) == {"box": {"nums": [1, 2]}}
        with pytest.raises(ValidationError) as excinfo:
            await schema.validate_async({"box": {"nums": [1, -1]}})
        assert "box.nums[1]" in excinfo.value.errors

    asyncio.run(run())


def test_localized_messages_fa_and_ps():
    fields = {"name": String(min_length=3)}
    english = Schema(fields).errors({})
    dari = Schema(fields, locale="fa").errors({})
    pashto = Schema(fields, locale="ps").errors({})
    assert "required" in english["name"][0]
    assert "الزامی" in dari["name"][0]
    assert "اړین" in pashto["name"][0]
    assert "name" in dari["name"][0] and "name" in pashto["name"][0]
    # Per-call override and placeholder formatting.
    too_short = Schema(fields).errors({"name": "ab"}, locale="fa")
    assert "3" in too_short["name"][0]
    assert too_short["name"][0] != Schema(fields).errors({"name": "ab"})["name"][0]
    # German is supported; a truly unknown locale still raises.
    assert "erforderlich" in Schema(fields, locale="de").errors({})["name"][0]
    with pytest.raises(ValueError):
        Schema(fields, locale="xx")


def test_module_level_validate_and_any():
    assert validate({"payload": Any()}, {"payload": {"x": [1]}}) == {"payload": {"x": [1]}}
    assert validate({"n": Integer()}, {"n": "5"}, locale="ps") == {"n": 5}

    async def run():
        assert await validate_async({"n": Integer()}, {"n": 5}) == {"n": 5}

    asyncio.run(run())


def test_non_mapping_data_and_errors_helper():
    schema = Schema({"name": String()})
    assert schema.errors({"name": "a"}) == {}
    with pytest.raises(ValidationError):
        schema.validate(["not", "a", "dict"])  # type: ignore[arg-type]
    assert not schema.is_valid("nope")  # type: ignore[arg-type]


def test_to_json_schema():
    schema = Schema(
        {
            "name": String(min_length=1, max_length=50),
            "email": Email(),
            "age": Integer(min_value=0, required=False),
            "born": Date(required=False),
            "role": String(choices=["admin", "user"], required=False, default="user"),
            "tags": List(String(), min_items=1),
            "address": Nested({"city": String()}),
            "nick": String(required=False, allow_none=True),
        },
        unknown="raise",
    )
    js = schema.to_json_schema()
    assert js["type"] == "object"
    assert js["additionalProperties"] is False
    assert set(js["required"]) == {"name", "email", "tags", "address"}
    props = js["properties"]
    assert props["name"] == {"type": "string", "minLength": 1, "maxLength": 50}
    assert props["email"]["format"] == "email"
    assert props["age"] == {"type": "integer", "minimum": 0}
    assert props["born"] == {"type": "string", "format": "date"}
    assert props["role"]["enum"] == ["admin", "user"]
    assert props["role"]["default"] == "user"
    assert props["tags"]["items"] == {"type": "string"}
    assert props["tags"]["minItems"] == 1
    assert props["address"]["properties"]["city"] == {"type": "string"}
    assert props["nick"]["type"] == ["string", "null"]
    assert String().to_json_schema() == {"type": "string"}


class FakeJsonRequest:
    def __init__(self, payload=None, error=None):
        self.headers = {"content-type": "application/json"}
        self._payload = payload
        self._error = error

    async def json(self):
        if self._error is not None:
            raise self._error
        return self._payload


class FakeFormRequest:
    def __init__(self, form_data):
        self.headers = {"Content-Type": "application/x-www-form-urlencoded"}
        self._form_data = form_data

    async def form(self):
        return self._form_data


class FakeBodyRequest:
    def __init__(self, body: bytes, content_type: str):
        self.headers = {"content-type": content_type}
        self._body = body

    async def body(self):
        return self._body

    async def json(self):
        import json

        return json.loads(self._body)


def test_validate_request_json():
    schema = Schema({"name": String(), "age": Integer()})

    async def run():
        request = FakeJsonRequest({"name": " Ali ", "age": "30"})
        assert await validate_request(request, schema) == {"name": "Ali", "age": 30}
        with pytest.raises(ValidationError) as excinfo:
            await validate_request(FakeJsonRequest({"name": "Ali"}), schema)
        assert "age" in excinfo.value.errors

    asyncio.run(run())


def test_validate_request_bad_json_and_non_object():
    schema = Schema({"name": String()})

    async def run():
        with pytest.raises(ValidationError) as excinfo:
            await validate_request(FakeJsonRequest(error=ValueError("bad")), schema)
        assert "_body" in excinfo.value.errors
        with pytest.raises(ValidationError) as excinfo:
            await validate_request(FakeJsonRequest([1, 2]), schema)
        assert "_body" in excinfo.value.errors

    asyncio.run(run())


def test_validate_request_form_coerces_and_drops_empty_optional():
    schema = Schema(
        {"name": String(), "age": Integer(), "nick": String(required=False), "flag": Boolean()}
    )

    async def run():
        request = FakeFormRequest({"name": "Sara", "age": "25", "nick": "", "flag": "yes"})
        cleaned = await validate_request(request, schema)
        assert cleaned == {"name": "Sara", "age": 25, "flag": True}

    asyncio.run(run())


def test_validate_request_urlencoded_body_without_form_method():
    schema = Schema({"name": String(), "tags": List(String(), required=False)})

    async def run():
        request = FakeBodyRequest(b"name=Ali&tags=a&tags=b", "application/x-www-form-urlencoded")
        assert await validate_request(request, schema) == {"name": "Ali", "tags": ["a", "b"]}

    asyncio.run(run())


def test_validate_request_unsupported_content_type():
    schema = Schema({"name": String()})

    async def run():
        request = FakeBodyRequest(b"hello", "text/plain")
        with pytest.raises(ValidationError) as excinfo:
            await validate_request(request, schema)
        assert "_body" in excinfo.value.errors

    asyncio.run(run())
