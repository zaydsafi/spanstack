"""Tests for spanstack-forms."""

from __future__ import annotations

import datetime
import json

import pytest

from spanstack_forms import (
    Form,
    FormField,
    InMemorySubmissionStore,
    SQLiteSubmissionStore,
    Wizard,
    WizardState,
    WizardStep,
    csrf_field,
    make_csrf_token,
    max_length,
    min_length,
    min_value,
    verify_csrf_submission,
    verify_csrf_token,
)


def signup_form() -> Form:
    return Form(
        "signup",
        [
            FormField("name", required=True, label="Full name", help_text="As on ID"),
            FormField("email", type="email", required=True),
            FormField("password", type="password", required=True, validators=[min_length(8)]),
            FormField("age", type="number", validators=[min_value(0)]),
            FormField("birthdate", type="date"),
            FormField(
                "plan", type="select", required=True, choices=[("free", "Free"), ("pro", "Pro")]
            ),
            FormField("color", type="radio", choices=["red", "blue"]),
            FormField("bio", type="textarea"),
            FormField("terms", type="checkbox", required=True),
            FormField("ref", type="hidden"),
        ],
    )


def test_valid_submission_coerces_types() -> None:
    result = signup_form().validate(
        {
            "name": " Ada ",
            "email": "ada@example.com",
            "password": "correct horse",
            "age": "36",
            "birthdate": "1815-12-10",
            "plan": "pro",
            "color": "blue",
            "bio": "hi",
            "terms": "on",
            "ref": "x1",
        }
    )
    assert result.is_valid, result.errors
    assert result.cleaned_data["name"] == "Ada"
    assert result.cleaned_data["age"] == 36
    assert result.cleaned_data["birthdate"] == datetime.date(1815, 12, 10)
    assert result.cleaned_data["terms"] is True


def test_missing_required_and_bad_values_report_per_field() -> None:
    result = signup_form().validate({"email": "not-an-email", "age": "abc", "plan": "enterprise"})
    assert not result.is_valid
    assert result.errors["name"] == ["This field is required."]
    assert "valid email" in result.errors["email"][0]
    assert result.errors["age"] == ["Enter a number."]
    assert result.errors["plan"] == ["Select a valid choice."]
    assert result.errors["terms"] == ["This field is required."]


def test_number_float_and_validator_errors() -> None:
    form = Form("n", [FormField("score", type="number", validators=[min_value(10)])])
    assert form.validate({"score": "2.5"}).errors["score"]
    assert form.validate({"score": "12.5"}).cleaned_data["score"] == 12.5


def test_custom_validator_string_and_exception() -> None:
    def no_admin(value: object) -> str | None:
        return "Reserved name." if value == "admin" else None

    def boom(value: object) -> None:
        raise ValueError("Nope.")

    form = Form("u", [FormField("name", validators=[no_admin, max_length(3), boom])])
    errors = form.validate({"name": "admin"}).errors["name"]
    assert errors == ["Reserved name.", "Must be at most 3 characters.", "Nope."]


def test_render_escapes_xss_in_label_value_help_and_choices() -> None:
    payload = '"><script>alert(1)</script>'
    form = Form(
        "x",
        [
            FormField("name", label=payload, help_text=payload, placeholder=payload),
            FormField("pick", type="select", choices=[(payload, payload)]),
            FormField("note", type="textarea"),
            FormField("kind", type="radio", choices=[(payload, payload)]),
        ],
    )
    html = form.render(
        {"name": payload, "pick": payload, "note": payload, "kind": payload},
        action='"/evil?x="><script>',
        errors={"name": [payload]},
    )
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html
    assert 'value="">' not in html  # attribute cannot be broken out of


def test_render_ui_classes_and_style_opt_in() -> None:
    html = signup_form().render()
    assert 'class="ss-input"' in html
    assert 'class="ss-select"' in html
    assert 'class="ss-btn ss-btn--primary"' in html
    assert "<style>" not in html
    assert "<style>" in signup_form().render(include_style=True)


def test_bound_form_rerenders_values_and_errors_but_not_password() -> None:
    bound = signup_form().bind({"name": "Ada", "password": "secret1", "email": "bad"})
    assert not bound.is_valid
    html = bound.render()
    assert 'value="Ada"' in html
    assert "secret1" not in html
    assert "valid email" in html
    assert 'aria-invalid="true"' in html


def test_checkbox_unchecked_optional_and_checked_values() -> None:
    form = Form("c", [FormField("flag", type="checkbox")])
    assert form.validate({}).cleaned_data == {"flag": False}
    assert form.validate({"flag": "yes"}).cleaned_data == {"flag": True}
    assert form.validate({"flag": "0"}).cleaned_data == {"flag": False}


def test_file_field_from_upload_object_and_multipart_enctype() -> None:
    class Upload:
        filename = "cv.pdf"
        content_type = "application/pdf"
        content = b"12345"
        size = 5

    form = Form("apply", [FormField("cv", type="file", required=True, accept=".pdf")])
    result = form.validate({}, files={"cv": Upload()})
    assert result.is_valid
    assert result.cleaned_data["cv"].filename == "cv.pdf"
    assert result.cleaned_data["cv"].to_dict() == {
        "filename": "cv.pdf",
        "content_type": "application/pdf",
        "size": 5,
    }
    html = form.render()
    assert 'enctype="multipart/form-data"' in html
    assert 'accept=".pdf"' in html
    assert form.validate({}).errors["cv"] == ["This field is required."]


def test_conditional_visible_field_not_required_when_hidden() -> None:
    form = Form(
        "order",
        [
            FormField("delivery", type="select", required=True, choices=["pickup", "ship"]),
            FormField("address", required=True, visible_if=("delivery", "ship")),
        ],
    )
    pickup = form.validate({"delivery": "pickup"})
    assert pickup.is_valid, pickup.errors
    assert "address" not in pickup.cleaned_data
    ship = form.validate({"delivery": "ship"})
    assert ship.errors["address"] == ["This field is required."]
    assert form.validate({"delivery": "ship", "address": "1 Main St"}).is_valid


def test_conditional_required_if_and_render_visibility() -> None:
    form = Form(
        "f",
        [
            FormField("has_pet", type="checkbox"),
            FormField("pet_name", required_if={"field": "has_pet", "truthy": True}),
            FormField("secret", visible_if=lambda data: data.get("has_pet") == "on"),
        ],
    )
    assert form.validate({}).is_valid
    assert form.validate({"has_pet": "on"}).errors["pet_name"]
    assert 'name="secret"' not in form.render({"has_pet": ""})
    assert 'name="secret"' in form.render({"has_pet": "on"})


def test_invalid_schema_rejected() -> None:
    with pytest.raises(ValueError):
        FormField("x", type="bogus")
    with pytest.raises(ValueError):
        FormField("x", type="select")  # choices required
    with pytest.raises(ValueError):
        Form("dup", [FormField("a"), FormField("a")])
    with pytest.raises(ValueError):
        FormField("bad name!")


def test_unsafe_attribute_name_refused() -> None:
    form = Form("f", [FormField("name", attrs={"onclick": "alert(1)"})])
    with pytest.raises(ValueError):
        form.render()


def test_csrf_token_roundtrip_tamper_and_expiry() -> None:
    token = make_csrf_token("s3cret", now=1000)
    assert verify_csrf_token("s3cret", token, now=1000)
    assert not verify_csrf_token("other", token, now=1000)
    assert not verify_csrf_token("s3cret", token + "x", now=1000)
    assert not verify_csrf_token("s3cret", "", now=1000)
    assert not verify_csrf_token("s3cret", None, now=1000)
    assert not verify_csrf_token("s3cret", token, max_age=60, now=2000)
    assert verify_csrf_submission({"csrf_token": token}, "s3cret")
    assert 'name="csrf_token"' in csrf_field(token)
    with pytest.raises(ValueError):
        make_csrf_token("")


def test_form_render_includes_csrf_field() -> None:
    html = signup_form().render(csrf_token='tok"><script>')
    assert 'name="csrf_token"' in html
    assert "<script>" not in html


def make_wizard() -> Wizard:
    return Wizard(
        "checkout",
        [
            WizardStep("Account", [FormField("email", type="email", required=True)]),
            WizardStep(
                "Shipping",
                [
                    FormField("method", type="select", required=True, choices=["pickup", "ship"]),
                    FormField("address", required=True, visible_if=("method", "ship")),
                ],
            ),
            WizardStep("Confirm", [FormField("agree", type="checkbox", required=True)]),
        ],
    )


def test_wizard_flow_next_back_submit() -> None:
    wizard = make_wizard()
    state = wizard.start()
    bad = wizard.handle(state, {"email": "nope", "_wizard_action": "next"})
    assert bad.errors["email"] and state.step == 0
    ok = wizard.handle(state, {"email": "a@example.com", "_wizard_action": "next"})
    assert ok.is_valid and state.step == 1
    back = wizard.handle(state, {"method": "ship", "_wizard_action": "back"})
    assert back.is_valid and state.step == 0
    assert state.data["email"] == "a@example.com"
    wizard.handle(state, {"_wizard_action": "next"})
    assert state.step == 1
    missing = wizard.handle(state, {"method": "ship", "_wizard_action": "next"})
    assert missing.errors["address"] and state.step == 1
    wizard.handle(state, {"method": "ship", "address": "1 Main", "_wizard_action": "next"})
    assert state.step == 2
    done = wizard.handle(state, {"agree": "on", "_wizard_action": "submit"})
    assert done.done and state.completed
    assert done.cleaned_data["email"] == "a@example.com"
    assert done.cleaned_data["agree"] is True


def test_wizard_submit_revalidates_and_jumps_to_bad_step() -> None:
    wizard = make_wizard()
    state = WizardState(step=2, data={"email": "bad", "method": "pickup"})
    result = wizard.handle(state, {"agree": "on", "_wizard_action": "submit"})
    assert not result.done
    assert result.errors["email"]
    assert state.step == 0


def test_wizard_state_roundtrip_and_render() -> None:
    wizard = make_wizard()
    state = WizardState(step=1, data={"email": "a@example.com"})
    restored = WizardState.from_dict(json.loads(json.dumps(state.to_dict())))
    assert restored == state
    html = wizard.render(state, csrf_token="tok")
    assert "Step 2 of 3" in html
    assert 'value="back"' in html and 'value="next"' in html
    assert 'name="csrf_token"' in html
    last = wizard.render(WizardState(step=2))
    assert 'value="submit"' in last


def test_wizard_goto_only_backwards() -> None:
    wizard = make_wizard()
    state = WizardState(step=1)
    wizard.handle(state, {"_wizard_action": "goto:2"})
    assert state.step == 1
    wizard.handle(state, {"_wizard_action": "goto:0"})
    assert state.step == 0


def test_memory_store_crud_and_export() -> None:
    store = InMemorySubmissionStore()
    first = store.save("signup", {"name": "Ada", "age": 36})
    store.save("signup", {"name": "=2+5", "age": 41})
    store.save("other", {"name": "Bob"})
    assert store.count("signup") == 2
    assert store.get(first.id).data["name"] == "Ada"  # type: ignore[union-attr]
    assert [s.id for s in store.list("signup", limit=1)] == [first.id]
    csv_text = store.export_csv("signup")
    assert csv_text.splitlines()[0] == "id,form_name,created_at,name,age"
    assert "'=2+5" in csv_text  # formula-injection guard
    payload = json.loads(store.export_json("signup"))
    assert payload[0]["data"] == {"name": "Ada", "age": 36}
    assert store.delete(first.id) is True
    assert store.delete(first.id) is False


def test_sqlite_store_persists_and_exports(tmp_path) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "subs.db"
    with SQLiteSubmissionStore(path) as store:
        saved = store.save(
            "apply",
            {"when": datetime.date(2026, 1, 2), "cv": {"filename": "a.pdf"}},
            metadata={"ip": "127.0.0.1"},
        )
        assert saved.id >= 1
    with SQLiteSubmissionStore(path) as reopened:
        assert reopened.count("apply") == 1
        loaded = reopened.get(saved.id)
        assert loaded is not None
        assert loaded.data["when"] == "2026-01-02"
        assert loaded.metadata == {"ip": "127.0.0.1"}
        assert "2026-01-02" in reopened.export_csv("apply")
        assert json.loads(reopened.export_json())[0]["form_name"] == "apply"
        assert reopened.delete(saved.id)


def test_defaults_and_unknown_fields_ignored() -> None:
    form = Form("f", [FormField("plan", type="select", choices=["free", "pro"], default="free")])
    assert 'value="free" selected' in form.render()
    result = form.validate({"plan": "pro", "csrf_token": "x", "evil": "y"})
    assert result.cleaned_data == {"plan": "pro"}


def test_date_invalid_and_hidden_field() -> None:
    form = Form("f", [FormField("d", type="date"), FormField("h", type="hidden")])
    assert form.validate({"d": "2026-13-01"}).errors["d"]
    html = form.render({"h": 'v"><b>'})
    assert "<b>" not in html
    assert 'type="hidden"' in html
