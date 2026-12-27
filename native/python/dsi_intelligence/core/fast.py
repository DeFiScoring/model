"""Turns a shared schema into one Python function that says yes, or "ask the real validator".

A yes must be certain, because nothing checks it again. So every keyword is known here, and an unknown one stops the import.
Anything but a yes goes to jsonschema, which also names the problems. tests/core compare both on every vector and on
thousands of damaged values.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from .jsre import js

Check = Callable[[Any], bool]
_NOTES = {"$schema", "$id", "title", "description", "$defs"}
_KNOWN = _NOTES | {
    "$ref", "type", "properties", "required", "additionalProperties", "enum", "const", "anyOf", "oneOf", "if", "then", "items", "minItems", "maxItems",
    "uniqueItems", "minLength", "maxLength", "pattern", "minimum",
}
_TYPES: dict[str, Check] = {
    "object": lambda v: type(v) is dict,
    "array": lambda v: type(v) is list,
    "string": lambda v: type(v) is str,
    # A whole double such as 1.0 is an integer for the real validator, so it decides that one.
    "integer": lambda v: type(v) is int,
    "boolean": lambda v: type(v) is bool,
    "null": lambda v: v is None,
}


def compile_schema(schema: Mapping[str, Any], documents: Mapping[str, Mapping[str, Any]]) -> Check:
    """documents: file name -> schema, for references such as `common.v1.schema.json#/$defs/id`."""
    done: dict[str, Check] = {}

    def reference(ref: str) -> Check:
        if ref not in done:
            name, _, pointer = ref.partition("#")
            target: Any = documents[name]
            for part in pointer.split("/")[1:]:
                target = target[part]
            done[ref] = build(target)
        return done[ref]

    def build(s: Mapping[str, Any]) -> Check:
        if set(s) - _KNOWN:
            raise ValueError(f"schema keyword without a rule: {sorted(set(s) - _KNOWN)}")
        checks: list[Check] = []
        if "$ref" in s:
            checks.append(reference(s["$ref"]))
        if "type" in s:
            checks.append(_type(s["type"]))
        if "const" in s:
            checks.append(_one_of([s["const"]]))
        if "enum" in s:
            checks.append(_one_of(s["enum"]))
        if s.keys() & {"properties", "required", "additionalProperties"}:
            checks.append(_object(s))
        if s.keys() & {"items", "minItems", "maxItems", "uniqueItems"}:
            checks.append(_array(s))
        if s.keys() & {"minLength", "maxLength", "pattern"}:
            checks.append(_string(s))
        if "minimum" in s:
            low = s["minimum"]
            checks.append(lambda v: not isinstance(v, int | float) or isinstance(v, bool) or v >= low)
        if "anyOf" in s:
            some = [build(x) for x in s["anyOf"]]
            checks.append(lambda v: any(f(v) for f in some))
        if "oneOf" in s:
            one = [build(x) for x in s["oneOf"]]
            checks.append(lambda v: sum(f(v) for f in one) == 1)
        if "if" in s:
            condition, then = build(s["if"]), build(s["then"])
            checks.append(lambda v: not condition(v) or then(v))
        if len(checks) == 1:
            return checks[0]
        every = tuple(checks)

        def check(v: Any) -> bool:
            for f in every:
                if not f(v):
                    return False
            return True

        return check

    def _object(s: Mapping[str, Any]) -> Check:
        fields = {k: build(x) for k, x in s.get("properties", {}).items()}
        required = tuple(s.get("required", ()))
        more = s.get("additionalProperties", True)
        if not isinstance(more, bool):
            raise ValueError("additionalProperties with a schema has no rule")

        def check(v: Any) -> bool:
            if type(v) is not dict:
                return not isinstance(v, Mapping)
            for k in required:
                if k not in v:
                    return False
            for k, x in v.items():
                f = fields.get(k)
                if f is None:
                    if not more:
                        return False
                elif not f(x):
                    return False
            return True

        return check

    def _array(s: Mapping[str, Any]) -> Check:
        item = build(s["items"]) if "items" in s else None
        low, high, unique = s.get("minItems", 0), s.get("maxItems"), s.get("uniqueItems", False)

        def check(v: Any) -> bool:
            if type(v) is not list:
                return True
            if len(v) < low or (high is not None and len(v) > high):
                return False
            # Only text is compared here. Other values are equal in ways that the real validator knows.
            if unique and v and not (all(type(x) is str for x in v) and len(set(v)) == len(v)):
                return False
            return item is None or all(item(x) for x in v)

        return check

    return build(schema)


def _type(names: str | list[str]) -> Check:
    kinds = [_TYPES[n] for n in ([names] if isinstance(names, str) else names)]
    return kinds[0] if len(kinds) == 1 else lambda v: any(f(v) for f in kinds)


def _one_of(values: list[Any]) -> Check:
    # True equals 1 in Python and not in JSON, so the type is part of the comparison.
    known = {(type(v), v) for v in values}
    return lambda v: type(v) in (str, int, bool, type(None)) and (type(v), v) in known


def _string(s: Mapping[str, Any]) -> Check:
    low, high = s.get("minLength", 0), s.get("maxLength")
    pattern = js(s["pattern"], "u") if "pattern" in s else None

    def check(v: Any) -> bool:
        if not isinstance(v, str):
            return True
        return len(v) >= low and (high is None or len(v) <= high) and (pattern is None or pattern.search(v) is not None)

    return check
