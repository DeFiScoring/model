"""Synthetic material for the protocol tests. Nothing here is a measurement, and no text of a public case is repeated here."""

import hashlib
from copy import deepcopy
from functools import lru_cache

from dsi_eval.core.canonical import digest, seal
from dsi_eval.protocol.contamination import scan
from dsi_eval.protocol.gates import COUNTING, approvable_digest, eligible_cases
from dsi_eval.protocol.holdout import commit
from dsi_eval.protocol.suite import development_digest, development_records
from dsi_eval.protocol.values import read

NOW, AT, BEFORE = "2026-06-01T00:00:00Z", "2026-05-20T00:00:00Z", "2026-05-10T00:00:00Z"
EARLY, LATE = "2026-01-01T00:00:00Z", "2026-05-01T00:00:00Z"
KEY = bytes([7]) * 32  # test key only


def put(*path, value):
    """A change: sets the value at this path."""

    def change(target):
        for step in path[:-1]:
            target = target[step]
        target[path[-1]] = value

    return change


def cut(*path):
    """A change: deletes what is at this path."""

    def change(target):
        for step in path[:-1]:
            target = target[step]
        del target[path[-1]]

    return change


def codes(report):
    return list(dict.fromkeys(f["code"] for f in report["findings"]))


def dictionary():
    return read("metric-dictionary.v1.json")


def approve(d):
    d["status"] = "accepted"
    d["owner_approval"] = {"role": "owner", "reference": "test-only", "at": BEFORE, "dictionary_digest": approvable_digest(d)}
    return d


def accepted_dictionary(change=lambda d: None):
    d = dictionary()
    for source in d["sources"]:
        source["read"] = "direct"
    change(d)
    return approve(d)


def words(name):
    """Texts without shared five-word runs: every word depends on the name."""
    return " ".join(hashlib.sha256(f"{name}:{i}".encode()).hexdigest()[:7] for i in range(14))


def case(name, split, **over):
    return {
        "id": name,
        "split": split,
        "family": f"fam-{name}",
        "root_cause": f"rc-{name}",
        "lineage": f"lin-{name}",
        "as_of": LATE if split == "heldout" else EARLY,
        "text": words(name),
        "code": [],
        **over,
    }


_MIX = (
    ("engineering", "routine-bug", 40),
    ("engineering", "multi-file-feature", 40),
    ("engineering", "comprehension", 40),
    ("engineering", "security", 80),
    ("protocol", "protocol-research", 80),
    ("quant", "domain-calculation", 80),
    ("chain", "chain-reconstruction", 10),
)


@lru_cache(maxsize=1)
def material():
    """Private cases, their registry and a clean scan against the public suite. Built once; it is only read."""
    entries, cases, answers = [], [], []
    for category, kind, n in _MIX:
        for i in range(n):
            family = f"{kind}-{i}"
            answer = {"value": words(f"{family}:answer")}
            private = {"task": words(family), "answer": answer, "family": family}
            e = commit(private, key=KEY, category=category, kind=kind, mandatory=category != "engineering", registered_at=BEFORE)
            canary = "canary-" + "".join(c if c.isascii() and c.isalnum() else "-" for c in e["id"])
            entries.append(e)
            cases.append(case(e["id"], "heldout", text=f"{words(e['id'])} {canary}", family=e["family"], root_cause=e["family"], lineage=e["id"]))
            answers.append({"id": e["id"], "type": "json", "expected": answer, "canary": canary})
    registry = {
        "schema": "dsi.holdout-registry/2",
        "status": "active",
        "implementation_role": "builder",
        "custodian_role": "custodian",
        "closed_at": BEFORE,
        "notice": "test only",
        "entries": entries,
    }
    given = {"cases": [*development_records(), *cases], "answers": answers, "corpora": [{"id": "index", "text": "unrelated notes"}], "scanned_by": "custodian"}
    return registry, given, scan(**given)


def scan_input():
    return deepcopy(material()[1])


def world(dict_=None, level="L2"):
    """A complete, passing and entirely invented evidence package."""
    dict_ = dict_ or accepted_dictionary()
    registry, _, contamination = deepcopy(material())
    chosen = next(row for row in dict_["levels"] if row["level"] == level)
    rows = {}
    for g in dict_["gate_sets"][chosen["gate_set"]]:
        result = {"count": 0} if g["rule"] in COUNTING else {"outcome": "pass"}
        rows[g["metric"]] = [{"case": e["id"], **result} for e in eligible_cases(g["metric"], registry)]
    evidence = seal(
        {
            "schema": "dsi.qualification-evidence/2",
            "subject": "subject-1",
            "level": level,
            "split": "heldout",
            "source_kind": "measured-local",
            "measured_at": AT,
            "evaluator": "evaluator",
            "operator": "operator",
            "dictionary_digest": digest(dict_),
            "registry_digest": digest(registry),
            "contamination": seal({**contamination, "scanned_at": "2026-05-15T00:00:00Z"}),
            "environment_digest": digest({"node": 22}),
            "rows": rows,
        }
    )
    return {
        "dictionary": dict_,
        "registry": registry,
        "development_digest": development_digest(),
        "subject": "subject-1",
        "level": level,
        "scope": "test scope",
        "evidence": evidence,
        "attestations": {a: digest(a) for a in (*dict_["prerequisites"], *chosen["attestations"])},
        "now": NOW,
        "builders": ["builder"],
    }


def reseal(evidence, change):
    copy = deepcopy(evidence)
    change(copy)
    return seal(copy)


def rework(change, dict_=None):
    """Changes a world and repairs every digest, as a determined person could."""
    w = world(dict_)
    change(w)
    e = w["evidence"]
    e["dictionary_digest"], e["registry_digest"] = digest(w["dictionary"]), digest(w["registry"])
    e["contamination"] = seal(e["contamination"])
    w["evidence"] = seal(e)
    return w


def approval(assessment, **over):
    return {
        "schema": "dsi.decision.v1",
        "id": "decision.test",
        "kind": "human-approval",
        "subject": {"kind": "evidence", "digest": digest(assessment)},
        "outcome": "allow",
        "reason": "reviewed",
        "decided_by": {"id": "owner-1", "role": "human-owner", "kind": "human"},
        "policy_digest": None,
        "evidence_ids": [],
        "decided_at": NOW,
        "expires_at": "2026-06-08T00:00:00Z",
        **over,
    }
