"""`dsi-intelligence release prepare`: says what is missing before a release.

It prints counts. The list stays in the private research store.
"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ...core.canonical import pretty
from ...core.errors import EXIT, fail
from ...core.options import OptionError, parse
from ...core.state import state_root, store_dir
from ...intake.importer import list_candidates
from ...intake.store import open_store
from ._values import parse_json
from .admissions import open_admission_log
from .exclusion import exclusion_list
from .prepare import prepare_release, rights_report

NAME = "release"
SUMMARY = "What a knowledge release still needs: release prepare INPUT.json --at TIME"
_INPUT = ("grants", "framings", "exclusion", "purpose", "audience", "decisions")


def exclusion_from_input(given: Any) -> Any:
    """Without the list of the evaluation owner nobody knows what is evaluation material, so everything stays blocked."""
    if given is None:
        return None
    if not isinstance(given, dict) or "version" not in given:
        fail("usage", "invalid_arguments", "exclusion: version, ids, digests, families")
    lists = {k: given.get(k) or [] for k in ("ids", "digests", "families")}
    # A text instead of a list would be read as its letters and exclude nothing.
    if not all(isinstance(xs, list) and all(isinstance(x, str) for x in xs) for xs in lists.values()):
        fail("usage", "invalid_arguments", "exclusion: version, ids, digests, families")
    return exclusion_list(version=given["version"], **lists)


def worklist_from(given: Any, *, env: Mapping[str, str], at: str) -> dict[str, Any]:
    """given: the content of INPUT.json. Changes no record and no admission.

    Opening a store that does not exist creates its empty directories.
    """
    given = given if isinstance(given, dict) else {}
    grants, framings, decisions = given.get("grants", []), given.get("framings", {}), given.get("decisions", [])
    purpose, audience = given.get("purpose"), given.get("audience")
    if (
        any(k not in _INPUT for k in given) or not isinstance(grants, list) or not isinstance(decisions, list) or not isinstance(framings, dict)
        or not isinstance(purpose, str) or not isinstance(audience, str)
    ):
        fail("usage", "invalid_arguments", f"input: {', '.join(_INPUT)}")
    exclusion, root = exclusion_from_input(given.get("exclusion")), store_dir("research", env)
    candidates = list_candidates(open_store(root))
    folder, watermark = root / "admissions", state_root(env) / "watermarks" / "admissions.json"
    # Opening a log creates its directory. No log and an empty one mean the same here. A watermark without its log is a
    # loss, and opening reports it.
    log = open_admission_log(dir=folder, watermark=watermark) if folder.exists() or watermark.exists() else None
    return {
        "root": root, "exclusion": exclusion is not None,
        "worklist": prepare_release(
            candidates=candidates, grants=grants, framings=framings, exclusion=exclusion, log=log, decisions=decisions, at=at),
        "rights": rights_report(candidates=candidates, grants=grants, purpose=purpose, audience=audience, at=at),
    }


def _write_private(file: Path, text: str) -> None:
    with os.fdopen(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
        f.write(text.encode())


async def run(argv: Sequence[str], io: Any) -> int:
    try:
        values, args = parse(argv, {"at": "text"}, positionals=True)
    except OptionError:
        fail("usage", "invalid_arguments")
    at = values.get("at")
    if len(args) != 2 or args[0] != "prepare" or not args[1] or not at:
        fail("usage", "invalid_arguments", SUMMARY)
    try:
        given = parse_json(Path(args[1]).read_bytes().decode("utf-8", "replace"))
    except (OSError, ValueError, RecursionError):
        fail("usage", "input_unreadable")
    env = getattr(io, "env", None)
    r = worklist_from(given, env=os.environ if env is None else env, at=at)
    worklist = r["worklist"]
    _write_private(r["root"] / "release-worklist.json", pretty({"worklist": worklist, "rights": r["rights"]}))
    io.out(pretty({
        "schema": worklist["schema"], "at": at, "counts": worklist["counts"], "blockers": worklist["blockers"],
        "propose_withdrawal": len(worklist["propose_withdrawal"]), "rights": r["rights"]["totals"],
        "exclusion": "supplied" if r["exclusion"] else "missing, everything is blocked", "private_files": ["release-worklist.json"],
    }))
    ready = worklist["lines"] and all(x["status"] == "admitted" for x in worklist["lines"]) and not worklist["propose_withdrawal"]
    return EXIT["ok"] if ready else EXIT["failed"]
