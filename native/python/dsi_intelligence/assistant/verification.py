"""Bounded verification of cited financial and protocol assertions before release."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from ..core.canonical import u16len
from ..core.kit import injection_suspect
from ..core.times import utc_ms

MAX_EVIDENCE, MAX_PASSAGE, MAX_CLAUSES = 16, 16_000, 4
_SENTENCE = re.compile(r"\S[^\n]*?(?:[.!?](?=\s|$)|(?=\n|$))")
_DATE = r"\d{4}-\d{2}-\d{2}"
_IDENTIFIER = r"[A-Za-z0-9][A-Za-z0-9_-]*"
_QUALIFIED_CONTEXT = re.compile(r"\b(?:draft|unverified|unconfirmed|preliminary|alleged|rehearsal|dry run|testnet|unresolved)\b", re.I | re.ASCII)
_CHAIN = r"(?:eip155:[1-9]\d{0,14}|Ethereum|Base|Arbitrum|Optimism|Polygon)"
_CHAIN_IDS = {"ethereum": "eip155:1", "base": "eip155:8453", "arbitrum": "eip155:42161", "optimism": "eip155:10", "polygon": "eip155:137"}
_REQUEST_CHAIN = re.compile(rf"\bon ({_CHAIN})(?![\w:-])", re.I | re.ASCII)
_REQUEST_VERSION = re.compile(r"(?<![\w.])v[0-9]+(?:\.[0-9]+){0,2}(?!\w|\.[0-9])", re.I | re.ASCII)
_SUBJECT = (
    rf"(?P<entity>[A-Za-z][A-Za-z0-9_-]*(?: [A-Za-z][A-Za-z_-]*){{0,2}}?)"
    rf"(?: (?P<version>v\d+(?:\.\d+){{0,2}}))?(?: deployment (?P<deployment>{_IDENTIFIER}))?"
    rf"(?: on (?P<chain>{_CHAIN}))?(?: in scenario (?P<scenario>{_IDENTIFIER}))?"
)
_ACTOR = r"[A-Za-z][A-Za-z0-9_-]*(?: [A-Za-z][A-Za-z_-]*){0,2}"
_QUANTITY = r"(?P<value>-?\d{1,40}(?:\.\d{1,30})?) ?(?P<unit>basis points|bps|percent|%|USD(?:/token)?|EUR(?:/token)?|tokens?)"
_RELATIONS = {
    "audit_by": rf"(?:was|is) (?P<negative>not )?audited by (?P<value>{_ACTOR})",
    "council_member": rf"(?:names|(?P<negative>does not )name) (?P<value>{_ACTOR}) as a council member",
    "pauses": r"(?:can (?P<negative>not )?pause|cannot pause) (?P<value>new loans|deposits|withdrawals|swaps)",
    "fee": rf"(?:charges|(?P<negative>does not )charge) (?:a swap fee of )?{_QUANTITY}(?: on (?:every|each) swap)?",
    "price": rf"(?:reports|(?P<negative>does not )report) a price of {_QUANTITY}",
    "insurance_payout": rf"(?:paid|(?P<negative>did not )pay) {_QUANTITY} from the insurance fund",
    "collateral": rf"(?:has|(?P<negative>does not )have) collateral of {_QUANTITY}",
    "debt": rf"(?:has|(?P<negative>does not )have) debt of {_QUANTITY}",
    "oracle_provider": rf"(?:uses|(?P<negative>does not )use) (?P<value>{_ACTOR}) as its oracle provider",
}
_RULES = {k: re.compile(rf"(?:As of (?P<before>{_DATE}), )?{_SUBJECT} {v}(?: as of (?P<after>{_DATE}))?\.", re.I | re.ASCII)
          for k, v in _RELATIONS.items()}
_UNITS = {"basis points": "bps", "percent": "%", "token": "tokens"}


@dataclass(frozen=True, slots=True)
class Proposition:
    entity: str
    deployment: str | None
    version: str | None
    chain_id: str | None
    relation: str
    scenario: str | None
    value: str
    unit: str | None
    positive: bool
    effective_at: str | None

    @property
    def scope(self) -> tuple[str | None, ...]:
        return self.entity, self.deployment, self.version, self.chain_id, self.relation, self.scenario, self.effective_at


@dataclass(frozen=True, slots=True)
class CitationText:
    evidence_id: str
    text: str
    reviewed: bool
    conflicts: Sequence[str] = ()
    known_at: str | None = None
    historical: bool = False


@dataclass(frozen=True, slots=True)
class Span:
    evidence_id: str
    start_char: int
    end_char: int
    clause: int | None
    known_at: str | None


@dataclass(frozen=True, slots=True)
class Decision:
    outcome: Literal["supported", "contradicted", "insufficient_evidence"]
    reason: str
    propositions: tuple[Proposition, ...] = ()
    spans: tuple[Span, ...] = ()
    warnings: tuple[str, ...] = field(default=())


def decision_metadata(decision: Decision) -> dict[str, Any]:
    """Publish the evidence spans and reasons without releasing propositions from withheld claims."""
    data = asdict(decision)
    if decision.outcome != "supported":
        del data["propositions"]
    return data


def _chain_id(chain: str) -> str:
    return _CHAIN_IDS.get(chain.lower(), chain.lower())


def _proposition(text: str) -> Proposition | None:
    for relation, rule in _RULES.items():
        if m := rule.fullmatch(text):
            v = m.groupdict()
            day = v["before"] or v["after"]
            if (v["before"] and v["after"]) or (day and utc_ms(day + "T00:00:00Z") is None):
                return None
            unit = v.get("unit")
            if unit is not None:
                unit = _UNITS.get(unit.lower(), unit.lower())
            chain = _chain_id(v["chain"]) if v["chain"] else None
            version = v["version"].lower() if v["version"] else None
            return Proposition(v["entity"].lower(), v["deployment"], version, chain, relation,
                               v["scenario"], v["value"].lower(), unit, not (v["negative"] or "cannot pause" in text.lower()), day)
    return None


def _timely(p: Proposition, cutoff: int) -> bool:
    return p.effective_at is None or (utc_ms(p.effective_at + "T00:00:00Z") or 0) <= cutoff


def _span(citation: CitationText, start: int, end: int, *, clause: int | None = None) -> Span:
    return Span(citation.evidence_id, u16len(citation.text[:start]), u16len(citation.text[:end]), clause, citation.known_at)


def verify_claim(claim: Mapping[str, Any], evidence: Mapping[str, CitationText], *, as_of: str, question: str = "") -> Decision:
    """Check every complete clause against a single sentence of the cited evidence.

    Other admitted passages may expose a disagreement. Text alone never certifies a quantitative assertion.
    """
    text, quote, labels = claim["text"], claim["quote"], claim["evidence"]
    cutoff = utc_ms(as_of)
    if cutoff is None or len(text) > 400 or not 1 <= len(quote) <= 300 or not 1 <= len(labels) <= 4 or len(evidence) > MAX_EVIDENCE:
        return Decision("insufficient_evidence", "claim_verification_limit")
    if any(label not in evidence for label in labels):
        return Decision("insufficient_evidence", "unknown_evidence")
    clauses = list(_SENTENCE.finditer(text))
    if not 1 <= len(clauses) <= MAX_CLAUSES or any(c.end() - c.start() > 400 for c in clauses):
        return Decision("insufficient_evidence", "claim_verification_limit")
    parsed = [_proposition(c[0]) for c in clauses]
    if any(p is None for p in parsed):
        return Decision("insufficient_evidence", "unresolved_claim_clause")
    assertions = tuple(p for p in parsed if p is not None)
    if any(not _timely(p, cutoff) for p in assertions):
        return Decision("insufficient_evidence", "claim_after_as_of", assertions)
    chains = {_chain_id(c) for c in _REQUEST_CHAIN.findall(question)}
    versions = {v.lower() for v in _REQUEST_VERSION.findall(question)}
    if any((chains and p.chain_id not in chains) or (versions and p.version not in versions) for p in assertions):
        return Decision("insufficient_evidence", "claim_outside_requested_scope", assertions)
    if any(evidence[label].conflicts for label in labels):
        sources = {i for label in labels for i in [label, *evidence[label].conflicts]}
        return Decision("insufficient_evidence", "sources_disagree", assertions,
                        tuple(_span(e, 0, len(e.text)) for label, e in evidence.items() if label in sources and len(e.text) <= MAX_PASSAGE),
                        ("sources_disagree",))
    if any(p.unit is not None for p in assertions):
        return Decision("insufficient_evidence", "calculation_field_required", assertions)
    accepted, quote_seen, bound = [], False, set()
    missing: tuple[str, list[Span]] | None = None
    for clause, assertion in enumerate(assertions):
        supporting, opposed, qualified = [], [], []
        conflicting_provider = False
        for label, source in evidence.items():
            known = utc_ms(source.known_at) if source.known_at is not None else cutoff
            if not source.reviewed or known is None or known > cutoff or len(source.text) > MAX_PASSAGE or injection_suspect(source.text):
                continue
            qualified_source = (source.historical and assertion.effective_at is None) or _QUALIFIED_CONTEXT.search(source.text) is not None
            for sentence in _SENTENCE.finditer(source.text):
                statement = _proposition(sentence[0]) if len(sentence[0]) <= 400 else None
                if statement is None or statement.scope != assertion.scope or statement.unit != assertion.unit:
                    continue
                if statement.value != assertion.value:
                    # The grammar says "its oracle provider". Multiple auditors or council members can all be valid.
                    if assertion.relation == "oracle_provider" and statement.positive and assertion.positive and not qualified_source:
                        conflicting_provider = True
                        opposed.append(_span(source, *sentence.span(), clause=clause))
                    continue
                if qualified_source:
                    if label in labels:
                        qualified.append(_span(source, *sentence.span(), clause=clause))
                elif statement.positive != assertion.positive:
                    opposed.append(_span(source, *sentence.span(), clause=clause))
                elif label in labels:
                    supporting.append(_span(source, *sentence.span(), clause=clause))
                    bound.add(label)
                    quote_seen |= quote in sentence[0]
        if opposed:
            if supporting:
                return Decision("insufficient_evidence", "sources_disagree", assertions, tuple([*supporting, *opposed]), ("sources_disagree",))
            reason = "conflicting_oracle_provider" if conflicting_provider else "opposite_polarity"
            return Decision("contradicted", reason, assertions, tuple(opposed))
        if not supporting and missing is None:
            missing = ("claim_context_qualified" if qualified else "claim_clause_not_cited", qualified)
        accepted.extend(supporting)
    if missing is not None:
        reason, qualified = missing
        return Decision("insufficient_evidence", reason, assertions, tuple([*accepted, *qualified]), ("qualified_source",) if qualified else ())
    if not quote_seen:
        return Decision("insufficient_evidence", "quote_does_not_bind_claim", assertions, tuple(accepted))
    if set(labels) != bound:
        return Decision("insufficient_evidence", "citation_does_not_bind_claim", assertions, tuple(accepted))
    return Decision("supported", "cited_clauses_verified", assertions, tuple(dict.fromkeys(accepted)))
