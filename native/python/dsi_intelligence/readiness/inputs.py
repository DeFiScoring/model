"""Reads finished summaries and refuses everything else. It opens no store, no model and no network.

A refused summary gives no evidence. The report counts it with a reason, and never with its name or content.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from ..core.canonical import digest
from ..core.errors import DsiError
from ..core.strict import parse
from ..core.times import utc_ms
from ..inference.trials.receipt import check_receipt
from ..model_registry.qualification import RECEIPT_V1, RECEIPT_V2, receipt_problem

Json = dict[str, Any]
_SCHEMA = json.loads(Path(__file__).with_name("inputs.v1.json").read_text("utf-8"))
#: Schema of a summary -> its name here.
KINDS = {
    "dsi.readiness-scope.v1": "scope", "dsi.model-status.v1": "status", "dsi.corpus-summary.v1": "corpus", RECEIPT_V1: "evaluation", RECEIPT_V2: "evaluation",
    "dsi.trial-receipt.v1": "trial",
}
_validators = {k: Draft202012Validator({"$defs": _SCHEMA["$defs"], "$ref": f"#/$defs/{k}"}) for k in KINDS.values() if k not in ("trial", "evaluation")}
_TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z", re.ASCII)


def _times(x: Any) -> Iterable[str]:
    if isinstance(x, str):
        if _TIME.fullmatch(x):
            yield x
    elif isinstance(x, dict | list):
        for v in x.values() if isinstance(x, dict) else x:
            yield from _times(v)


def _problem(kind: str, v: Json) -> str | None:
    if kind == "trial":
        try:
            check_receipt(v)
        except DsiError:
            return "wrong_form"
    elif kind == "evaluation":
        why = receipt_problem(v)
        if why is not None:
            return "seal_broken" if why == "evidence_seal_broken" else "wrong_form"
    elif not _validators[kind].is_valid(v):
        return "wrong_form"
    if any(utc_ms(t) is None for t in _times(v)):
        return "impossible_date"
    return None


@dataclass
class Summaries:
    """What was accepted. `refused` maps a reason to a count."""

    scope: Json | None = None
    status: Json | None = None
    corpora: dict[str, Json] = field(default_factory=dict)
    trials: dict[str, Json] = field(default_factory=dict)
    evaluations: dict[str, Json] = field(default_factory=dict)
    refused: dict[str, int] = field(default_factory=dict)
    repeated: int = 0
    historical: bool = False
    registry_verified: bool = False
    current_corpora: set[str] = field(default_factory=set)
    corpus_refusals: dict[str, tuple[str, str]] = field(default_factory=dict)

    def refuse(self, why: str) -> None:
        self.refused[why] = self.refused.get(why, 0) + 1

    def _one(self, name: str, v: Json) -> None:
        """Two different answers to one question. Neither is used."""
        old = getattr(self, name)
        if old is None:
            setattr(self, name, v)
        elif digest(old) == digest(v):
            self.repeated += 1
        else:
            raise DsiError("usage", f"two_{name}_summaries")

    def add(self, v: Any) -> None:
        from . import corpus

        name = v.get("schema") if isinstance(v, dict) else None
        dataset_summary = name == corpus.SCHEMA
        kind = "corpus" if dataset_summary else KINDS.get(name) if isinstance(name, str) else None
        if kind is None:
            return self.refuse("unknown_kind")
        why = corpus.problem(v) if dataset_summary else _problem(kind, v)
        if why is not None:
            return self.refuse(f"{kind}:{why}")
        if kind in ("scope", "status"):
            return self._one(kind, v)
        if kind == "corpus":
            if v["id"] in self.corpora and digest(self.corpora[v["id"]]) != digest(v):
                raise DsiError("usage", "two_corpus_summaries")
            self.repeated += v["id"] in self.corpora
            self.corpora[v["id"]] = v
            return None
        # The same run twice is one run.
        held, key = self.trials if kind == "trial" else self.evaluations, digest(v)
        self.repeated += key in held
        held[key] = v
        return None


def read(raws: Iterable[bytes], *, historical: bool = False) -> Summaries:
    out = Summaries(historical=historical)
    for raw in raws:
        try:
            v = parse(raw)
        except (DsiError, ValueError, RecursionError):
            out.refuse("unreadable")
            continue
        out.add(v)
    if out.scope is not None and len({s["id"] for s in out.scope["specialists"]}) != len(out.scope["specialists"]):
        raise DsiError("usage", "specialist_twice")
    return out
