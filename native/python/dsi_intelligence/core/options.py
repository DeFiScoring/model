"""Strict command-line options. A refused argument is described without its text, because it can hold a key."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

_PLAIN = re.compile(r"-{1,2}[a-z]{1,20}(?:-[a-z]{1,20}){0,4}", re.ASCII)


class OptionError(ValueError):
    pass


def _shown(name: str) -> str:
    return f"'{name}'" if _PLAIN.fullmatch(name) else "(not shown)"


def parse(argv: Sequence[str], options: Mapping[str, str], positionals: bool = False) -> tuple[dict[str, Any], list[str]]:
    """options: name -> "text", "flag" or "many". Returns (values, positionals). Names have no leading dashes."""
    values: dict[str, Any] = {}
    rest: list[str] = []
    args = list(argv)
    while args:
        arg = args.pop(0)
        if arg == "--":
            rest += args
            break
        if not arg.startswith("-") or arg == "-":
            rest.append(arg)
            continue
        head, eq, given = arg.partition("=")
        kind = options.get(head[2:]) if head.startswith("--") else None
        if kind is None:
            raise OptionError(f"unknown option {_shown(head)}")
        name = head[2:]
        if kind == "flag":
            if eq:
                raise OptionError(f"option {_shown(head)} takes no value")
            values[name] = True
            continue
        if not eq:
            if not args or (args[0].startswith("-") and args[0] != "-"):
                raise OptionError(f"option {_shown(head)} needs a value")
            given = args.pop(0)
        if kind == "many":
            values.setdefault(name, []).append(given)
        else:
            values[name] = given
    if rest and not positionals:
        raise OptionError("unexpected argument. Its text is not shown, because it can hold a key")
    return values, rest
