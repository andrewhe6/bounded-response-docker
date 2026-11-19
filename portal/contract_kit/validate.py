"""A strict validator for the JSON Schema subset the agent contract uses (standard library only).

The agent contract's schemas (docs/contracts/agent-contract-v1/schemas, copied into
`contract_kit/schemas`) use only the keywords in `KEYWORDS`, and every `pattern` is anchored
(`^...$`, matched whole). `check_schema` refuses a schema outside that subset, so a schema can't
silently ask for a check this validator doesn't make; `validate` raises `ValueError` naming the
first place an instance breaks its schema. The agent's contract connector validates every answer
with it, and a system built on `contract_kit` can check its own answers with it.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any

KEYWORDS = frozenset({
    "$schema", "$id", "$defs", "$ref", "title", "description", "type", "enum", "const",
    "properties", "required", "additionalProperties", "propertyNames", "minProperties", "maxProperties",
    "items", "minItems", "maxItems", "minLength", "maxLength", "pattern", "minimum", "maximum",
})
TYPES = frozenset({"object", "array", "string", "integer", "boolean", "null"})
SUBSCHEMA_KEYS = ("additionalProperties", "propertyNames", "items")


@lru_cache(maxsize=256)
def _pattern(text: str) -> re.Pattern[str]:
    return re.compile(text)


def _is(value: Any, kind: str) -> bool:
    return {"object": type(value) is dict, "array": type(value) is list, "string": type(value) is str,
            "integer": type(value) is int, "boolean": type(value) is bool, "null": value is None}[kind]


def _name(key: str) -> str:
    """A field name as an error message may show it: an untrusted name that isn't plainly a name
    is never echoed."""
    return key if re.fullmatch(r"[A-Za-z0-9_-]{1,40}", key) else "?"


def _same(value: Any, expected: Any) -> bool:
    """Equality that keeps JSON's types apart (True is not 1, 1 is not 1.0)."""
    if type(value) is not type(expected):
        return False
    if type(value) is list:
        return len(value) == len(expected) and all(_same(a, b) for a, b in zip(value, expected))
    if type(value) is dict:
        return value.keys() == expected.keys() and all(_same(value[k], expected[k]) for k in value)
    return value == expected


def check_schema(schema: Any, root: Any = None, where: str = "#") -> None:
    """Refuse a schema that uses a keyword outside the subset, an unanchored or malformed pattern,
    or a reference that isn't to this document's `$defs`."""
    root = schema if root is None else root
    if type(schema) is not dict:
        raise ValueError(f"{where}: a schema must be an object.")
    unknown = set(schema) - KEYWORDS
    if unknown:
        raise ValueError(f"{where}: unsupported keywords {sorted(unknown)}.")
    kinds = schema.get("type")
    if kinds is not None and not set(kinds if type(kinds) is list else [kinds]) <= TYPES:
        raise ValueError(f"{where}: unsupported type {kinds!r}.")
    if "pattern" in schema:
        text = schema["pattern"]
        if type(text) is not str or not (text.startswith("^") and text.endswith("$")):
            raise ValueError(f"{where}: a pattern must be anchored with ^ and $.")
        try:
            _pattern(text)
        except re.error:
            raise ValueError(f"{where}: a pattern doesn't compile.") from None
    if "$ref" in schema:
        name = schema["$ref"].removeprefix("#/$defs/") if type(schema["$ref"]) is str else None
        if not name or schema["$ref"] != f"#/$defs/{name}" or name not in root.get("$defs", {}):
            raise ValueError(f"{where}: $ref must name an entry of this schema's $defs.")
    for key in SUBSCHEMA_KEYS:
        if type(schema.get(key)) is dict:
            check_schema(schema[key], root, f"{where}/{key}")
    for name, sub in schema.get("properties", {}).items():
        check_schema(sub, root, f"{where}/properties/{name}")
    for name, sub in schema.get("$defs", {}).items():
        check_schema(sub, root, f"{where}/$defs/{name}")


def validate(instance: Any, schema: dict[str, Any], root: dict[str, Any] | None = None, path: str = "$") -> None:
    """Raise ValueError at the first place `instance` breaks `schema`."""
    root = schema if root is None else root
    if "$ref" in schema:
        validate(instance, root["$defs"][schema["$ref"].removeprefix("#/$defs/")], root, path)
    kinds = schema.get("type")
    if kinds is not None and not any(_is(instance, kind) for kind in (kinds if type(kinds) is list else [kinds])):
        raise ValueError(f"{path}: expected {kinds}.")
    if "const" in schema and not _same(instance, schema["const"]):
        raise ValueError(f"{path}: expected {schema['const']!r}.")
    if "enum" in schema and not any(_same(instance, option) for option in schema["enum"]):
        raise ValueError(f"{path}: not one of the allowed values.")
    if type(instance) is str:
        if not schema.get("minLength", 0) <= len(instance) <= schema.get("maxLength", len(instance)):
            raise ValueError(f"{path}: length out of range.")
        if "pattern" in schema and not _pattern(schema["pattern"]).fullmatch(instance):
            raise ValueError(f"{path}: does not match its pattern.")
    elif type(instance) is int:
        if not schema.get("minimum", instance) <= instance <= schema.get("maximum", instance):
            raise ValueError(f"{path}: out of range.")
    elif type(instance) is list:
        if not schema.get("minItems", 0) <= len(instance) <= schema.get("maxItems", len(instance)):
            raise ValueError(f"{path}: wrong number of items.")
        if "items" in schema:
            for index, item in enumerate(instance):
                validate(item, schema["items"], root, f"{path}[{index}]")
    elif type(instance) is dict:
        if not schema.get("minProperties", 0) <= len(instance) <= schema.get("maxProperties", len(instance)):
            raise ValueError(f"{path}: wrong number of fields.")
        missing = [name for name in schema.get("required", []) if name not in instance]
        if missing:
            raise ValueError(f"{path}: missing {missing}.")
        properties = schema.get("properties", {})
        extra = schema.get("additionalProperties", True)
        for key, value in instance.items():
            if type(key) is not str:
                raise ValueError(f"{path}: field names must be strings.")
            where = f"{path}.{_name(key)}"
            if "propertyNames" in schema:
                validate(key, {"type": "string", **schema["propertyNames"]}, root, f"{where}(name)")
            if key in properties:
                validate(value, properties[key], root, where)
            elif extra is False:
                raise ValueError(f"{path}: unknown field {_name(key)!r}.")
            elif type(extra) is dict:
                validate(value, extra, root, where)
