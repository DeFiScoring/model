"""`dsi-intelligence models`: what is registered, whether it is what it claims to be, and what a person has to sign."""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, NoReturn

from ..approvals.service import AuthorityService, connect
from ..core.canonical import digest, loads, pretty
from ..core.errors import EXIT, fail, refuse
from ..core.kit import has_exactly
from ..core.options import OptionError, parse
from ..core.times import iso
from .decisions import OPERATIONS, ModelDecisions, unconnected
from .discover import discover
from .documents import KINDS, Json, check, load_catalogue, load_places
from .files import describe, read_owned
from .plan import ALLOWANCE, checked, plan
from .registry import Registry, open_registry

NAME = "models"
_AUTHORITY = ("program", "state", "anchor", "policy", "tools")
_STORE = "--program FILE --state DIR --anchor DIR --policy FILE --tools FILE"
SUMMARY = (
    f"Registered local models. It downloads and starts nothing: models status --catalogue FILE [--places FILE [--verify]] [{_STORE}] | "
    f"models verify ID --catalogue FILE --places FILE | models describe gguf|safetensors DIR FILE... | models digest KIND FILE.json | "
    f"models discover DIR... [--catalogue FILE] | models plan DIR FILE... [--parallel N --memory-bytes N --max-context N --allowance-bytes N] | "
    f"models request admission|qualification INPUT.json [--catalogue FILE] | "
    f"models apply admission|qualification INPUT.json [--catalogue FILE] --envelope FILE {_STORE}"
)
_PLAN = ("parallel", "memory-bytes", "max-context", "allowance-bytes")
_CONTEXT = ("purpose", "actor", "task_id", "issue", "repo", "revision")
_INPUT = {"admission": ("statement", "context", "authors"), "qualification": ("statement", "context", "authors", "receipts")}
_EXIT = {"done": "ok", "already_done": "ok", "refused": "refused", "not_done": "refused"}


def _usage(detail: str = "dsi-intelligence help models") -> NoReturn:
    fail("usage", "invalid_arguments", detail)


def _json(file: str) -> Any:
    try:
        return loads(Path(file).read_bytes())
    except (OSError, ValueError, RecursionError):
        return fail("usage", "input_unreadable")


def service_from(values: Json) -> AuthorityService | None:
    """None when no place is given. Some of the five without the others are a mistake."""
    given = [k for k in _AUTHORITY if values.get(k)]
    if not given:
        return None
    if len(given) != len(_AUTHORITY):
        fail("usage", "option_required", ", ".join(f"--{k}" for k in _AUTHORITY if k not in given))
    return connect(**{k: Path(values[k]).absolute() for k in _AUTHORITY})


def registry_from(values: Json) -> Registry:
    if not values.get("catalogue"):
        fail("usage", "option_required", "--catalogue")
    least = values.get("min-version", "1")
    if not least.isascii() or not least.isdigit():
        _usage("--min-version: a whole number")
    service = service_from(values)
    catalogue = load_catalogue(read_owned(values["catalogue"]), min_version=int(least))
    places = load_places(read_owned(values["places"])) if values.get("places") else None
    return open_registry(catalogue, places=places, **({} if service is None else {"standing": ModelDecisions(service).standing}))


def _input(kind: str, file: str, values: Json, *, at: str) -> Json:
    given = _json(file)
    if kind not in _INPUT or not has_exactly(given, _INPUT[kind]) or not has_exactly(given["context"], _CONTEXT):
        _usage("admission: statement, context, authors; qualification: also receipts")
    authors, receipts = given["authors"], given.get("receipts", [])
    if not isinstance(authors, list) or not all(isinstance(a, str) and a for a in authors) or not isinstance(receipts, list):
        _usage("authors: registered names; receipts: a list")
    request = ModelDecisions.request_for(kind, given["statement"], given["context"], authors, receipts=receipts)
    if kind == "qualification" and (why := registry_from(values).qualification_subject(given["statement"], receipts, at=at)) is not None:
        refuse(why)
    return {**given, "request": request}


def _status(values: Json, at: str, io: Any) -> int:
    r = registry_from(values)
    if values.get("verify"):
        if not values.get("places"):
            fail("usage", "option_required", "--places")
        for m in r.models():
            r.verify(m)
    io.out(pretty(r.status(at)))
    return EXIT["ok"]


def _verify(id: str, values: Json, io: Any) -> int:
    if not values.get("places"):
        fail("usage", "option_required", "--places")
    r = registry_from(values)
    m = r.find(id)
    problems = r.verify(m)
    about = {"schema": "dsi.model-verification.v1", "registry_digest": r.digest, "id": m.id, **m.identity()}
    io.out(pretty({**about, "verified": not problems, "problems": problems}))
    return EXIT["refused"] if problems else EXIT["ok"]


def _digest(kind: str, file: str, io: Any) -> int:
    if kind not in KINDS or kind in ("catalogue", "places"):
        _usage()
    io.out(f"{digest(check(kind, _json(file)))}\n")
    return EXIT["ok"]


def _whole(values: Json, name: str) -> int | None:
    text = values.get(name)
    if text is None:
        return None
    if not text.isascii() or not text.isdigit() or len(text) > 15:
        _usage(f"--{name}: a whole number")
    return int(text)


def _discover(folders: Sequence[str], values: Json, io: Any) -> int:
    if not all(os.path.isdir(f) for f in folders):
        fail("usage", "folder_missing")
    catalogue = load_catalogue(read_owned(values["catalogue"])) if values.get("catalogue") else None
    io.out(pretty(discover(folders, catalogue=catalogue)))
    return EXIT["ok"]


def _plan(folder: str, files: Sequence[str], values: Json, io: Any) -> int:
    parallel, budget, context = _whole(values, "parallel"), _whole(values, "memory-bytes"), _whole(values, "max-context")
    allowance = _whole(values, "allowance-bytes")
    checked(1 if parallel is None else parallel, budget, context)
    out = plan(
        os.path.abspath(folder), files, parallel=1 if parallel is None else parallel, budget_bytes=budget, max_context=context,
        allowance_bytes=ALLOWANCE if allowance is None else allowance,
    )
    io.out(pretty(out))
    return EXIT[{"fits": "ok", "does_not_fit": "failed", "unknown": "unavailable"}[out["result"]]]


def run(argv: Sequence[str], io: Any, *, clock: Callable[[], float] = lambda: time.time() * 1000) -> int:
    options = {**dict.fromkeys(("catalogue", "places", "min-version", "at", "envelope", *_PLAN, *_AUTHORITY), "text"), "verify": "flag"}
    try:
        values, words = parse(argv, options, positionals=True)
    except OptionError:
        _usage()
    match words:
        case ["status"]:
            return _status(values, values.get("at") or iso(clock()), io)
        case ["verify", id]:
            return _verify(id, values, io)
        case ["describe", ("gguf" | "safetensors") as form, folder, *paths] if paths:
            io.out(pretty(describe(os.path.abspath(folder), paths, form)))
            return EXIT["ok"]
        case ["discover", *folders] if folders:
            return _discover(folders, values, io)
        case ["plan", folder, *paths] if paths:
            return _plan(folder, paths, values, io)
        case ["digest", kind, file]:
            return _digest(kind, file, io)
        case ["request", kind, file] if kind in OPERATIONS:
            io.out(pretty(_input(kind, file, values, at=values.get("at") or iso(clock()))["request"]))
            return EXIT["ok"]
        case ["apply", kind, file] if kind in OPERATIONS and values.get("envelope"):
            given = _input(kind, file, values, at=iso(clock()))
            service = service_from(values) or AuthorityService(unconnected)
            out = ModelDecisions(service).record(
                kind, given["statement"], _json(values["envelope"]), given["context"], given["authors"], receipts=given.get("receipts", ()),
            )
            fields = ("status", "code", "op_key", "assurance", "synthetic")
            io.out(pretty({"schema": "dsi.approval-result.v1", "kind": kind, **{k: out.get(k) for k in fields}}))
            return EXIT[_EXIT.get(out["status"], "failed")]
    _usage()
