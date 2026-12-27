"""The part of JSON Schema 2020-12 that the DSI schemas use. A keyword that it does not know stops the program."""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from functools import lru_cache
from typing import Any

from .canonical import canonical

_NOTES = {"$schema", "$id", "$defs", "title", "description"}
_KNOWN = _NOTES | {
    "$ref", "additionalProperties", "anyOf", "const", "enum", "if", "items", "maxItems", "maxLength", "maximum",
    "minItems", "minLength", "minProperties", "minimum", "oneOf", "pattern", "properties", "required", "then", "type", "uniqueItems",
}  # fmt: skip


@lru_cache(maxsize=256)
def ecma(pattern: str) -> re.Pattern[str]:
    """Compiles an ECMAScript pattern. In Python `$` also matches before a last line feed, and `.` matches U+2028."""
    out, i, in_class = [], 0, False
    while i < len(pattern):
        c = pattern[i]
        if c == "\\":
            out.append(pattern[i : i + 2])
            i += 2
            continue
        if c == "[":
            c, in_class = ("\\[" if in_class else c), True
        elif c == "]" and in_class:
            in_class = False
        elif not in_class and c == "$":
            c = r"\Z"
        elif not in_class and c == ".":
            c = "[^\\n\\r\u2028\u2029]"
        out.append(c)
        i += 1
    return re.compile("".join(out), re.ASCII)


def _is(value: Any, kind: str) -> bool:
    if kind == "null":
        return value is None
    if kind == "boolean":
        return isinstance(value, bool)
    if kind == "string":
        return isinstance(value, str)
    if kind == "array":
        return isinstance(value, list | tuple)
    if kind == "object":
        return isinstance(value, Mapping)
    number = isinstance(value, int | float) and not isinstance(value, bool)
    if kind == "number":
        return number
    if kind == "integer":
        return number and float(value).is_integer()
    raise TypeError("unknown type in a schema")


def _pointer(path: str, key: str | int) -> str:
    return f"{path}/{str(key).replace('~', '~0').replace('/', '~1')}"


class Schemas:
    def __init__(self) -> None:
        self._by_name: dict[str, Any] = {}

    def add(self, name: str, schema: Mapping[str, Any]) -> None:
        self._check(schema)
        self._by_name[name] = schema

    def _check(self, node: Any) -> None:
        if isinstance(node, bool):
            return
        unknown = set(node) - _KNOWN
        if unknown:
            raise TypeError(f"schema keyword without support: {sorted(unknown)[0]}")
        for group in ("properties", "$defs"):
            for child in node.get(group, {}).values():
                self._check(child)
        for one in ("additionalProperties", "items", "if", "then"):
            if one in node:
                self._check(node[one])
        for many in ("anyOf", "oneOf"):
            for child in node.get(many, []):
                self._check(child)
        if "pattern" in node:
            ecma(node["pattern"])

    def _resolve(self, ref: str, home: str) -> tuple[Any, str]:
        file, _, pointer = ref.partition("#")
        name = file.split("/")[-1].removesuffix(".v1.schema.json") if file else home
        node = self._by_name[name]
        for part in filter(None, pointer.split("/")):
            node = node[part.replace("~1", "/").replace("~0", "~")]
        return node, name

    def errors(self, name: str, value: Any) -> list[tuple[str, str]]:
        """Pairs of place and keyword. No value is ever repeated."""
        return list(self._walk(self._by_name[name], value, "", name))

    def _walk(self, node: Any, value: Any, at: str, home: str) -> Iterator[tuple[str, str]]:
        if isinstance(node, bool):
            if not node:
                yield at, "false schema"
            return
        kinds = node.get("type")
        if kinds is not None and not any(_is(value, k) for k in ([kinds] if isinstance(kinds, str) else kinds)):
            yield at, "type"
            return
        if "$ref" in node:
            target, where = self._resolve(node["$ref"], home)
            yield from self._walk(target, value, at, where)
        if "const" in node and canonical(node["const"]) != canonical(value):
            yield at, "const"
        if "enum" in node and canonical(value) not in map(canonical, node["enum"]):
            yield at, "enum"
        yield from self._combined(node, value, at, home)
        if isinstance(value, str):
            yield from self._text(node, value, at)
        elif isinstance(value, bool) or value is None:
            return
        elif isinstance(value, int | float):
            if "minimum" in node and value < node["minimum"]:
                yield at, "minimum"
            if "maximum" in node and value > node["maximum"]:
                yield at, "maximum"
        elif isinstance(value, list | tuple):
            yield from self._list(node, value, at, home)
        else:
            yield from self._object(node, value, at, home)

    def _combined(self, node: Any, value: Any, at: str, home: str) -> Iterator[tuple[str, str]]:
        if "anyOf" in node:
            tries = [list(self._walk(s, value, at, home)) for s in node["anyOf"]]
            if all(tries):
                yield from (e for t in tries for e in t)
                yield at, "anyOf"
        if "oneOf" in node:
            tries = [list(self._walk(s, value, at, home)) for s in node["oneOf"]]
            if sum(not t for t in tries) != 1:
                if all(tries):
                    yield from (e for t in tries for e in t)
                yield at, "oneOf"
        if "if" in node and not any(self._walk(node["if"], value, at, home)):
            found = list(self._walk(node.get("then", True), value, at, home))
            if found:
                yield from found
                yield at, "if"

    @staticmethod
    def _text(node: Any, value: str, at: str) -> Iterator[tuple[str, str]]:
        if "minLength" in node and len(value) < node["minLength"]:
            yield at, "minLength"
        if "maxLength" in node and len(value) > node["maxLength"]:
            yield at, "maxLength"
        if "pattern" in node and not ecma(node["pattern"]).search(value):
            yield at, "pattern"

    def _list(self, node: Any, value: Any, at: str, home: str) -> Iterator[tuple[str, str]]:
        if "minItems" in node and len(value) < node["minItems"]:
            yield at, "minItems"
        if "maxItems" in node and len(value) > node["maxItems"]:
            yield at, "maxItems"
        if node.get("uniqueItems") and len({canonical(v) for v in value}) != len(value):
            yield at, "uniqueItems"
        if "items" in node:
            for i, item in enumerate(value):
                yield from self._walk(node["items"], item, _pointer(at, i), home)

    def _object(self, node: Any, value: Mapping[str, Any], at: str, home: str) -> Iterator[tuple[str, str]]:
        if "minProperties" in node and len(value) < node["minProperties"]:
            yield at, "minProperties"
        if any(k not in value for k in node.get("required", [])):
            yield at, "required"
        known = node.get("properties", {})
        extra = node.get("additionalProperties", True)
        for key, item in value.items():
            if key in known:
                yield from self._walk(known[key], item, _pointer(at, key), home)
            elif extra is False:
                yield at, "additionalProperties"
            elif extra is not True:
                yield from self._walk(extra, item, _pointer(at, key), home)
