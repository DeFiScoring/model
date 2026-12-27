"""Copies the private data directory before a migration, and shows that a copy is complete.

    python3 migration/state.py copy SOURCE COPY     stop all dsi programs first
    python3 migration/state.py verify COPY

Repeat both for the anchor directory. The native programs work on the copy, and the source stays as it is until the owner decides.
"""

import argparse
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

MANIFEST = "dsi-copy.json"


class StateError(Exception):
    """A reason to stop."""


def scan(root: Path) -> dict[str, str]:
    """Every file with its digest. A link is refused, because it can lead out of the private directory."""
    out: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        name = path.relative_to(root).as_posix()
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise StateError(f"not a file or directory: {name}")
        if path.is_file() and name != MANIFEST:
            # An open database keeps its newest rows in this file. Copied at another moment they would be lost or mixed.
            if name.endswith(("-wal", "-journal")) and path.stat().st_size:
                raise StateError(f"a program is still writing, or stopped in the middle: {name}")
            out[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def in_checkout(path: Path) -> bool:
    return any((parent / ".git").exists() for parent in [path, *path.parents])


def copy(source: Path, target: Path) -> int:
    source, target = source.resolve(strict=True), target.absolute().parent.resolve(strict=True) / target.name
    if target.exists() or target.is_symlink():
        raise StateError("the copy exists already")
    if source == target or source in target.parents:
        raise StateError("the copy would be inside the source")
    if in_checkout(target.parent):
        raise StateError("private data must stay outside every checkout")
    before = scan(source)
    os.umask(0o077)
    shutil.copytree(source, target)
    target.chmod(0o700)
    if scan(target) != before or scan(source) != before:
        raise StateError("the files changed while they were copied, so the copy is of no use")
    (target / MANIFEST).write_text(json.dumps({"schema": "dsi.state-copy.v1", "files": before}, indent=2) + "\n", encoding="utf-8")
    return len(before)


def verify(target: Path) -> list[str]:
    try:
        expected = json.loads((target / MANIFEST).read_text(encoding="utf-8"))["files"]
    except (OSError, ValueError, KeyError, TypeError):
        return ["no manifest, so the copy is not complete"]
    found = scan(target)
    return [name for name in sorted({*expected, *found}) if expected.get(name) != found.get(name)]


def main() -> int:
    p = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    sub = p.add_subparsers(dest="action", required=True)
    c = sub.add_parser("copy")
    c.add_argument("source", type=Path)
    c.add_argument("copy", type=Path)
    sub.add_parser("verify").add_argument("copy", type=Path)
    a = p.parse_args()
    try:
        if a.action == "copy":
            print(f"copied {copy(a.source, a.copy)} files")
            return 0
        found = verify(a.copy)
    except (StateError, OSError) as e:
        print(f"stopped: {e}", file=sys.stderr)
        return 1
    print("\n".join(f"changed, missing or added: {n}" for n in found) or "complete and unchanged")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
