"""Localized validation messages for Spanstack's global locale set.

Supported locales: ``en`` (English), ``es`` (Spanish), ``fr`` (French),
``de`` (German), ``pt`` (Portuguese), ``ru`` (Russian), ``ar`` (Arabic),
``ur`` (Urdu), ``hi`` (Hindi), ``zh`` (Chinese), ``ja`` (Japanese),
``tr`` (Turkish), ``fa`` (Dari/Persian) and ``ps`` (Pashto).

Region/script tags resolve through a fallback chain to the base language
(``es-MX`` -> ``es``, ``zh-Hant-TW`` -> ``zh``, ``pt-BR`` -> ``pt``);
``prs``/``dari`` map to ``fa`` and ``pus`` to ``ps``.

Templates may use the placeholders ``{field}``, ``{min}``, ``{max}``,
``{expected}`` and ``{choices}``.

The non-English catalogs are starter/draft translations: they cover every
key with the same placeholders, but should be reviewed by a native speaker
before being relied on in production.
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
    "es": {  # Spanish (starter/draft)
        "required": "{field} es obligatorio.",
        "type": "{field} debe ser de tipo {expected}.",
        "min_length": "{field} debe tener al menos {min} caracteres.",
        "max_length": "{field} debe tener como máximo {max} caracteres.",
        "pattern": "{field} no coincide con el patrón requerido.",
        "email": "{field} debe ser una dirección de correo electrónico válida.",
        "url": "{field} debe ser una URL válida.",
        "min_value": "{field} debe ser al menos {min}.",
        "max_value": "{field} debe ser como máximo {max}.",
        "date": "{field} debe ser una fecha válida (YYYY-MM-DD).",
        "boolean": "{field} debe ser verdadero o falso.",
        "list": "{field} debe ser una lista.",
        "min_items": "{field} debe contener al menos {min} elementos.",
        "max_items": "{field} debe contener como máximo {max} elementos.",
        "choices": "{field} debe ser uno de: {choices}.",
        "unknown": "{field} no es un campo reconocido.",
        "custom": "{field} no es válido.",
        "invalid_json": "El cuerpo de la solicitud no es JSON válido.",
        "invalid_body": "El cuerpo de la solicitud no es válido o no es compatible.",
    },
    "fr": {  # French (starter/draft)
        "required": "{field} est requis.",
        "type": "{field} doit être de type {expected}.",
        "min_length": "{field} doit comporter au moins {min} caractères.",
        "max_length": "{field} doit comporter au plus {max} caractères.",
        "pattern": "{field} ne correspond pas au motif requis.",
        "email": "{field} doit être une adresse e-mail valide.",
        "url": "{field} doit être une URL valide.",
        "min_value": "{field} doit être au moins {min}.",
        "max_value": "{field} doit être au plus {max}.",
        "date": "{field} doit être une date valide (YYYY-MM-DD).",
        "boolean": "{field} doit être vrai ou faux.",
        "list": "{field} doit être une liste.",
        "min_items": "{field} doit contenir au moins {min} éléments.",
        "max_items": "{field} doit contenir au plus {max} éléments.",
        "choices": "{field} doit être l'un de : {choices}.",
        "unknown": "{field} n'est pas un champ reconnu.",
        "custom": "{field} est invalide.",
        "invalid_json": "Le corps de la requête n'est pas un JSON valide.",
        "invalid_body": "Le corps de la requête est invalide ou non pris en charge.",
    },
    "de": {  # German (starter/draft)
        "required": "{field} ist erforderlich.",
        "type": "{field} muss vom Typ {expected} sein.",
        "min_length": "{field} muss mindestens {min} Zeichen lang sein.",
        "max_length": "{field} darf höchstens {max} Zeichen lang sein.",
        "pattern": "{field} entspricht nicht dem erforderlichen Muster.",
        "email": "{field} muss eine gültige E-Mail-Adresse sein.",
        "url": "{field} muss eine gültige URL sein.",
        "min_value": "{field} muss mindestens {min} sein.",
        "max_value": "{field} darf höchstens {max} sein.",
        "date": "{field} muss ein gültiges Datum sein (YYYY-MM-DD).",
        "boolean": "{field} muss wahr oder falsch sein.",
        "list": "{field} muss eine Liste sein.",
        "min_items": "{field} muss mindestens {min} Elemente enthalten.",
        "max_items": "{field} darf höchstens {max} Elemente enthalten.",
        "choices": "{field} muss eines der folgenden sein: {choices}.",
        "unknown": "{field} ist kein bekanntes Feld.",
        "custom": "{field} ist ungültig.",
        "invalid_json": "Der Anfragetext ist kein gültiges JSON.",
        "invalid_body": "Der Anfragetext ist ungültig oder wird nicht unterstützt.",
    },
    "pt": {  # Portuguese (starter/draft)
        "required": "{field} é obrigatório.",
        "type": "{field} deve ser do tipo {expected}.",
        "min_length": "{field} deve ter pelo menos {min} caracteres.",
        "max_length": "{field} deve ter no máximo {max} caracteres.",
        "pattern": "{field} não corresponde ao padrão exigido.",
        "email": "{field} deve ser um endereço de e-mail válido.",
        "url": "{field} deve ser uma URL válida.",
        "min_value": "{field} deve ser pelo menos {min}.",
        "max_value": "{field} deve ser no máximo {max}.",
        "date": "{field} deve ser uma data válida (YYYY-MM-DD).",
        "boolean": "{field} deve ser verdadeiro ou falso.",
        "list": "{field} deve ser uma lista.",
        "min_items": "{field} deve conter pelo menos {min} itens.",
        "max_items": "{field} deve conter no máximo {max} itens.",
        "choices": "{field} deve ser um de: {choices}.",
        "unknown": "{field} não é um campo reconhecido.",
        "custom": "{field} é inválido.",
        "invalid_json": "O corpo da solicitação não é JSON válido.",
        "invalid_body": "O corpo da solicitação é inválido ou não é suportado.",
    },
    "ru": {  # Russian (starter/draft)
        "required": "Поле {field} обязательно.",
        "type": "Поле {field} должно быть типа {expected}.",
        "min_length": "Поле {field} должно содержать не менее {min} символов.",
        "max_length": "Поле {field} должно содержать не более {max} символов.",
        "pattern": "Поле {field} не соответствует требуемому шаблону.",
        "email": "Поле {field} должно быть действительным адресом электронной почты.",
        "url": "Поле {field} должно быть действительным URL.",
        "min_value": "Поле {field} должно быть не менее {min}.",
        "max_value": "Поле {field} должно быть не более {max}.",
        "date": "Поле {field} должно быть действительной датой (YYYY-MM-DD).",
        "boolean": "Поле {field} должно быть true или false.",
        "list": "Поле {field} должно быть списком.",
        "min_items": "Поле {field} должно содержать не менее {min} элементов.",
        "max_items": "Поле {field} должно содержать не более {max} элементов.",
        "choices": "Поле {field} должно быть одним из: {choices}.",
        "unknown": "Поле {field} не распознано.",
        "custom": "Поле {field} недействительно.",
        "invalid_json": "Тело запроса не является действительным JSON.",
        "invalid_body": "Тело запроса недействительно или не поддерживается.",
    },
    "ar": {  # Arabic (starter/draft)
        "required": "{field} مطلوب.",
        "type": "يجب أن يكون {field} من نوع {expected}.",
        "min_length": "يجب أن يكون طول {field} على الأقل {min} حرفًا.",
        "max_length": "يجب ألا يتجاوز طول {field} {max} حرفًا.",
        "pattern": "{field} لا يطابق النمط المطلوب.",
        "email": "يجب أن يكون {field} عنوان بريد إلكتروني صالحًا.",
        "url": "يجب أن يكون {field} عنوان URL صالحًا.",
        "min_value": "يجب أن يكون {field} على الأقل {min}.",
        "max_value": "يجب ألا يتجاوز {field} {max}.",
        "date": "يجب أن يكون {field} تاريخًا صالحًا (YYYY-MM-DD).",
        "boolean": "يجب أن يكون {field} صحيحًا أو خطأ.",
        "list": "يجب أن يكون {field} قائمة.",
        "min_items": "يجب أن يحتوي {field} على {min} عناصر على الأقل.",
        "max_items": "يجب ألا يحتوي {field} على أكثر من {max} عناصر.",
        "choices": "يجب أن يكون {field} واحدًا من: {choices}.",
        "unknown": "{field} ليس حقلًا معروفًا.",
        "custom": "{field} غير صالح.",
        "invalid_json": "نص الطلب ليس JSON صالحًا.",
        "invalid_body": "نص الطلب غير صالح أو غير مدعوم.",
    },
    "ur": {  # Urdu (starter/draft)
        "required": "{field} ضروری ہے۔",
        "type": "{field} کی قسم {expected} ہونی چاہیے۔",
        "min_length": "{field} کم از کم {min} حروف کا ہونا چاہیے۔",
        "max_length": "{field} زیادہ سے زیادہ {max} حروف کا ہونا چاہیے۔",
        "pattern": "{field} مطلوبہ پیٹرن سے مطابقت نہیں رکھتا۔",
        "email": "{field} درست ای میل پتہ ہونا چاہیے۔",
        "url": "{field} درست URL ہونا چاہیے۔",
        "min_value": "{field} کم از کم {min} ہونا چاہیے۔",
        "max_value": "{field} زیادہ سے زیادہ {max} ہونا چاہیے۔",
        "date": "{field} درست تاریخ ہونی چاہیے (YYYY-MM-DD)۔",
        "boolean": "{field} true یا false ہونا چاہیے۔",
        "list": "{field} فہرست ہونی چاہیے۔",
        "min_items": "{field} میں کم از کم {min} آئٹمز ہونے چاہئیں۔",
        "max_items": "{field} میں زیادہ سے زیادہ {max} آئٹمز ہونے چاہئیں۔",
        "choices": "{field} ان میں سے ایک ہونا چاہیے: {choices}۔",
        "unknown": "{field} معلوم فیلڈ نہیں ہے۔",
        "custom": "{field} درست نہیں ہے۔",
        "invalid_json": "درخواست کا متن درست JSON نہیں ہے۔",
        "invalid_body": "درخواست کا متن درست نہیں ہے یا معاون نہیں ہے۔",
    },
    "hi": {  # Hindi (starter/draft)
        "required": "{field} आवश्यक है।",
        "type": "{field} {expected} प्रकार का होना चाहिए।",
        "min_length": "{field} कम से कम {min} वर्ण लंबा होना चाहिए।",
        "max_length": "{field} अधिकतम {max} वर्ण लंबा होना चाहिए।",
        "pattern": "{field} आवश्यक पैटर्न से मेल नहीं खाता।",
        "email": "{field} मान्य ईमेल पता होना चाहिए।",
        "url": "{field} मान्य URL होना चाहिए।",
        "min_value": "{field} कम से कम {min} होना चाहिए।",
        "max_value": "{field} अधिकतम {max} होना चाहिए।",
        "date": "{field} मान्य तिथि होनी चाहिए (YYYY-MM-DD)।",
        "boolean": "{field} true या false होना चाहिए।",
        "list": "{field} सूची होनी चाहिए।",
        "min_items": "{field} में कम से कम {min} आइटम होने चाहिए।",
        "max_items": "{field} में अधिकतम {max} आइटम होने चाहिए।",
        "choices": "{field} इनमें से एक होना चाहिए: {choices}।",
        "unknown": "{field} मान्यता प्राप्त फ़ील्ड नहीं है।",
        "custom": "{field} अमान्य है।",
        "invalid_json": "अनुरोध बॉडी मान्य JSON नहीं है।",
        "invalid_body": "अनुरोध बॉडी अमान्य है या समर्थित नहीं है।",
    },
    "zh": {  # Chinese, Simplified (starter/draft)
        "required": "{field} 为必填项。",
        "type": "{field} 必须是 {expected} 类型。",
        "min_length": "{field} 至少需要 {min} 个字符。",
        "max_length": "{field} 最多只能有 {max} 个字符。",
        "pattern": "{field} 不符合要求的格式。",
        "email": "{field} 必须是有效的电子邮件地址。",
        "url": "{field} 必须是有效的 URL。",
        "min_value": "{field} 必须至少为 {min}。",
        "max_value": "{field} 必须至多为 {max}。",
        "date": "{field} 必须是有效日期 (YYYY-MM-DD)。",
        "boolean": "{field} 必须是 true 或 false。",
        "list": "{field} 必须是列表。",
        "min_items": "{field} 必须至少包含 {min} 项。",
        "max_items": "{field} 最多只能包含 {max} 项。",
        "choices": "{field} 必须是以下之一：{choices}。",
        "unknown": "{field} 不是已识别的字段。",
        "custom": "{field} 无效。",
        "invalid_json": "请求正文不是有效的 JSON。",
        "invalid_body": "请求正文无效或不受支持。",
    },
    "ja": {  # Japanese (starter/draft)
        "required": "{field} は必須です。",
        "type": "{field} は {expected} 型である必要があります。",
        "min_length": "{field} は {min} 文字以上である必要があります。",
        "max_length": "{field} は {max} 文字以下である必要があります。",
        "pattern": "{field} は必要なパターンに一致しません。",
        "email": "{field} は有効なメールアドレスである必要があります。",
        "url": "{field} は有効な URL である必要があります。",
        "min_value": "{field} は {min} 以上である必要があります。",
        "max_value": "{field} は {max} 以下である必要があります。",
        "date": "{field} は有効な日付 (YYYY-MM-DD) である必要があります。",
        "boolean": "{field} は true または false である必要があります。",
        "list": "{field} はリストである必要があります。",
        "min_items": "{field} には少なくとも {min} 件の項目が必要です。",
        "max_items": "{field} には最大で {max} 件の項目しか含められません。",
        "choices": "{field} は次のいずれかである必要があります: {choices}。",
        "unknown": "{field} は認識されていないフィールドです。",
        "custom": "{field} は無効です。",
        "invalid_json": "リクエスト本文は有効な JSON ではありません。",
        "invalid_body": "リクエスト本文が無効であるか、サポートされていません。",
    },
    "tr": {  # Turkish (starter/draft)
        "required": "{field} gereklidir.",
        "type": "{field} {expected} türünde olmalıdır.",
        "min_length": "{field} en az {min} karakter uzunluğunda olmalıdır.",
        "max_length": "{field} en fazla {max} karakter uzunluğunda olmalıdır.",
        "pattern": "{field} gerekli desenle eşleşmiyor.",
        "email": "{field} geçerli bir e-posta adresi olmalıdır.",
        "url": "{field} geçerli bir URL olmalıdır.",
        "min_value": "{field} en az {min} olmalıdır.",
        "max_value": "{field} en fazla {max} olmalıdır.",
        "date": "{field} geçerli bir tarih olmalıdır (YYYY-MM-DD).",
        "boolean": "{field} true veya false olmalıdır.",
        "list": "{field} bir liste olmalıdır.",
        "min_items": "{field} en az {min} öğe içermelidir.",
        "max_items": "{field} en fazla {max} öğe içermelidir.",
        "choices": "{field} şunlardan biri olmalıdır: {choices}.",
        "unknown": "{field} tanınan bir alan değildir.",
        "custom": "{field} geçersizdir.",
        "invalid_json": "İstek gövdesi geçerli JSON değil.",
        "invalid_body": "İstek gövdesi geçersiz veya desteklenmiyor.",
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

_ALIASES = {"prs": "fa", "dari": "fa", "farsi": "fa", "pus": "ps", "pashto": "ps"}


def fallback_chain(locale: str | None, *, default: str = "en") -> list[str]:
    """Locale fallback chain, most specific first, ending at ``default``.

    ``es-MX`` -> ``["es-mx", "es", "en"]``;
    ``zh-Hant-TW`` -> ``["zh-hant-tw", "zh-hant", "zh", "en"]``.
    """
    chain: list[str] = []
    if locale:
        parts = str(locale).strip().replace("_", "-").lower().split("-")
        parts[0] = _ALIASES.get(parts[0], parts[0])
        for end in range(len(parts), 0, -1):
            chain.append("-".join(parts[:end]))
    if default and default not in chain:
        chain.append(default)
    return chain


def resolve_locale(locale: str | None, *, default: str = "en") -> str:
    """Best supported locale for ``locale``; never raises.

    Region/script tags fall back to their base language
    (``es-MX`` -> ``es``); anything unsupported resolves to ``default``.
    """
    for tag in fallback_chain(locale, default=default):
        if tag in MESSAGES:
            return tag
    return default


def normalize_locale(locale: str | None) -> str:
    """Return a supported locale code, raising ``ValueError`` otherwise.

    Region/script tags and aliases resolve to the base language first
    (``es-MX`` -> ``es``, ``prs`` -> ``fa``); use :func:`resolve_locale`
    when an unsupported locale should fall back instead of raising.
    """
    if locale is None:
        return "en"
    resolved = resolve_locale(locale, default="")
    if not resolved:
        raise ValueError(
            f"unsupported locale {locale!r}; supported: {', '.join(SUPPORTED_LOCALES)}"
        )
    return resolved


def messages_for(locale: str | None = "en") -> dict[str, str]:
    """Validation message catalog for ``locale`` (fallback chain applied)."""
    return dict(MESSAGES[resolve_locale(locale)])


def format_message(locale: str, key: str, field: str, **params: object) -> str:
    catalog = MESSAGES[resolve_locale(locale)]
    template = catalog.get(key) or MESSAGES["en"].get(key, key)
    values: dict[str, object] = {"field": field, **params}
    try:
        return template.format(**values)
    except (KeyError, IndexError):
        return template
