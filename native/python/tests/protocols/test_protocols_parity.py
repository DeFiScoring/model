"""The port against the legacy reference on random graphs, dossiers and records."""

from __future__ import annotations

import json
import random
from copy import deepcopy
from typing import Any

from knowledge.damage import damaged
from knowledge.knowledge_support import node
from legacy import needs_legacy
from protocols.protocols_support import (
    ENTITIES,
    KEY,
    PASSAGES,
    REAL,
    code,
    day,
    entity,
    passage,
    says,
)

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.knowledge.release._values import parse_json
from dsi_intelligence.protocols.asof import as_of, compare_views, dependencies, incidents, shared_upstreams
from dsi_intelligence.protocols.dossier import check_dossier
from dsi_intelligence.protocols.graph import PREDICATES, check_graph
from dsi_intelligence.protocols.graph_build import build_graph
from dsi_intelligence.protocols.graph_synthetic import scaled_graph, synthetic_graph
from dsi_intelligence.protocols.graph_view import (
    as_of_graph,
    audit_scope,
    dependencies_of,
    dependents_of,
    find_entities,
    graph_entities,
    incident_history,
    invalidated,
    parts_of,
    shared_dependencies,
    support_for,
    timeline_of,
)
from dsi_intelligence.protocols.registry import create_registry
from dsi_intelligence.protocols.synthetic import synthetic_aave_v3_core

pytestmark = needs_legacy
QUERIES = ["Who governs Example Lend V3?", "the Lend Pool and xUSD", "EXAMPLE swap v1, base; Ethereum", "Feed A feed b \u212a", "nothing", "", "Pr\u0131ce oracle one"]


def attempt(run: Any) -> Any:
    try:
        return run()
    except DsiError as e:
        return {"refused": e.code}


def test_the_synthetic_data_is_the_same() -> None:
    script = """
        const g = await load("src/domain/protocols/graph-synthetic"), d = await load("src/domain/protocols/synthetic");
        out([g.syntheticGraph(), g.syntheticGraph("-x"), g.scaledGraph(3), d.syntheticAaveV3Core()]);
    """
    assert node(script, None) == [synthetic_graph(), synthetic_graph("-x"), scaled_graph(3), synthetic_aave_v3_core()]


def _is_wrapped(x: Any, field: str, items: str) -> bool:
    return any(isinstance(y, dict) and isinstance(y.get(field), list) for y in (x.get(items) if isinstance(x.get(items), list) else ()))


def test_damaged_graphs_and_dossiers_are_refused_alike() -> None:
    cases = damaged(synthetic_graph(), 1200, 1)
    theirs = node("const { checkGraph } = await load('src/domain/protocols/graph'); out(given.map((x) => code(() => checkGraph(x))));", [x for _, x in cases])
    assert theirs.count(None) > 40
    for (name, x), want in zip(cases, theirs, strict=True):
        got = code(lambda x=x: check_graph(parse_json(json.dumps(x))))
        # A list with one name or digest inside passes the legacy, because its regular expressions turn it into text.
        coerced = want is None and "wrap" in name and any(_is_wrapped(x, f, i) for f, i in (("predicate", "relations"), ("network", "entities"), ("digest", "sources")))
        assert got == want or (got == "graph_malformed" and (coerced or want == "TypeError")), name
    cases = damaged(synthetic_aave_v3_core(), 1200, 1)
    script = "const { checkDossier } = await load('src/domain/protocols/dossier'); out(given.map((x) => code(() => checkDossier(x))));"
    theirs = node(script, [x for _, x in cases])
    assert theirs.count(None) > 40
    for (name, x), want in zip(cases, theirs, strict=True):
        got = code(lambda x=x: check_dossier(parse_json(json.dumps(x))))
        coerced = want is None and "wrap" in name and (
            isinstance(x.get("network"), list) or any(_is_wrapped(x, f, i) for f, i in (("predicate", "claims"), ("network", "entities"), ("digest", "sources"))))
        assert got == want or (got == "dossier_malformed" and (coerced or want == "TypeError")), name


def random_graph(r: random.Random) -> dict[str, Any]:
    """A valid graph: the synthetic one with other dates, copies, evidence and additional relations."""
    g = synthetic_graph()
    for _ in range(40):
        x = deepcopy(g)
        rel, src = r.choice(x["relations"]), r.choice(x["sources"])
        kind = r.randrange(9)
        if kind == 0:
            src["digest"] = r.choice(x["sources"])["digest"]
        elif kind == 1:
            src["upstream_group"] = r.choice(x["sources"])["upstream_group"]
        elif kind == 2:
            rel["known_at"] = day(r.randint(1, 28))
        elif kind == 3:
            rel["effective"] = {"from": day(r.randint(1, 14)), "to": r.choice([None, day(r.randint(15, 28))])}
        elif kind == 4:
            rel["review_expires_at"] = day(r.randint(10, 28))
        elif kind == 5:
            rel["evidence_status"] = r.choice(["documented", "observed", "reported", "unverified"])
        elif kind == 6:
            rel["sources"] = [{"source_id": s["id"], "locator": "x"} for s in r.sample(x["sources"], r.randint(1, 3))]
        elif kind == 7:
            x["relations"].append({**deepcopy(rel), "id": f"r-new-{len(x['relations'])}", "object": r.choice(x["relations"])["object"]})
        else:
            x["relations"].append({**deepcopy(rel), "id": f"r-new-{len(x['relations'])}", "replaces": rel["id"], "withdraws": r.random() < 0.5, "known_at": day(r.randint(10, 28))})
        if code(lambda x=x: check_graph(x)) is None:
            g = x
    return g


def _graph_answers(g: dict[str, Any], o: dict[str, Any]) -> Any:
    lists = {"withdrawn": o["withdrawn"]}
    v = as_of_graph(g, at=o["at"], known_at=o["known"], **lists, hidden=o["hidden"])
    ids = [e["id"] for e in g["entities"]]
    port = graph_entities(g, withdrawn=lambda: o["withdrawn"])
    available = None if o["available"] is None else set(o["available"])
    return [
        {**v, "entities": list(v["entities"].values()), "from": list(map(list, v["from"].items())), "to": list(map(list, v["to"].items()))},
        [[dependencies_of(v, i), dependents_of(v, i), parts_of(v, i), audit_scope(v, i), incident_history(v, i)] for i in ids],
        [find_entities(v, e["label"]) for e in g["entities"]], [support_for(v, **c) for c in o["claims"]], [shared_dependencies(v, w) for w in o["wanted"]],
        [timeline_of(g, subject=c["subject"], predicate=c["predicate"], known_at=o["known"], **lists) for c in o["claims"]],
        invalidated(g, **lists, cause="notice", at=o["at"]), [port.match(q, o["at"], available) for q in QUERIES], [port.records(i, o["at"], available) for i in ids],
        port.state(),
    ]


_GRAPH_JS = """
const V = await load("src/domain/protocols/graph-view");
out(given.jobs.map(([g, o]) => {
  const { withdrawn, hidden } = o, v = V.asOfGraph(g, { at: o.at, known_at: o.known }, { withdrawn, hidden }), ids = g.entities.map((e) => e.id), port = V.graphEntities(g, { withdrawn: () => withdrawn }), available = o.available === null ? undefined : new Set(o.available);
  return [{ ...v, entities: [...v.entities.values()], from: [...v.from], to: [...v.to] }, ids.map((i) => [V.dependenciesOf(v, i), V.dependentsOf(v, i), V.partsOf(v, i), V.auditScope(v, i), V.incidentHistory(v, i)]),
    g.entities.map((e) => V.findEntities(v, e.label)), o.claims.map((c) => V.supportFor(v, c)), o.wanted.map((w) => V.sharedDependencies(v, w)), o.claims.map((c) => V.timelineOf(g, { ...c, known_at: o.known }, { withdrawn })),
    V.invalidated(g, { withdrawn, cause: "notice", at: o.at }), given.queries.map((q) => port.match(q, o.at, available)), ids.map((i) => port.records(i, o.at, available)), port.state()];
}));
"""


def test_every_question_to_a_random_graph_has_the_same_answer() -> None:
    r, jobs = random.Random(3), []
    for _ in range(60):
        g = random_graph(r)
        names = [x for s in g["sources"] for x in (s["id"], s["record_id"])]
        ids = [e["id"] for e in g["entities"]]
        picked = [r.choice(g["relations"]) for _ in range(6)]
        jobs.append((g, {
            "at": day(r.randint(1, 28)), "known": day(r.randint(3, 28)), "withdrawn": r.sample(names, r.randint(0, 3)),
            "hidden": r.sample([s["record_id"] for s in g["sources"]], r.randint(0, 2)),
            "available": r.choice([None, r.sample([s["record_id"] for s in g["sources"]], 6)]),
            "claims": [{k: x[k] for k in ("subject", "predicate", "object")} for x in picked], "wanted": [r.sample(ids, n) for n in (0, 1, 2, 2, 3)],
        }))
    theirs = node(_GRAPH_JS, {"jobs": jobs, "queries": QUERIES})
    for i, ((g, o), want) in enumerate(zip(jobs, theirs, strict=True)):
        got = _graph_answers(g, o)
        for part, (a, b) in enumerate(zip(got, want, strict=True)):
            assert a == b, (i, part)


def random_dossier(r: random.Random) -> dict[str, Any]:
    d = synthetic_aave_v3_core()
    for _ in range(40):
        x = deepcopy(d)
        c, s, kind = r.choice(x["claims"]), r.choice(x["sources"]), r.randrange(8)
        copy = {**deepcopy(c), "id": f"claim.new-{len(x['claims'])}"}
        if kind == 0:
            s["digest"] = r.choice(x["sources"])["digest"]
        elif kind == 1:
            s["upstream_group"] = r.choice(x["sources"])["upstream_group"]
        elif kind == 2:
            c["effective"] = {"from_block": r.randint(50, 200), "to_block": r.choice([None, 250, 300])}
        elif kind == 3:
            c["evidence_class"] = r.choice(["observation", "deterministic_calculation", "expert_judgment", "hypothesis"])
        elif kind == 4:
            premises = [y["id"] for y in r.sample(x["claims"], r.randint(1, 3))]
            x["claims"].append({**copy, "derived_from": premises, "evidence_class": "expert_judgment", "known_at": day(20), "source_ids": r.choice([[], c["source_ids"]])})
        elif kind == 5:
            x["claims"].append({**copy, "object": r.choice(x["claims"])["object"]})
        elif kind == 6:
            x["claims"].append({**copy, "replaces": c["id"], "withdraws": r.random() < 0.5, "known_at": day(r.randint(10, 28))})
        else:
            c["derived_from"] = [*c["derived_from"], r.choice(x["claims"])["id"]]
        if code(lambda x=x: check_dossier(x)) is None:
            d = x
    return d


def _dossier_answers(d: dict[str, Any], o: dict[str, Any]) -> Any:
    at = {"block": o["block"], "known_at": o["known"]}
    lost = {"cause": "x", "effective_at": o["known"], "known_at": o["known"]}
    v, r = as_of(d, **at, withdrawn=o["withdrawn"]), create_registry([d])
    return [
        v, [[dependencies(v, e["id"]), shared_upstreams(v, e["id"]), r.deployment(KEY, e["id"], **at, withdrawn=o["withdrawn"])] for e in d["entities"]],
        incidents(v), compare_views(as_of(d, **at), v), [r.find_by_label(x, **at, withdrawn=o["withdrawn"]) for x in ("POOL", "Wrapped ether", "x")],
        r.view(KEY, **at, withdrawn=o["withdrawn"]), r.invalidate(source_ids=o["withdrawn"], **lost), r.invalidate(record_ids=o["withdrawn"], claim_ids=o["claims"], **lost),
    ]


_DOSSIER_JS = """
const A = await load("src/domain/protocols/asof"), { createRegistry } = await load("src/domain/protocols/registry");
out(given.jobs.map(([d, o]) => {
  const at = { block: o.block, known_at: o.known }, w = { withdrawn: o.withdrawn }, v = A.asOf(d, at, w), r = createRegistry([d]), lost = { cause: "x", effective_at: o.known, known_at: o.known };
  return [v, d.entities.map((e) => [A.dependencies(v, e.id), A.sharedUpstreams(v, e.id), r.deployment(given.key, e.id, at, w)]), A.incidents(v), A.compareViews(A.asOf(d, at), v),
    ["POOL", "Wrapped ether", "x"].map((x) => r.findByLabel(x, at, w)), r.view(given.key, at, w), r.invalidate({ source_ids: o.withdrawn, ...lost }), r.invalidate({ record_ids: o.withdrawn, claim_ids: o.claims, ...lost })];
}));
"""


def test_every_question_to_a_random_dossier_has_the_same_answer() -> None:
    r, jobs = random.Random(4), []
    for _ in range(120):
        d = random_dossier(r)
        names = [x for s in d["sources"] for x in (s["id"], s["record_id"])]
        jobs.append((d, {
            "block": r.choice([50, 100, 150, 200, 250, 300, 400]), "known": day(r.randint(2, 28)), "withdrawn": r.sample(names, r.randint(0, 3)),
            "claims": [c["id"] for c in r.sample(d["claims"], 2)],
        }))
    theirs = node(_DOSSIER_JS, {"jobs": jobs, "key": KEY})
    circular = 0
    for i, ((d, o), want) in enumerate(zip(jobs, theirs, strict=True)):
        got = _dossier_answers(d, o)
        circular += any(x["reason"] == "circular" for x in got[0]["excluded"])
        for part, (a, b) in enumerate(zip(got, want, strict=True)):
            assert a == b, (i, part)
    assert circular > 3, "the dossiers have to reach claims in a circle"


def _build_input(r: random.Random, prefix: str = "doc.") -> dict[str, Any]:
    texts = ["\U0001f600 Alpha V1 is the first\n version of Alpha.", f"At {REAL.upper()} lies \u0130 Alpha V1.", f"Hash {REAL}cd and x{REAL}.", "The registry lists Alpha V1."]
    passages = [passage(f"{prefix}{i}", r.choice(texts)) for i in range(5)]
    for p in passages:
        p["source_state"] = r.choice(["verified"] * 12 + ["proposed", "superseded"])
        if r.random() < 0.5:
            p["lineage"] = [p["citation"]["source_id"], r.choice(passages)["citation"]["source_id"]]
        if r.random() < 0.03:
            p["supersedes"] = [r.choice(passages)["id"]]
    quotes = ["Alpha V1 is the first\n version", "first version of Alpha", "lists Alpha V1.", "Alpha V1", "lies \u0130 Alpha V1."]
    assertions = []
    for i in range(r.randint(1, 3)):
        p = r.choice(passages)
        good = p["text"][r.randint(0, 3) :] if r.random() < 0.9 else r.choice(quotes)
        assertions.append(says(id=f"r-{i}", support=[{"record_id": p["id"], "quote": good}], evidence_status=r.choice(["documented", "observed"])))
    c = entity("c", "contract", "C", network="eip155:1", address=r.choice([*[{"unknown": "not looked up"}] * 2, {"value": REAL, "source_id": r.choice(passages)["id"]}]))
    return {"graph_id": "graph.alpha", "passages": passages, "entities": [*ENTITIES, c], "assertions": assertions}


_BUILD_JS = """
const { buildGraph } = await load("src/domain/protocols/graph-build");
out(given.map((x) => { try { return buildGraph(x); } catch (e) { return { refused: e.code ?? e.name }; } }));
"""


def test_graphs_from_records_are_the_same_with_and_without_an_earlier_graph() -> None:
    r = random.Random(5)
    first = [_build_input(r) for _ in range(300)]
    made = [build_graph(**x) for x in first]
    assert made == node(_BUILD_JS, first)
    graphs = [(x, m["graph"]) for x, m in zip(first, made, strict=True) if m["graph"]]
    assert len(graphs) > 20 and any(m["problems"] for m in made)
    second = []
    for x, g in graphs:
        y = _build_input(r, r.choice(["doc.", "doc.new-"]))
        both = {p["id"]: p for p in (*y["passages"], *r.sample(x["passages"], r.randint(0, 5)))}
        second.append({**y, "passages": list(both.values()), "previous": g, "entities": r.choice([[], y["entities"]]), "assertions": [{**a, "id": f"{a['id']}{r.choice(['', '-b'])}"} for a in y["assertions"]]})
    again = [build_graph(**x) for x in second]
    assert again == node(_BUILD_JS, second) and any(m["graph"] for m in again) and any(m["weakened"] for m in again)


def test_damaged_assertions_and_entities_give_the_same_problems() -> None:
    good = {"entities": [*ENTITIES, entity("c", "contract", "C", network="eip155:1", address={"value": REAL, "source_id": "doc.a"})], "assertions": [says(), says(id="r-two")]}
    passages = [*PASSAGES, passage("doc.a", f"At {REAL}.")]
    cases = [(n, x) for n, x in damaged(good, 1200, 6) if isinstance(x.get("entities"), list) and isinstance(x.get("assertions"), list)]
    inputs = [{"graph_id": "graph.alpha", "passages": passages, **{k: x[k] for k in ("entities", "assertions")}} for _, x in cases]
    odd = []
    for (name, _), x, want in zip(cases, inputs, node(_BUILD_JS, inputs), strict=True):
        got = attempt(lambda x=x: build_graph(**{k: parse_json(json.dumps(v)) for k, v in x.items()}))
        if got == want:
            continue
        # The one difference allowed: this port refuses where the legacy stops with a TypeError or turns a value into text.
        assert got["graph"] is None and got["problems"], (name, got, want)
        both = "refused" not in want and want["graph"] is None
        assert "wrap" in name if want.get("graph") else "refused" in want or both, (name, got, want)
        odd.append(name)
    assert len(odd) < len(cases) / 10, odd


def test_digests_of_the_rules_are_the_same() -> None:
    script = "const { PREDICATES } = await load('src/domain/protocols/graph'), { digest } = await load('src/lib/canonical'); out(digest(PREDICATES));"
    assert node(script, None) == digest(PREDICATES)
