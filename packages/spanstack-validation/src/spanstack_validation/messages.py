"""Localized validation messages for English (en), Dari (fa) and Pashto (ps).

Templates may use the placeholders ``{field}``, ``{min}``, ``{max}``,
``{expected}`` and ``{choices}``.
"""

from __future__ import annotations

MESSAGES: dict[str, dict[str, str]] = {
    "en": {
        "required": "{field} is required.",
        "type": "{field} must be of type {expected}.",
        "min_length": "{field} must be at least {min} characters long.",
        "max_length": "{field} must be at most {max} characters long.",
        "pattern": "{field} does not match the required pattern.",
        "email": "{field} must be a valid email address.",
        "url": "{field} must be a valid URL.",
        "min_value": "{field} must be at least {min}.",
        "max_value": "{field} must be at most {max}.",
        "date": "{field} must be a valid date (YYYY-MM-DD).",
        "boolean": "{field} must be true or false.",
        "list": "{field} must be a list.",
        "min_items": "{field} must contain at least {min} items.",
        "max_items": "{field} must contain at most {max} items.",
        "choices": "{field} must be one of: {choices}.",
        "unknown": "{field} is not a recognized field.",
        "custom": "{field} is invalid.",
        "invalid_json": "Request body is not valid JSON.",
        "invalid_body": "Request body is invalid or unsupported.",
    },
    "fa": {  # Dari
        "required": "{field} الزامی است.",
        "type": "{field} باید از نوع {expected} باشد.",
        "min_length": "{field} باید دست‌کم {min} نویسه داشته باشد.",
        "max_length": "{field} باید حداکثر {max} نویسه داشته باشد.",
        "pattern": "{field} با الگوی موردنیاز مطابقت ندارد.",
        "email": "{field} باید یک نشانی ایمیل معتبر باشد.",
        "url": "{field} باید یک نشانی اینترنتی معتبر باشد.",
        "min_value": "{field} باید دست‌کم {min} باشد.",
        "max_value": "{field} باید حداکثر {max} باشد.",
        "date": "{field} باید یک تاریخ معتبر باشد (YYYY-MM-DD).",
        "boolean": "{field} باید درست یا نادرست باشد.",
        "list": "{field} باید یک فهرست باشد.",
        "min_items": "{field} باید دست‌کم {min} مورد داشته باشد.",
        "max_items": "{field} باید حداکثر {max} مورد داشته باشد.",
        "choices": "{field} باید یکی از این موارد باشد: {choices}.",
        "unknown": "{field} یک فیلد شناخته‌شده نیست.",
        "custom": "{field} معتبر نیست.",
        "invalid_json": "بدنهٔ درخواست JSON معتبر نیست.",
        "invalid_body": "بدنهٔ درخواست معتبر نیست یا پشتیبانی نمی‌شود.",
    },
    "ps": {  # Pashto
        "required": "{field} اړین دی.",
        "type": "{field} باید د {expected} ډول وي.",
        "min_length": "{field} باید لږ تر لږه {min} توري ولري.",
        "max_length": "{field} باید زیات نه زیات {max} توري ولري.",
        "pattern": "{field} له اړینې بېلګې سره سمون نه خوري.",
        "email": "{field} باید سم برېښنالیک وي.",
        "url": "{field} باید سمه انټرنېټي پته وي.",
        "min_value": "{field} باید لږ تر لږه {min} وي.",
        "max_value": "{field} باید زیات نه زیات {max} وي.",
        "date": "{field} باید سمه نېټه وي (YYYY-MM-DD).",
        "boolean": "{field} باید رښتیا یا دروغ وي.",
        "list": "{field} باید لېست وي.",
        "min_items": "{field} باید لږ تر لږه {min} توکي ولري.",
        "max_items": "{field} باید زیات نه زیات {max} توکي ولري.",
        "choices": "{field} باید له دې څخه یو وي: {choices}.",
        "unknown": "{field} ناپېژندل شوی ډګر دی.",
        "custom": "{field} سم نه دی.",
        "invalid_json": "د غوښتنې بدن سم JSON نه دی.",
        "invalid_body": "د غوښتنې بدن سم نه دی یا ملاتړ نه کېږي.",
    },
}

SUPPORTED_LOCALES = tuple(MESSAGES)


def normalize_locale(locale: str | None) -> str:
    """Return a supported locale code, raising ``ValueError`` otherwise."""
    if locale is None:
        return "en"
    code = locale.replace("_", "-").split("-")[0].lower()
    if code not in MESSAGES:
        raise ValueError(
            f"unsupported locale {locale!r}; supported: {', '.join(SUPPORTED_LOCALES)}"
        )
    return code


def format_message(locale: str, key: str, field: str, **params: object) -> str:
    template = MESSAGES[locale].get(key) or MESSAGES["en"][key]
    values: dict[str, object] = {"field": field, **params}
    try:
        return template.format(**values)
    except (KeyError, IndexError):
        return template
