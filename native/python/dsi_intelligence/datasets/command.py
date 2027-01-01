"""`dsi-intelligence datasets`. It prints counts, reasons and digests. Lists of IDs go to the private research store."""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from ..core.canonical import pretty
from ..core.errors import EXIT, fail
from ..core.options import OptionError, parse
from ..core.state import private_dir, store_dir
from ..core.strict import parse as strict

NAME = "datasets"
SUMMARY = (
    "Datasets with separate rights for each purpose: datasets preflight INPUT.json --at TIME | datasets build INPUT.json | "
    "datasets check MANIFEST.json [OTHER.json] | datasets impact INPUT.json | datasets summary INPUT.json --simulated [--legacy-diagnostic]"
)
_PREFLIGHT = ("grants", "facts", "exclusion", "grant_purpose", "audience", "knowledge")
_BUILD = (
    "name", "version", "purpose", "grant_purpose", "audience", "as_of", "split", "facts", "observations", "grants", "role", "exclusion", "knowledge",
    "previous",
)
_SUMMARY = ("manifest", "facts", "exclusion", "knowledge", "decision", "built_by", "purpose")
_KNOWLEDGE = ("dir", "watermark", "keyring", "channel")


def _read(file: str) -> Any:
    try:
        return strict(Path(file).read_bytes())
    except (OSError, ValueError):
        fail("usage", "input_unreadable")


def _given(file: str, fields: Sequence[str]) -> dict[str, Any]:
    x = _read(file)
    if not isinstance(x, dict) or any(k not in fields for k in x):
        fail("usage", "invalid_arguments", f"input: {', '.join(fields)}")
    if not all(isinstance(x.get(k, []), list) for k in ("grants", "facts", "observations", "manifests", "derived", "withdrawn")):
        fail("usage", "invalid_arguments", "lists")
    return x


def _keep(folder: Path, name: str, value: Any) -> str:
    """Never replaces a file: a version of a dataset is written once."""
    private_dir(folder)
    try:
        with os.fdopen(os.open(folder / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
            f.write(pretty(value).encode())
    except FileExistsError:
        fail("refused", "dataset_version_exists", "a changed dataset needs a new version")
    return f"datasets/{name}"


def _preflight(file: str, at: str, env: Mapping[str, str], clock: Callable[[], float]) -> tuple[dict[str, Any], bool]:
    from ..core.times import utc_ms
    from ..intake.importer import list_candidates
    from ..intake.store import open_store
    from ..knowledge.release.command import exclusion_from_input
    from ..knowledge.release.store import open_release_store
    from .preflight import preflight

    x = _given(file, _PREFLIGHT)
    asked = utc_ms(at)
    if asked is not None and asked > clock():
        fail("usage", "as_of_in_future")
    if not isinstance(x.get("grant_purpose"), str) or not isinstance(x.get("audience"), str):
        fail("usage", "invalid_arguments", "grant_purpose and audience")
    exclusion = exclusion_from_input(x.get("exclusion"))
    k, withdrawn, check = x.get("knowledge"), (), {"state": "not_supplied"}
    if k is not None:
        if not isinstance(k, dict) or set(k) != set(_KNOWLEDGE):
            fail("usage", "invalid_arguments", f"knowledge: {', '.join(_KNOWLEDGE)}")
        store = open_release_store(**k, exclusion=exclusion, now=clock)
        notice, standing = store.notice_state(), store.status()
        withdrawn = store.revoked()
        check = {"state": "verified", "notice": standing["notice"], "expires_at": notice["expires_at"]}
    r = preflight(
        candidates=list_candidates(open_store(store_dir("research", env))), grants=x.get("grants", []), facts=x.get("facts", []), exclusion=exclusion,
        grant_purpose=x["grant_purpose"], audience=x["audience"], at=at, withdrawn=withdrawn,
    )
    if k is not None and (store.notice_state() != notice or store.status() != standing):
        fail("refused", "dataset_source_changed")
    shown = {k: v for k, v in r.items() if k != "lines"}
    ready = r["passages"] > 0 and set(r["status"]) == {"ready"}
    return {**shown, "withdrawal_check": check, "exclusion": "supplied" if exclusion else "missing, everything is quarantined"}, ready


def _build(file: str, env: Mapping[str, str], clock: Callable[[], float]) -> tuple[dict[str, Any], bool]:
    from ..core.times import iso
    from ..knowledge.release.command import exclusion_from_input
    from ..knowledge.release.store import open_release_store
    from .build import PURPOSES, build_dataset, corrections_of
    from .materials import from_observations, from_view

    x, now = _given(file, _BUILD), clock()
    k, purpose = x.get("knowledge"), x.get("purpose")
    if purpose not in PURPOSES or not all(isinstance(x.get(n), str) for n in ("name", "audience", "as_of")):
        fail("usage", "invalid_arguments", "purpose, name, audience, as_of")
    if k is not None and (not isinstance(k, dict) or set(k) != set(_KNOWLEDGE)):
        fail("usage", "invalid_arguments", f"knowledge: {', '.join(_KNOWLEDGE)}")
    exclusion, withdrawn, release = exclusion_from_input(x.get("exclusion")), [], None
    materials = from_observations(x.get("observations", []), grants=x.get("grants", []), role=x.get("role", "blockchain"))
    if k is not None:
        store = open_release_store(**k, exclusion=exclusion, now=clock)
        uses, fixed = PURPOSES[purpose]
        view = store.view(use=uses[-1], purpose=fixed or x.get("grant_purpose") or "", audience=x["audience"])
        materials += from_view(view, x.get("facts", []))
        withdrawn, release = store.revoked(), view["release"]
    out = build_dataset(
        materials, name=x["name"], version=x.get("version", 1), purpose=purpose, grant_purpose=x.get("grant_purpose"), audience=x["audience"], as_of=x["as_of"],
        at=iso(now), exclusion=exclusion, release=release, withdrawn=withdrawn, split=x.get("split", {"method": "none"}), previous=x.get("previous"),
        corrections=corrections_of(x.get("facts", [])),
    )
    m, folder = out["manifest"], store_dir("research", env) / "datasets"
    if k is not None:
        ids = [item["id"] for item in m["items"] if item["kind"] == "passage"]
        standing = store.recheck(view, ids)
        if not standing["same_state"] or len(standing["live"]) != len(ids):
            fail("refused", "dataset_source_changed")
    files = [_keep(folder, f"{m['name']}-v{m['version']}.{kind}.json", out[kind]) for kind in ("manifest", "report")]
    return {
        "schema": "dsi.dataset-build.v1", "manifest_digest": m["digest"], "status": m["status"], "purpose": purpose, "counts": m["counts"],
        "reasons": out["report"]["reasons"], "private_files": files,
    }, bool(m["items"])


def _check(files: Sequence[str]) -> tuple[dict[str, Any], bool]:
    from .build import check_dataset
    from .use import overlap

    ms = [check_dataset(_read(f)) for f in files]
    out: dict[str, Any] = {
        "schema": "dsi.dataset-check.v1",
        "datasets": [{"manifest_digest": m["digest"], **{k: m[k] for k in ("name", "version", "purpose", "as_of", "status", "counts")}} for m in ms],
    }
    if len(ms) == 1:
        return out, True
    shared = overlap(*ms)
    return {**out, "overlap": {k: shared[k] for k in ("separate", "shared", "near_duplicates")}}, shared["separate"]


def _impact(file: str) -> tuple[dict[str, Any], bool]:
    from .use import dataset_impact

    x = _given(file, ("manifests", "derived", "withdrawn"))
    if set(x) != {"manifests", "derived", "withdrawn"}:
        fail("usage", "invalid_arguments", "manifests, derived and withdrawn")
    r = dataset_impact(x["manifests"], x["derived"], x["withdrawn"])
    r = {**r, "withdrawn": len(r["withdrawn"]), "datasets": [{**d, "items": len(d["items"])} for d in r["datasets"]]}
    return r, not r["datasets"] and not r["artifacts"]


def summary_from_request(
    x: Any, clock: Callable[[], float], *, simulated: bool, read: Callable[[str], Any],
) -> dict[str, Any]:
    """Run the same dataset observation for the CLI and the local readiness report."""
    from ..knowledge.release.command import exclusion_from_input
    from ..knowledge.release.store import open_release_store
    from .summary import summarize

    if not isinstance(x, dict) or set(x) - set(_SUMMARY) or not isinstance(x.get("facts", []), list):
        fail("usage", "invalid_arguments", "summary inputs")
    k = x.get("knowledge")
    if (
        not isinstance(k, dict) or set(k) != set(_KNOWLEDGE)
        or not isinstance(k["keyring"], dict)
        or not all(isinstance(k[n], str) for n in ("dir", "watermark", "channel"))
        or not all(isinstance(x.get(n), str) for n in ("manifest", "built_by", "purpose"))
    ):
        fail("usage", "invalid_arguments", "summary inputs")
    exclusion = exclusion_from_input(x.get("exclusion"))
    store = open_release_store(**k, exclusion=exclusion, now=clock)
    return summarize(
        read(x["manifest"]), store=store, exclusion=exclusion, facts=x.get("facts", []), decision=x.get("decision"),
        built_by=x["built_by"], purpose=x["purpose"], now=clock, simulated=simulated,
    )


def _summary(file: str, clock: Callable[[], float], *, simulated: bool, legacy: bool) -> dict[str, Any]:
    from .summary import diagnostic

    out = summary_from_request(_given(file, _SUMMARY), clock, simulated=simulated, read=_read)
    return diagnostic(out) if legacy else out


def run(argv: Sequence[str], io: Any, *, clock: Callable[[], float] = lambda: time.time_ns() // 1_000_000) -> int:
    """Exit code 0: everything is ready, separate or unaffected. 1: something is missing or affected."""
    try:
        values, args = parse(argv, {"at": "text", "simulated": "flag", "legacy-diagnostic": "flag"}, positionals=True)
    except OptionError:
        fail("usage", "invalid_arguments")
    given = getattr(io, "env", None)
    env, at = os.environ if given is None else given, values.get("at")
    simulated, legacy = bool(values.get("simulated")), bool(values.get("legacy-diagnostic"))
    if (simulated or legacy) and (not args or args[0] != "summary"):
        fail("usage", "invalid_arguments", SUMMARY)
    match args:
        case ["summary", file] if at is None:
            out, good = _summary(file, clock, simulated=simulated, legacy=legacy), True
        case ["preflight", file] if at:
            out, good = _preflight(file, at, env, clock)
        case ["build", file] if at is None:
            out, good = _build(file, env, clock)
        case ["check", *files] if at is None and len(files) in (1, 2):
            out, good = _check(files)
        case ["impact", file] if at is None:
            out, good = _impact(file)
        case _:
            fail("usage", "invalid_arguments", SUMMARY)
    io.out(pretty(out))
    return EXIT["ok"] if good else EXIT["failed"]
