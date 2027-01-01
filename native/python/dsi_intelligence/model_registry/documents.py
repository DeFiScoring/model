"""The documents of the registry and the rules that a schema cannot express. Nothing here reads a model file."""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping, Sequence
from copy import deepcopy
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError
from jsonschema.validators import extend

from ..core.canonical import digest, u16
from ..core.errors import DsiError, fail
from ..core.jsre import js
from ..core.strict import parse
from ..core.times import utc_ms

Json = dict[str, Any]
KINDS = ("weights", "adapter", "runtime", "prompt", "profile", "admission", "qualification", "catalogue", "places")
#: The form of a profile whose model writes text. A model for retrieval has the other form.
CHAT = "dsi.model-profile.v1"
#: The lists of a catalogue that hold documents with a name.
NAMED = ("weights", "adapters", "runtimes", "prompts", "profiles")
CLASSES, RISKS = ("public", "internal", "restricted"), ("low", "medium", "high")
_SCHEMA = json.loads(Path(__file__).with_name("documents.v1.json").read_text("utf-8"))


def _pattern(_v: Any, pattern: str, instance: Any, _s: Any) -> Iterator[ValidationError]:
    """In Python `$` also matches before a last newline. Here it does not."""
    if isinstance(instance, str) and not js(pattern, "u").search(instance):
        yield ValidationError("pattern")


_Validator = extend(Draft202012Validator, {"pattern": _pattern})
_validators = {k: _Validator({"$defs": _SCHEMA["$defs"], "$ref": f"#/$defs/{k}"}) for k in KINDS}


def _bad(kind: str, found: Sequence[str]) -> DsiError:
    return DsiError("usage", f"invalid_model_{kind}", ", ".join(sorted(set(found), key=u16)[:8]))


def within_scope(low: Mapping[str, str], high: Mapping[str, str]) -> bool:
    return all(order.index(low[k]) <= order.index(high[k]) for k, order in (("max_classification", CLASSES), ("risk_ceiling", RISKS)))


def scope_covers(scope: Mapping[str, str], task: Mapping[str, Any]) -> bool:
    requested = ((CLASSES, task.get("classification"), scope["max_classification"]), (RISKS, task.get("risk"), scope["risk_ceiling"]))
    return all(value in order and order.index(value) <= order.index(limit) for order, value, limit in requested)


def _own_rules(kind: str, v: Json) -> Iterator[str]:
    files = [f["path"] for f in v.get("files", ())]
    if len({p.casefold() for p in files}) != len(files):
        yield "duplicate_file"
    if kind == "runtime" and v["program"] not in files:
        yield "program_not_listed"
    if kind == "weights" and v["format"] == "gguf" and any(not p.endswith(".gguf") for p in files):
        yield "format_mismatch"
    if kind == "profile" and v["schema"] == CHAT and v["serving"]["max_output_tokens"] >= v["serving"]["context_tokens"]:
        yield "output_fills_context"
    if kind in ("admission", "qualification"):
        start, end = utc_ms(v["issued_at"]), utc_ms(v["expires_at"])
        if start is None or end is None:
            yield "impossible_date"
        elif end <= start:
            yield "time_range_reversed"


def check(kind: str, value: Any) -> Json:
    """Returns the document when it is valid. The error names places and rules, and never repeats a value."""
    if found := [f"schema:{'/'.join(map(str, e.absolute_path)) or '/'}:{e.validator}" for e in _validators[kind].iter_errors(value)]:
        raise _bad(kind, [f if len(f) < 120 else f[:120] for f in found])
    if found := list(_own_rules(kind, value)):
        raise _bad(kind, found)
    return value


def _names(c: Json) -> Iterator[str]:
    for part in NAMED:
        ids = [d["id"] for d in c[part]]
        if part == "prompts":
            ids = [f"{d['id']}@{d['version']}" for d in c[part]]
        # A second revision of a profile needs a name of its own. Otherwise a name would mean two models.
        if len(set(ids)) != len(ids):
            yield f"duplicate_id:{part}"


def _links(c: Json, by: Mapping[str, Mapping[str, Json]]) -> Iterator[str]:
    for a in c["adapters"]:
        if a["weights"] not in by["weights"]:
            yield "adapter_without_weights"
    for p in c["profiles"]:
        w, a = by["weights"].get(p["weights"]), by["adapters"].get(p["adapter"]) if p["adapter"] else None
        if w is None:
            yield "profile_without_weights"
        elif w["max_context_tokens"] is not None and p["serving"]["context_tokens"] > w["max_context_tokens"]:
            yield "context_over_model"
        if p["runtime"] not in by["runtimes"]:
            yield "profile_without_runtime"
        if p["adapter"] and a is None:
            yield "profile_without_adapter"
        elif a is not None and a["weights"] != p["weights"]:
            yield "adapter_of_other_weights"
        if p["prompt"] and p["prompt"] not in by["prompts"]:
            yield "profile_without_prompt"


def _statements(c: Json, profiles: Mapping[str, Json]) -> Iterator[str]:
    for part, kind in (("admissions", "admission"), ("qualifications", "qualification")):
        for r in c[part]:
            yield from _own_rules(kind, r["statement"])
            if r["statement"]["profile"] not in profiles:
                yield f"{kind}_without_profile"
    seen = set()
    for r in c["qualifications"]:
        s = r["statement"]
        p = profiles.get(s["profile"])
        if p is not None:
            if s["task_kind"] not in p["tasks"] or not within_scope(s["scope"], p["scope"]):
                yield "qualification_over_profile"
            if s["max_context_tokens"] > p["serving"]["context_tokens"]:
                yield "qualification_over_profile"
        key = (s["profile"], s["task_kind"], s["version"])
        if key in seen:
            yield "duplicate_qualification"
        seen.add(key)


class Catalogue:
    """A checked catalogue. `digest` does not depend on the order in which somebody wrote the lists."""

    def __init__(self, value: Any) -> None:
        c = deepcopy(check("catalogue", value))
        self.by: dict[str, dict[str, Json]] = {part: {digest(d): d for d in c[part]} for part in NAMED}
        found = [f for part in NAMED for d in c[part] for f in _own_rules(part.removesuffix("s") if part != "weights" else part, d)]
        found += [*_names(c), *_links(c, self.by), *_statements(c, self.by["profiles"])]
        if found:
            raise _bad("catalogue", found)
        self.version: int = c["version"]
        self.admissions: list[Json] = c["admissions"]
        self.qualifications: list[Json] = c["qualifications"]
        self.evaluations: list[Json] = c.get("evaluations", [])
        self.withdrawn = frozenset(c["withdrawn"])
        lists = {k: sorted(digest(x) for x in c[k]) for k in (*NAMED, "admissions", "qualifications")}
        if "evaluations" in c:
            lists["evaluations"] = sorted(digest(x) for x in self.evaluations)
        self.digest = digest({"schema": c["schema"], "version": c["version"], **lists, "withdrawn": sorted(c["withdrawn"])})

    def named(self, part: str, id: object) -> tuple[str, Json] | None:
        """Only an exact name or digest finds something. "latest", another spelling or a part of a name finds nothing."""
        return next(((d, x) for d, x in self.by[part].items() if id in (x["id"], d)), None)


def load_catalogue(raw: bytes, *, min_version: int = 1) -> Catalogue:
    """min_version: the newest version that was already used. An older copy could bring back a withdrawn model."""
    c = Catalogue(parse(raw))
    if c.version < min_version:
        fail("drift", "catalogue_downgrade")
    return c


def load_places(raw: bytes) -> dict[str, str]:
    """digest of a document -> the folder with its files."""
    return dict(check("places", parse(raw))["roots"])
