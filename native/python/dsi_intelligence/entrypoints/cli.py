"""Command line. A module adds a command with a `command.py` in its own package: NAME, SUMMARY and run(argv, io).

There is no central list to edit. Text, exit codes and help equal those of the legacy command line.
"""

from __future__ import annotations

import asyncio
import importlib
import inspect
import re
import sys
import traceback
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType

import dsi_intelligence

from ..core.errors import EXIT, DsiError
from ..core.options import OptionError


@dataclass
class IO:
    out: Callable[[str], object] = field(default=lambda s: sys.stdout.write(s))
    err: Callable[[str], object] = field(default=lambda s: sys.stderr.write(s))


def load_commands(root: Path | None = None, package: str = "dsi_intelligence") -> dict[str, ModuleType]:
    root = root or Path(dsi_intelligence.__file__).parent
    commands: dict[str, ModuleType] = {}
    for file in sorted(root.rglob("command.py")):
        mod = importlib.import_module(".".join([package, *file.relative_to(root).with_suffix("").parts]))
        name = getattr(mod, "NAME", None)
        if not isinstance(name, str) or not callable(getattr(mod, "run", None)) or name in commands:
            raise RuntimeError(f"invalid or duplicate command in {file.relative_to(root)}")
        commands[name] = mod
    return dict(sorted(commands.items()))


def _distance(a: str, b: str) -> int:
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        nxt = [i]
        for j, y in enumerate(b, 1):
            nxt.append(min(row[j] + 1, nxt[j - 1] + 1, row[j - 1] + (x != y)))
        row = nxt
    return row[-1]


def similar(name: object, names: Iterable[str]) -> list[str]:
    """Command names that a mistyped one may mean: the same start, or at most two letters changed."""
    if not isinstance(name, str) or not 1 < len(name) <= 40:
        return []
    return [n for n in names if n.startswith(name) or _distance(name, n) <= min(2, len(n) - 3)]


_ORDINARY = re.compile(r"-{0,2}[a-z]{1,20}(?:-[a-z]{1,20}){0,4}", re.ASCII)


# A bar inside brackets separates two options of one form, and not two forms.
_FORMS = re.compile(r" \| (?![^\[]*\])")


def _usage(mod: ModuleType) -> str:
    """The summary of one command with one form of use on each line."""
    head, sep, forms = mod.SUMMARY.partition(": ")
    body = f"{head}\n\n" + "\n".join(f"  {x}" for x in _FORMS.split(forms)) if sep else head
    return f"dsi-intelligence {mod.NAME}\n\n{body}\n"


def main(argv: Sequence[str] | None = None, io: IO | None = None) -> int:
    argv, io = list(sys.argv[1:] if argv is None else argv), io or IO()
    try:
        name, rest = (argv[0], argv[1:]) if argv else (None, [])
        if name in ("--version", "version") and not rest:
            from .status import version_line

            io.out(version_line() + "\n")
            return EXIT["ok"]
        commands = load_commands()

        def unknown(n: str) -> int:
            near = similar(n, commands)
            hint = f"did you mean: {', '.join(near)}\n" if near else ""
            io.err(f'unknown command: {n if _ORDINARY.fullmatch(n) else "(not shown)"}\n{hint}run "dsi-intelligence help" for the list\n')
            return EXIT["usage"]

        if name == "help" and rest:
            if rest[0] not in commands:
                return unknown(rest[0])
            io.out(_usage(commands[rest[0]]))
            return EXIT["ok"]
        if name in (None, "help", "--help"):
            lines = "\n".join(f"  {n:<14}{c.SUMMARY}" for n, c in commands.items())
            io.out(f"dsi-intelligence <command>\n\n{lines}\n\ndsi-intelligence help <command> shows one command\n")
            return EXIT["ok"] if name else EXIT["usage"]
        if name not in commands:
            return unknown(name)
        # Only as the single argument. After other words it can belong to the command.
        if rest == ["--help"]:
            io.out(_usage(commands[name]))
            return EXIT["ok"]
        code = commands[name].run(rest, io)
        if inspect.isawaitable(code):
            code = asyncio.run(_wait(code))
        return EXIT["internal"] if code is None else code
    except OptionError as e:
        io.err(f"usage: {e}\n")
        return EXIT["usage"]
    except DsiError as e:
        io.err(f"{e.kind}: {e}\n")
        return e.exit
    except KeyboardInterrupt:
        io.err("failed: interrupted\n")
        return EXIT["failed"]
    except Exception:
        # Only places, no message: an exception text can repeat private input.
        e = sys.exc_info()
        places = "".join(f"  {Path(f.filename).name}:{f.lineno} {f.name}\n" for f in traceback.extract_tb(e[2]))
        io.err(f"internal: {e[0].__name__ if e[0] else 'error'}\n{places}")
        return EXIT["internal"]


async def _wait(x):
    return await x
