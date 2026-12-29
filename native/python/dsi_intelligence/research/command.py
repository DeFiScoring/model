"""`dsi-intelligence research plan`, `check` and `maintain`.

They print counts and IDs only. The gaps go to the private research store.
"""

from __future__ import annotations

import os
import signal as signals
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from ..approvals.service import open_host_for_standing
from ..core.cancel import CancelToken
from ..core.canonical import pretty, sha256
from ..core.errors import EXIT, fail
from ..core.journal import Journal
from ..core.options import OptionError, parse
from ..core.state import state_root, store_dir
from ..knowledge.release._values import parse_json
from ..knowledge.release.command import worklist_from
from ..knowledge.release.exclusion import ExclusionList, exclusion_list
from ..knowledge.release.impact import create_impact_map
from ..memory.standing import Standing
from ..memory.store import open_memory
from .gaps import find_gaps
from .maintenance import check_scope, maintenance_steps, run_maintenance
from .questions import QUESTIONS
from .queue import ResearchQueue, open_queue
from .reliability import reliability_findings
from .snapshot import diff_snapshots

NAME = "research"
SUMMARY = (
    "Research gaps from two offline snapshots: research plan BEFORE.json AFTER.json --at TIME [--withdrawn FILE.json] | "
    "research check INPUT.json --at TIME [--withdrawn FILE.json] | research maintain SCOPE.json --at TIME [--dry-run]; optional --authority FILE"
)
_INPUTS = ("graph", "records", "uses", "coverage", "chain_ids", "implementations")


def _parsed(data: bytes, name: str = "") -> Any:
    try:
        return parse_json(data.decode("utf-8", "replace"))
    except (ValueError, RecursionError):
        fail("usage", "input_unreadable", name)


def _json(file: str) -> Any:
    try:
        data = Path(file).read_bytes()
    except (OSError, ValueError):
        fail("usage", "input_unreadable")
    return _parsed(data)


def _env(io: Any) -> Mapping[str, str]:
    given = getattr(io, "env", None)
    return os.environ if given is None else given


def _unknown_input(given: Any) -> bool:
    return any(k not in _INPUTS for k in given)


def _read_inputs(scope: Mapping[str, Any], folder: Path) -> tuple[dict[str, Any], dict[str, str]]:
    """The files that the scope names, relative to the scope file, and their digests."""
    inputs, digests = {}, {}
    for name, relative in scope["inputs"].items():
        file = folder / relative
        try:
            size = file.stat().st_size
            if size > scope["limits"]["max_input_bytes"]:
                fail("refused", "input_too_large", name)
            data = file.read_bytes()
        except (OSError, ValueError):
            fail("usage", "input_unreadable", name)
        inputs[name], digests[name] = _parsed(data, name), sha256(data)
    reliability = inputs.get("reliability")
    if reliability and (not isinstance(reliability, dict) or _unknown_input(reliability)):
        fail("usage", "invalid_arguments", "reliability")
    return inputs, digests


def _exclusion(given: Any) -> ExclusionList | None:
    """Without the list of the evaluation owner, memory shows nothing."""
    if given is None:
        return None
    lists = {k: given.get(k) or [] for k in ("ids", "digests", "families")} if isinstance(given, dict) and "version" in given else {}
    if not lists or not all(isinstance(xs, list) and all(isinstance(x, str) for x in xs) for xs in lists.values()):
        fail("usage", "invalid_arguments", "exclusion: version, ids, digests, families")
    return exclusion_list(version=given["version"], **lists)


@contextmanager
def _stopped_by_signals(parent: CancelToken | None) -> Iterator[CancelToken]:
    """The first Ctrl-C or SIGTERM stops the run between two steps. The second one ends the process at once."""
    token, before = CancelToken(parent), {}

    def halt(number: int, _frame: Any) -> None:
        signals.signal(number, signals.default_int_handler if number == signals.SIGINT else signals.SIG_DFL)
        token.cancel("signal")

    try:
        for s in (signals.SIGINT, signals.SIGTERM):
            before[s] = signals.signal(s, halt)
    except ValueError:
        # Only the main thread receives signals. Anywhere else the caller stops the run with its own token.
        pass
    try:
        yield token
    finally:
        for s, handler in before.items():
            signals.signal(s, handler)
        token.close()


async def _maintain(file: str, *, at: str, dry_run: bool, io: Any, standing: Standing | None = None) -> int:
    """Runs one scope once. For a schedule, call it from cron or a timer of the system. Nothing here installs one."""
    env, scope = _env(io), check_scope(_json(file))
    root = state_root(env)
    marks, research, verified = root / "watermarks", root / "research", root / "verified"
    inputs, input_digests = _read_inputs(scope, Path(file).absolute().parent)
    given = inputs.get("withdrawn")
    given = [] if given is None else given
    ids = given if isinstance(given, list) else given.get("withdrawn") if isinstance(given, dict) else None

    def may_open(folder: Path) -> bool:
        """Opening a store creates its directory. A dry run leaves the disk as it is, so it only opens what is there."""
        return not dry_run or (folder / "journal.jsonl").exists()

    queue = open_queue(
        dir=research / "queue", watermark=marks / "research-queue.json", withdrawn=lambda: ids, standing=standing,
    ) if may_open(research / "queue") else None
    memory = None
    if (verified / "journal.jsonl").exists():
        memory = open_memory(
            attempts=root / "attempts", verified=verified, watermarks=marks, impact=create_impact_map(), exclusion=_exclusion(inputs.get("exclusion")),
            # A plain list has no sequence, so nobody could tell whether it is older than what the store has seen.
            revocations=lambda: None if isinstance(given, list) else given, standing=standing,
        )
    log = research / "maintenance"
    journal = Journal(dir=log, watermark=marks / "maintenance.json") if may_open(log) else None
    worklist: Callable[[], Any] | None = None
    if inputs.get("release") is not None and (research / "objects").exists():
        worklist = lambda: worklist_from(inputs["release"], env=env, at=at)["worklist"]
    with _stopped_by_signals(getattr(io, "signal", None)) as token:
        receipt = await run_maintenance(
            scope=scope, input_digests=input_digests, at=at, dir=log, dry_run=dry_run, signal=token,
            steps=maintenance_steps(scope=scope, inputs=inputs, queue=queue, memory=memory, worklist=worklist, at=at),
            journal=None if dry_run else journal, past=journal.entries() if dry_run and journal else (),
            recheck_plans="plans" in inputs,
        )
    io.out(pretty(receipt))
    return EXIT["ok"] if receipt["status"] == "complete" else EXIT["failed"]


def _open_by(queue: ResearchQueue, field: str, at: str) -> dict[str, int]:
    return dict(Counter(str(i["gap"][field]) for i in queue.list(at=at)))


def _check(file: str, queue: ResearchQueue, withdrawn: list[str], at: str) -> dict[str, Any]:
    given = _json(file)
    if not isinstance(given, dict) or _unknown_input(given):
        fail("usage", "invalid_arguments", f"input has to be an object with {', '.join(_INPUTS)}")
    r = reliability_findings(**{**given, "withdrawn": withdrawn, "at": at})
    # The questions R01 to R18 belong to "research plan".
    gaps = find_gaps(findings=r["findings"], answered=[str(q["id"]) for q in QUESTIONS], withdrawn=withdrawn, at=at)
    return {
        "schema": "dsi.research-check.v1", "found": dict(Counter(f["type"] for f in r["findings"])), "not_checked": r["not_checked"],
        "queue": queue.submit(gaps, at=at), "open_by_priority": _open_by(queue, "priority", at),
    }


def _plan(before: str, after: str, queue: ResearchQueue, withdrawn: list[str], at: str) -> dict[str, Any]:
    snapshot = _json(after)
    diff = diff_snapshots(_json(before), snapshot, withdrawn=withdrawn)
    gaps = find_gaps(diff=diff, snapshot=snapshot, withdrawn=withdrawn, at=at)
    return {
        "schema": "dsi.research-plan.v1", "from": diff["from"], "to": diff["to"], "queue": queue.submit(gaps, at=at), "open": _open_by(queue, "type", at),
    }


async def run(argv: Sequence[str], io: Any) -> int:
    try:
        values, args = parse(argv, {"at": "text", "withdrawn": "text", "dry-run": "flag", "authority": "text"}, positionals=True)
    except OptionError:
        fail("usage", "invalid_arguments")
    verb, files, at, listed = args[0] if args else None, args[1:], values.get("at"), values.get("withdrawn")
    host = values.get("authority")
    standing = open_host_for_standing(host).reference_standing if host else None
    if verb == "maintain" and len(files) == 1 and files[0] and at and not listed:
        return await _maintain(files[0], at=at, dry_run="dry-run" in values, standing=standing, io=io)
    if "dry-run" in values:
        fail("usage", "invalid_arguments", "--dry-run belongs to maintain")
    if not at or (verb, len(files)) not in (("plan", 2), ("check", 1)):
        fail("usage", "invalid_arguments", SUMMARY)
    given = _json(listed) if listed else []
    if not isinstance(given, list) or not all(isinstance(x, str) for x in given):
        fail("usage", "invalid_arguments", "withdrawn has to be a list of IDs")
    env = _env(io)
    queue = open_queue(
        dir=store_dir("research", env) / "queue", watermark=state_root(env) / "watermarks" / "research-queue.json", withdrawn=lambda: given,
        standing=standing,
    )
    # The queue remembers earlier withdrawals, so a run without the file still leaves them out.
    withdrawn = queue.withdrawn()
    report = _check(files[0], queue, withdrawn, at) if verb == "check" else _plan(files[0], files[1], queue, withdrawn, at)
    io.out(pretty({**report, "revocations": "supplied" if listed else "none supplied", "withdrawn": len(withdrawn)}))
    return EXIT["ok"]
