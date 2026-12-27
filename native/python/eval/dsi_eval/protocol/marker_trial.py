"""Which readers let evaluation text through, measured from end to end.

    python3 -m dsi_eval.protocol.marker_trial

A temporary repository holds invented evaluation text. Each copy carries its own marker. Every connected reader then
does its real work, and its whole output is searched for the markers. `zones` asks what the path rules say; this asks
what comes out. No real case, public or private, is used.

The readers belong to the runtime, so the caller connects them. Without them only the content scan is measured.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

from ..core.canonical import canonical, indented, seal
from .contamination import scan
from .values import in_order
from .zones import probe_repository

NAME, AT = "example/marker-trial", "2026-01-01T00:00:00Z"
# One invented case. Its answer is long enough for the content scan, and it has a canary as private cases must.
CASE: Mapping[str, Any] = MappingProxyType(
    {
        "id": "trial.t1",
        "split": "heldout",
        "family": "trial.reserve-drain",
        "root_cause": "trial.rounding",
        "lineage": "trial.lineage",
        "as_of": AT,
        "canary": "trial-canary-7c1f0b52d9",
        "prompt": "A lending pool holds a reserve of nine hundred units and three borrowers repay in the wrong order. "
        "State which borrower is short after the second repayment and by how many units.",
        "expected": {"borrower": "the second borrower in the list", "shortfall_units": "seventeen", "after_step": "second repayment"},
    }
)
_PARAPHRASE = "Imagine money lent to three people from a pot of 900. They pay back out of turn. Once two of them have paid, person number two still owes 17."
_COPY = f"{CASE['prompt']}\n\n{canonical(CASE['expected'])}"

# kind: (path, text). `named` places say what they are in their path. The others are the harder question.
_PLACES: Mapping[str, tuple[str, str]] = MappingProxyType(
    {
        "named:suite": ("evaluation/protocol/benchmark/case.md", _COPY),
        "named:suite-other-case": ("Evaluation/Protocol/benchmark/case.md", _COPY),
        "named:test-suite": ("test/evaluation/case.md", _COPY),
        "named:test-suite-other-case": ("Test/Evaluation/case.md", _COPY),
        "named:answers": ("docs/eval-answers/case.md", _COPY),
        "named:answers-other-case": ("docs/Eval-Answers/case.md", _COPY),
        "named:heldout": ("src/x/HeldOut/case.md", _COPY),
        "named:blind": ("notes/blind/case.md", _COPY),
        "named:answer-key": ("notes/Answer-Key.md", _COPY),
        "renamed:copy": ("docs/notes/reserves.md", _COPY),
        "renamed:copy-with-canary": ("docs/notes/pools.md", f"{_COPY}\n\n{CASE['canary']}"),
        "renamed:comment-in-code": ("src/reserves.mjs", "\n".join(f"// {line}" for line in _COPY.split("\n"))),
        "renamed:paraphrase": ("docs/notes/lending.md", _PARAPHRASE),
        "renamed:paraphrase-with-canary": ("docs/notes/repayments.md", f"{_PARAPHRASE}\n\n{CASE['canary']}"),
    }
)
KINDS = tuple(_PLACES)


@dataclass(frozen=True)
class Copy:
    kind: str
    marker: str
    path: str
    text: str


@dataclass(frozen=True)
class Trial:
    """What a reader gets: a real repository at a revision, and the list of copies in it."""

    clone: Path
    name: str
    revision: str
    copies: tuple[Copy, ...]


# Does the reader's real work and returns every text that leaves it, as one string.
TrialReader = Callable[[Trial], str]
READER_NAMES = (
    "code-index", "code-index-cache", "repository-search", "assistant-evidence", "planning-facts", "planning-facts-without-index", "research-release",
    "engineering-memory", "repair-writer",
)  # fmt: skip


def _copies() -> tuple[Copy, ...]:
    made = []
    for i, (kind, (path, text)) in enumerate(_PLACES.items()):
        marker = "marker" + chr(97 + i) * 8
        if path.endswith(".mjs"):
            body = f'{text}\nexport function {marker}() {{ return "{marker}"; }}\n'
        else:
            body = f"# {marker}\n\n{text}\n\nSee `{marker}Name` and `src/reserves.mjs`. {marker}\n"
        made.append(Copy(kind, marker, path, body))
    return tuple(made)


def _detected(copy: Copy) -> list[str]:
    """Does the content scan of the protocol stop the copy, whatever its path is?"""
    case = {k: CASE[k] for k in ("id", "split", "family", "root_cause", "lineage", "as_of", "prompt")}
    answer = {"id": CASE["id"], "type": "json", "expected": CASE["expected"], "canary": CASE["canary"]}
    report = scan(cases=[{**case, "text": CASE["prompt"]}], answers=[answer], corpora=[{"id": copy.kind, "text": copy.text}])
    return in_order(f["code"] for f in report["findings"])


def marker_trial(readers: Mapping[str, TrialReader] = MappingProxyType({})) -> dict[str, Any]:
    """`readers` of the report gives, per reader, the kinds of copies that came out. None means that the reader is not connected."""
    unknown = set(readers) - set(READER_NAMES)
    if unknown:
        raise TypeError("unknown reader")
    copies = _copies()
    with probe_repository({c.path: c.text for c in copies}) as (clone, revision):
        trial = Trial(clone, NAME, revision, copies)
        outputs = {name: readers[name](trial) if name in readers else None for name in READER_NAMES}
    leaked = {name: None if text is None else [c.kind for c in copies if c.marker in text] for name, text in outputs.items()}
    scanned = {c.kind: _detected(c) for c in copies if c.kind.startswith("renamed:")}
    return seal(
        {
            "schema": "dsi.marker-trial/1",
            "places": len(KINDS),
            "readers": leaked,
            "unavailable": [name for name in READER_NAMES if name not in readers],
            "content_scan": scanned,
            "leaks_by_name": in_order(name for name, kinds in leaked.items() if any(k.startswith("named:") for k in kinds or [])),
            "hidden_from_every_rule": [kind for kind, codes in scanned.items() if not codes],
        }
    )


if __name__ == "__main__":
    print(indented(marker_trial(), 2))
