"""Validates structured model output against a small JSON Schema subset.

A schema that uses any other keyword is rejected, so nothing is silently left unchecked.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from ..core.kit import is_int
from ..telemetry.economics import finite

_KEYWORDS = frozenset((
    "type", "properties", "required", "additionalProperties", "items", "enum", "const", "minLength", "maxLength", "minItems", "maxItems", "minimum",
    "maximum", "description", "title", "$schema", "$id",
))
_TYPES = ("object", "array", "string", "number", "integer", "boolean", "null")
_COUNTS = ("minLength", "maxLength", "minItems", "maxItems")
_MAX_DEPTH, _MAX_PROBLEMS = 16, 20


def _is_type(v: Any, t: Any) -> bool:
    match t:
        case "object":
            return isinstance(v, dict)
        case "array":
            return isinstance(v, list | tuple)
        case "string":
            return isinstance(v, str)
        case "boolean":
            return isinstance(v, bool)
        case "null":
            return v is None
        case "integer":
            return is_int(v)
        case "number":
            return finite(v)
    return False


def _listed(v: Any) -> list[Any]:
    return list(v) if isinstance(v, list | tuple) else [v]


def _is_index(k: str) -> bool:
    return k.isascii() and k.isdigit() and str(int(k)) == k and int(k) < 2**32 - 1


def _keys(o: dict[str, Any]) -> list[str]:
    """Keys in the order of the legacy implementation: those that look like an array index come first."""
    index = [k for k in o if len(k) < 11 and _is_index(k)]
    return sorted(index, key=int) + [k for k in o if k not in index] if index else list(o)


def _same(a: Any, b: Any) -> bool:
    """Equal JSON text. The order of keys counts, and true is not 1."""
    if isinstance(a, dict) and isinstance(b, dict):
        return _keys(a) == _keys(b) and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, list | tuple) and isinstance(b, list | tuple):
        return len(a) == len(b) and all(map(_same, a, b))
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, int | float) and isinstance(b, int | float):
        return a == b
    return type(a) is type(b) and a == b


def schema_problems(s: Any, at: str = "$", depth: int = 0) -> list[str]:
    if depth > _MAX_DEPTH:
        return [f"{at}: too deep"]
    if not isinstance(s, dict):
        return [f"{at}: schema must be an object"]
    out = [f"{at}: unsupported keyword {k}" for k in _keys(s) if k not in _KEYWORDS]
    if "type" in s and any(t not in _TYPES for t in _listed(s["type"])):
        out.append(f"{at}: unknown type")
    properties = s.get("properties", {})
    if isinstance(properties, dict):
        for k in _keys(properties):
            out += schema_problems(properties[k], f"{at}.{k}", depth + 1)
    else:
        out.append(f"{at}: properties must be an object")
    if not isinstance(s.get("additionalProperties", False), bool):
        out.append(f"{at}: additionalProperties must be boolean")

    def wants(ok: Callable[[Any], bool], keys: Iterable[str], what: str) -> None:
        out.extend(f"{at}: {k} must be {what}" for k in keys if k in s and not ok(s[k]))

    wants(lambda v: isinstance(v, list | tuple) and all(isinstance(x, str) for x in v), ("required",), "a list of names")
    wants(lambda v: isinstance(v, list | tuple) and len(v) > 0, ("enum",), "a non-empty list")
    wants(lambda v: is_int(v, 0), _COUNTS, "a count")
    wants(finite, ("minimum", "maximum"), "a number")
    if "items" in s:
        out += schema_problems(s["items"], f"{at}[]", depth + 1)
    return out


def _bounds(n: float, s: dict[str, Any], low: str, high: str, at: str, out: list[str]) -> None:
    if low in s and n < s[low]:
        out.append(f"{at}: {low}")
    if high in s and n > s[high]:
        out.append(f"{at}: {high}")


def validate_against(v: Any, s: dict[str, Any], at: str = "$", out: list[str] | None = None) -> list[str]:
    """The problems of a value, or an empty list. The schema has passed schema_problems()."""
    out = [] if out is None else out
    if len(out) >= _MAX_PROBLEMS:
        return out
    if "type" in s and not any(_is_type(v, t) for t in _listed(s["type"])):
        out.append(f"{at}: expected {'|'.join(map(str, _listed(s['type'])))}")
        return out
    if "const" in s and not _same(v, s["const"]):
        out.append(f"{at}: const")
    if "enum" in s and not any(_same(e, v) for e in s["enum"]):
        out.append(f"{at}: enum")
    if isinstance(v, str):
        _bounds(len(v), s, "minLength", "maxLength", at, out)  # characters, not UTF-16 units
    elif isinstance(v, list | tuple):
        _bounds(len(v), s, "minItems", "maxItems", at, out)
        if "items" in s:
            for i, x in enumerate(v):
                validate_against(x, s["items"], f"{at}[{i}]", out)
    elif isinstance(v, dict):
        _object(v, s, at, out)
    elif isinstance(v, int | float) and not isinstance(v, bool):
        _bounds(v, s, "minimum", "maximum", at, out)
    return out


def _object(v: dict[str, Any], s: dict[str, Any], at: str, out: list[str]) -> None:
    out.extend(f"{at}.{k}: required" for k in s.get("required", ()) if k not in v)
    properties = s.get("properties", {})
    for k in _keys(v):
        if k in properties:
            validate_against(v[k], properties[k], f"{at}.{k}", out)
        elif s.get("additionalProperties") is False:
            out.append(f"{at}: unexpected property")
