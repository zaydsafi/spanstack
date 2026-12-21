# Form builder (`spanstack-forms`)

Status: **TESTED** (0.17.0-alpha). Package README is the source; mirrored here.

Declarative forms for Spanstack: schema, UI-kit HTML rendering (escaped),
validation binding, multi-step wizards, CSRF tokens and submission
storage/export. Depends only on `spanstack-ui`; stdlib otherwise.

```python
from spanstack_forms import (
    Form,
    FormField,
    InMemorySubmissionStore,
    Wizard,
    WizardStep,
    make_csrf_token,
    verify_csrf_submission,
    min_length,
)

form = Form(
    "signup",
    [
        FormField("name", required=True, help_text="As on ID"),
        FormField("email", type="email", required=True),
        FormField("password", type="password", required=True, validators=[min_length(8)]),
        FormField("plan", type="select", required=True, choices=[("free", "Free"), ("pro", "Pro")]),
        FormField("company", required=True, visible_if=("plan", "pro")),
        FormField("terms", type="checkbox", required=True),
    ],
)

token = make_csrf_token(SECRET)  # per-session secret
html = form.render(action="/signup", csrf_token=token, include_style=True)

bound = form.bind(submitted)  # dict of strings (+ files=...)
if verify_csrf_submission(submitted, SECRET) and bound.is_valid:
    store = InMemorySubmissionStore()  # or SQLiteSubmissionStore("subs.db")
    store.save("signup", bound.cleaned_data)
    csv_text = store.export_csv("signup")  # formula-injection guarded
    json_text = store.export_json("signup")
else:
    html = bound.render(action="/signup", csrf_token=token)  # values+errors kept
```

Field types: `text email password number date select radio checkbox
textarea file hidden`. Coercion: number → `int`/`float`, date →
`datetime.date`, checkbox → `bool`, file → `FileValue` (metadata + optional
bytes; exports never include bytes). Validators are callables returning
`None`/`True`, `False`, a message string, or raising `ValueError`;
`min_length/max_length/pattern/min_value/max_value/one_of` are built in.

Conditional fields: `visible_if` / `required_if` accept a callable
`data -> bool`, `("field", value)`, `("field", op, value)` with
`eq/ne/in/not_in/truthy/falsy`, or `{"field": ..., "equals"/"in"/"truthy": ...}`.
Invisible fields are not rendered, not required and excluded from
`cleaned_data`.

## Wizard

```python
wizard = Wizard(
    "checkout",
    [
        WizardStep("Account", [FormField("email", type="email", required=True)]),
        WizardStep("Confirm", [FormField("agree", type="checkbox", required=True)]),
    ],
)
state = wizard.start()  # keep in server-side session
html = wizard.render(state, action="/checkout", csrf_token=token)
result = wizard.handle(state, submitted)  # back/next/submit via buttons
if result.done:
    cleaned = result.cleaned_data
```

Per-step validation on `next`, free `back`/`goto:<earlier>`, final submit
re-validates every step and jumps to the first invalid one. State is a
JSON-safe dict of raw values (`state.to_dict()` / `WizardState.from_dict`);
do not round-trip it through the client unsigned.

## Limits

- CSRF tokens are stateless HMAC tokens: bind them to a session by using a
  per-session secret (or rotate it); optional `max_age` expiry.
- No client-side JS validation/conditional toggling — conditions evaluate
  server-side against current values.
- File fields validate presence/metadata only; size/type policy and storing
  bytes are the caller's job.
- Submission stores keep one JSON document per submission (SQLite table
  `spanstack_form_submissions`), not per-field columns.
