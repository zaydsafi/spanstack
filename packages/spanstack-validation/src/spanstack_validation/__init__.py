# Spanstack validation: schemas, fields, localized messages (en/fa/ps).
from spanstack_validation.core import (
    Any,
    Boolean,
    Date,
    Email,
    Field,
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
from spanstack_validation.messages import SUPPORTED_LOCALES

__version__ = "0.14.0-alpha"

# Field-suffix aliases for readers who prefer explicit names.
StringField = String
IntegerField = Integer
NumberField = Number
BooleanField = Boolean
EmailField = Email
UrlField = Url
DateField = Date
ListField = List
NestedField = Nested
AnyField = Any

__all__ = [
    "SUPPORTED_LOCALES",
    "Any",
    "AnyField",
    "Boolean",
    "BooleanField",
    "Date",
    "DateField",
    "Email",
    "EmailField",
    "Field",
    "Integer",
    "IntegerField",
    "List",
    "ListField",
    "Nested",
    "NestedField",
    "Number",
    "NumberField",
    "Schema",
    "String",
    "StringField",
    "Url",
    "UrlField",
    "ValidationError",
    "__version__",
    "validate",
    "validate_async",
    "validate_request",
]
