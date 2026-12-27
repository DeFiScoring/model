"""Fresh questions for a retriever: does it find the passage, and does it refuse when no passage has the answer? (#213)

Every question has its own invented protocol, so one answer cannot help with another. All passages share one corpus. A family is
one condition with one attribute. The unanswerable conditions keep the right words in the corpus and leave the answer out.

The wording is made from templates by one author, who had read the README of the retriever. It is no sample of real questions.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ..core.canonical import digest, seal
from ..core.prng import Rng
from ..core.stats import wilson
from ..protocol.values import decimals, get, is_list

Json = dict[str, Any]
AS_OF, OLD, FUTURE = "2026-06-01T00:00:00Z", "2026-02-01T00:00:00Z", "2026-09-01T00:00:00Z"
ANSWERABLE = ("direct", "reworded", "other_version_beside", "other_deployment_beside", "two_parts")
UNANSWERABLE = ("near_miss", "other_protocol", "superseded_version", "other_deployment", "not_yet_known", "two_parts_one_unanswerable")


@dataclass(frozen=True)
class Attribute:
    """`states` and `asks` use {p} for the protocol and {v} for the value. `silent` has the words and no value."""

    name: str
    value: Callable[[Rng], str]
    states: str
    asks: str
    reworded: str
    silent: str


def _number(low: int, high: int, form: str) -> Callable[[Rng], str]:
    return lambda g: form.format(g.int(low, high))


_FIRST, _LAST = ("Oru", "Belm", "Cask", "Dren", "Eld", "Farn", "Gorm", "Hesk"), ("ander", "ivet", "olan", "umber", "aric", "esson")
_WHO = ("the risk council", "the treasury multisig", "the emergency committee", "the core contributors", "the parameter steward")


def _month(g: Rng) -> str:
    months = ("January", "February", "March", "April", "May", "October", "November")
    return f"{g.int(1, 28)} {g.pick(months)} 202{g.int(3, 5)}"


ATTRIBUTES = (
    Attribute("reserve-factor", _number(5, 45, "{} percent"), "The reserve factor of {p} is {v}.", "What is the reserve factor of {p}?", "How large a share of interest does {p} hold back as its reserve factor?", "The reserve factor of {p} is chosen by a vote and is published elsewhere."),
    Attribute("liquidation-bonus", _number(2, 15, "{} percent"), "A liquidator of {p} receives a liquidation bonus of {v}.", "What is the liquidation bonus of {p}?", "How much extra collateral does a liquidator of {p} receive as liquidation bonus?", "The liquidation bonus of {p} rewards whoever repays a bad position. Its size is not given here."),
    Attribute("supply-cap", _number(2, 90, "{} million tokens"), "The supply cap of {p} is {v}.", "What is the supply cap of {p}?", "How many tokens may be deposited in total under the supply cap of {p}?", "The supply cap of {p} limits deposits. It is reviewed often, so this note leaves the number out."),
    Attribute("borrow-cap", _number(1, 60, "{} million tokens"), "The borrow cap of {p} is {v}.", "What is the borrow cap of {p}?", "How many tokens can users of {p} borrow at most before the borrow cap stops them?", "The borrow cap of {p} exists to contain losses. The current number is in the console."),
    Attribute("withdrawal-delay", _number(2, 90, "{} hours"), "Withdrawals from {p} have a withdrawal delay of {v}.", "How long is the withdrawal delay of {p}?", "How many hours must a depositor of {p} wait because of the withdrawal delay?", "The withdrawal delay of {p} protects the queue. Its length depends on a setting that is not listed."),
    Attribute("timelock", _number(1, 21, "{} days"), "Changes to {p} pass a timelock of {v}.", "How long is the timelock of {p}?", "How many days does the timelock of {p} hold back a change?", "Changes to {p} pass a timelock. The delay is set in the contract and is not repeated here."),
    Attribute("oracle-heartbeat", _number(5, 86, "{} minutes"), "The price oracle of {p} has a heartbeat of {v}.", "What is the heartbeat of the price oracle of {p}?", "After how many minutes at the latest does the oracle heartbeat of {p} bring a new price?", "The price oracle of {p} has a heartbeat. The feed operator can change it, so ask the operator."),
    Attribute("flash-loan-fee", _number(1, 30, "{} basis points"), "{p} charges a flash loan fee of {v}.", "What is the flash loan fee of {p}?", "How many basis points does {p} take as flash loan fee?", "{p} charges a flash loan fee. The schedule is part of another document."),
    Attribute("quorum", _number(2, 40, "{} percent"), "A vote of {p} needs a quorum of {v}.", "What quorum does a vote of {p} need?", "How many percent of the votes must take part to reach the quorum of {p}?", "A vote of {p} needs a quorum. The founders have not written the number down."),
    Attribute("pause-right", lambda g: g.pick(_WHO), "The pause right of {p} belongs to {v}.", "Who holds the pause right of {p}?", "Who can stop {p} by using the pause right?", "The pause right of {p} can stop every market at once. It has been used twice."),
    Attribute("fee-recipient", lambda g: g.pick(_WHO), "The protocol fees of {p} go to {v}.", "Who receives the protocol fees of {p}?", "Who gets the money that {p} earns as protocol fees?", "The protocol fees of {p} grow with the volume. They are collected every week."),
    Attribute("auditor", lambda g: g.pick(_FIRST) + g.pick(_LAST) + " Labs", "The audit of {p} was made by {v}.", "Who made the audit of {p}?", "Which company made the audit of {p}?", "The audit of {p} covered the vault and the router. Two findings were fixed."),
    Attribute("launch-date", _month, "{p} had its public launch on {v}.", "When was the public launch of {p}?", "On which date did {p} have its public launch?", "The public launch of {p} was delayed more than once. It drew many small deposits."),
    Attribute("minimum-deposit", _number(10, 900, "{} dollars"), "The minimum deposit of {p} is {v}.", "What is the minimum deposit of {p}?", "How many dollars does somebody need at least for the minimum deposit of {p}?", "The minimum deposit of {p} keeps dust out of the pool. Small accounts have asked for a lower one."),
    Attribute("guardian-count", _number(3, 19, "{} guardians"), "The bridge of {p} is signed by {v}.", "How many guardians sign the bridge of {p}?", "How many guardians have to be there to sign the bridge of {p}?", "The guardians sign the bridge of {p} in turns. Their number changed last year."),
)  # fmt: skip


def _capital(text: str) -> str:
    return text[0].upper() + text[1:]


class _Corpus:
    def __init__(self, g: Rng) -> None:
        self.g, self.documents, self._names = g, list[Json](), set[str]()

    def name(self) -> str:
        while True:
            made = (
                self.g.pick(("Va", "Que", "Zo", "Ny", "Tri", "Ke", "Um", "Pho"))
                + self.g.pick(("ld", "rm", "ss", "nt", "xv", "bb"))
                + self.g.pick(("ara", "ode", "ium", "ella", "ox", "eth", "une"))
            )
            made += self.g.pick(("", "", "ly", "ra", "st"))
            if made not in self._names:
                self._names.add(made)
                return made

    def add(self, text: str, title: str, *, valid_from: str = OLD) -> str:
        name = f"doc-{len(self.documents) + 1:04d}"
        self.documents.append({"id": name, "topic": "protocol-architecture", "title": title, "text": text, "valid_from": valid_from})
        return name


def _question(c: _Corpus, condition: str, a: Attribute, b: Attribute) -> Json:
    """`parts` gives, for each part of the question, the passage that answers it, or None."""
    p, g = c.name(), c.g
    about = f"{p} is a lending market with isolated pools."

    def says(who: str, what: Attribute = a, **over: Any) -> str:
        return c.add(f"{about.replace(p, who)} {_capital(what.states.format(p=who, v=what.value(g)))}", who, **over)

    def silent(who: str, what: Attribute = a) -> str:
        return c.add(f"{about.replace(p, who)} {_capital(what.silent.format(p=who))}", who)

    if condition in ("direct", "reworded"):
        found = says(p)
        return {"query": (a.asks if condition == "direct" else a.reworded).format(p=p), "parts": [found]}
    if condition == "other_version_beside":
        says(f"{p} V2")
        return {"query": a.asks.format(p=f"{p} V3"), "parts": [says(f"{p} V3")]}
    if condition == "other_deployment_beside":
        says(f"{p} on Base")
        return {"query": a.asks.format(p=f"{p} on Arbitrum"), "parts": [says(f"{p} on Arbitrum")]}
    if condition == "near_miss":
        silent(p)
        return {"query": a.asks.format(p=p), "parts": [None]}
    if condition == "other_protocol":
        says(c.name())
        silent(p, b)
        return {"query": a.asks.format(p=p), "parts": [None]}
    if condition == "superseded_version":
        says(f"{p} V2")
        silent(f"{p} V3", b)
        return {"query": a.asks.format(p=f"{p} V3"), "parts": [None]}
    if condition == "other_deployment":
        says(f"{p} on Base")
        silent(f"{p} on Arbitrum", b)
        return {"query": a.asks.format(p=f"{p} on Arbitrum"), "parts": [None]}
    if condition == "not_yet_known":
        says(p, valid_from=FUTURE)
        silent(p, b)
        return {"query": a.asks.format(p=p), "parts": [None]}
    first, second = says(p), says(p, b) if condition == "two_parts" else (silent(p, b) and None)
    asks = b.asks.format(p=p)
    return {"query": f"{a.asks.format(p=p).removesuffix('?')}, and {asks[0].lower()}{asks[1:]}", "parts": [first, second]}


def make(seed: str) -> Json:
    """{documents, questions}. The same seed gives the same set. Only `documents`, `id`, `query` and `as_of` may reach the retriever."""
    g = Rng(f"retrieval-cases/1:{seed}")
    corpus, questions = _Corpus(g), list[Json]()
    for condition in (*ANSWERABLE, *UNANSWERABLE):
        for i, a in enumerate(ATTRIBUTES):
            other = ATTRIBUTES[(i + g.int(1, len(ATTRIBUTES) - 1)) % len(ATTRIBUTES)]
            made = _question(corpus, condition, a, other)
            questions.append({"family": f"{condition}/{a.name}", "condition": condition, "as_of": AS_OF, **made})
    questions = [{"id": f"q-{n:03d}", **q} for n, q in enumerate(g.shuffle(questions), 1)]
    return {"documents": g.shuffle(corpus.documents), "questions": questions}


def served(made: Json) -> Json:
    """What the retriever may see: no condition, no family and no expected passage."""
    return {"documents": made["documents"], "questions": [{k: q[k] for k in ("id", "query", "as_of")} for q in made["questions"]]}


def _supported(answer: Any) -> set[str]:
    return {p["id"] for p in answer["passages"] if p["supported"] is True}


def _judge(q: Json, answer: Any) -> str:
    """right, wrong, needless_refusal, or answered_without_basis. `right` needs the passage with the answer among the supported ones."""
    want = [p for p in q["parts"] if p is not None]
    if get(answer, "status") != "ok":
        return "right" if not want else "needless_refusal"
    given = _supported(answer)
    if not want:
        return "answered_without_basis"
    if None in q["parts"]:  # one part has an answer and the other has none: the result has to say so
        parts = answer.get("parts")
        lacking = is_list(parts) and any(p["status"] != "supported" for p in parts)
        return "answered_without_basis" if not lacking else "right" if set(want) <= given else "wrong"
    return "right" if set(want) <= given else "wrong"


def score(made: Json, answers: Mapping[str, Any]) -> Json:
    """`answers` maps a question to {status, passages: [{id, supported}], parts?}. A question without an answer is counted as missing."""
    rows = []
    for q in made["questions"]:
        answer = answers.get(q["id"])
        rows.append({"id": q["id"], "family": q["family"], "condition": q["condition"], "result": "missing" if answer is None else _judge(q, answer)})
    known = {q["id"]: q for q in made["questions"]}

    def rate(which: Sequence[str], good: str = "right") -> Json:
        mine = [r for r in rows if r["condition"] in which]
        n, bounds = sum(r["result"] == good for r in mine), wilson(sum(r["result"] == good for r in mine), len(mine))
        return {"questions": len(mine), good: n, "rate": decimals(n / len(mine), 4), "ci95": [decimals(x, 4) for x in bounds] if bounds else None}

    return seal(
        {
            "schema": "dsi.portfolio-retrieval/1",
            "set_digest": digest(made),
            "questions": len(known),
            "answered_rightly": rate(ANSWERABLE),
            "refused_rightly": rate(UNANSWERABLE),
            "by_condition": {
                c: {r: sum(x["result"] == r for x in rows if x["condition"] == c) for r in sorted({x["result"] for x in rows if x["condition"] == c})}
                for c in (*ANSWERABLE, *UNANSWERABLE)
            },
            "rows": rows,
        }
    )
