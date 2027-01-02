"""`dsi-intelligence retrieval`. Runs the synthetic comparisons. Searching itself is done by the assistant.

The bench is imported only when one of these actions runs, because every other command loads this file too.
"""

from __future__ import annotations

import platform
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ..core.canonical import digest, loads, pretty
from ..core.errors import EXIT, fail
from ..core.kit import is_digest, is_int, trim
from ..core.options import parse
from .retriever import create_retriever
from .vectors import build_vectors, finite_number

NAME = "retrieval"
SUMMARY = (
    "Compare retrieval arms on the synthetic development set: retrieval bench [--models FILE.json] [--metrics] [--rows] | "
    "retrieval scenarios [--metrics] [--rows] | retrieval independent [--metrics] [--rows] | retrieval support [--rows] | retrieval scale [--passages N]. "
    "Use --independent-support with bench, scenarios or independent to measure the current assistant support policy."
)

_ARMS = {
    "exact": ["exact"], "lexical": ["lexical"], "hashed": ["hashed"], "exact+lexical": ["exact", "lexical"],
    "exact+lexical+hashed": ["exact", "lexical", "hashed"],
}
#: Every setting gets the same passages, filters, number of results and tokens.
_SETTINGS = {
    "lexical": ["lexical"], "exact+lexical": ["exact", "lexical"], "+symbol": ["exact", "lexical", "symbol"], "+entity": ["exact", "lexical", "entity"],
    "+symbol+entity": ["exact", "lexical", "symbol", "entity"], "all with hashed": ["exact", "lexical", "hashed", "symbol", "entity"],
}


async def _measure(options: Mapping[str, Any], cases: Mapping[str, Any], rows: bool, *, independent_support: bool, warm: bool = True) -> dict[str, Any]:
    """The first pass warms the process. The cache is off, so the second pass is measured without it."""
    from .bench.scoring import evaluate

    config = {**options["config"], "cache_size": 0}
    if independent_support:
        config["independent_support"] = True
    r = create_retriever(**{**options, "config": config})
    if warm:
        await evaluate(r, **cases)
    out = await evaluate(r, **cases)
    if independent_support:
        out["support_policy"] = "independent"
    if not rows:
        del out["rows"]
    return out


async def _scenarios(rows: bool, metrics: bool, independent_support: bool) -> dict[str, Any]:
    from .bench.corpus import REVISION
    from .bench.scenarios import SCENARIOS, scenario_pools

    pools, cases = scenario_pools(), {"queries": SCENARIOS["queries"], "revision": REVISION, "metrics": metrics}
    settings = {
        label: await _measure({**pools, "config": {"arms": arms}}, cases, rows, independent_support=independent_support)
        for label, arms in _SETTINGS.items()
    }
    return {"schema": "dsi.retrieval-scenario-bench.v1", "dataset": digest(SCENARIOS), "settings": settings}


async def _independent(rows: bool, metrics: bool, independent_support: bool) -> dict[str, Any]:
    """Both halves of the independent set. Neither is a holdout any more, see the file."""
    from .bench.corpus import REVISION
    from .bench.independent import INDEPENDENT, independent_pools

    halves: dict[str, Any] = {}
    for half in ("tuned_on", "scored_once"):
        cases = {"queries": INDEPENDENT[half], "revision": REVISION, "metrics": metrics}
        halves[half] = {
            label: await _measure({**independent_pools(), "config": {"arms": (_ARMS | _SETTINGS)[label]}}, cases, rows, independent_support=independent_support)
            for label in ("lexical", "exact+lexical", "exact+lexical+hashed", "+symbol")
        }
    return {"schema": "dsi.retrieval-independent-bench.v1", "dataset": digest(INDEPENDENT), "halves": halves}


#: The same questions, passages, time and k for each. The last two use the rules of demands.py.
_SUPPORT = {
    "lexical": {"arms": ["lexical"]}, "default": {}, "+hashed": {"arms": ["exact", "lexical", "hashed"]}, "demands": {"demands": True},
    "demands+hashed": {"demands": True, "arms": ["exact", "lexical", "hashed"]},
}


async def _support(rows: bool) -> dict[str, Any]:
    """How well each setting knows that nothing answers a question. See ABSTENTION.md."""
    from ..knowledge.release.exclusion import exclusion_list
    from .bench.corpus import REVISION, load_cases, pools_of
    from .bench.support import SETS, evaluate_support, gate_problems

    sets: dict[str, Any] = {}
    for name, file in SETS.items():
        cases, sets[name] = load_cases(file), {}
        for label, config in _SUPPORT.items():
            r = create_retriever(**pools_of(cases, exclusion_list(version="support")), config={**config, "cache_size": 0})
            out = await evaluate_support(r, questions=cases["questions"], revision=REVISION, as_of="2026-03-01T00:00:00Z")
            if not rows:
                del out["rows"]
            sets[name][label] = {**out, "misses": gate_problems(out)}
    return {"schema": "dsi.retrieval-support-bench.v1", "sets": sets}


def _whole_number(text: str) -> int | None:
    """An option value as a number. 2000, 2e3 and 2000.0 are the same."""
    try:
        x = float(trim(text)) if text.isascii() and "_" not in text else None
    except ValueError:
        return None
    return int(x) if x is not None and x.is_integer() else None


async def _scale(passages: str | None) -> dict[str, Any]:
    from .bench.scale import measure_scale

    n = 2000 if passages is None else _whole_number(passages)
    if n is None or not 10 <= n <= 50_000:
        fail("usage", "invalid_arguments", "passages")
    sizes = [await measure_scale(passages=n), await measure_scale(passages=n * 2)]
    return {"schema": "dsi.retrieval-scale.v1", "python": platform.python_version(), "sizes": sizes}


def _read_models(file: str | None) -> dict[str, Any]:
    """FILE.json: {embedder?: {url, name, version, digest, dim, query_prefix?, min_similarity}, reranker?: {url, name, version, digest, min_rerank}}."""
    if file is None:
        return {}
    try:
        models = loads(Path(file).read_bytes())
    except (OSError, ValueError):
        fail("usage", "input_unreadable")

    def well_formed(x: Any, limit: str) -> bool:
        return (
            isinstance(x, dict) and all(isinstance(x.get(k), str) for k in ("url", "name", "version")) and is_digest(x.get("digest"))
            and finite_number(x.get(limit))
        )

    limits = {"embedder": "min_similarity", "reranker": "min_rerank"}
    given = {k: models[k] for k in limits if models.get(k) is not None} if isinstance(models, dict) else {}
    if not given or not all(well_formed(x, limits[k]) for k, x in given.items()) or ("embedder" in given and not is_int(given["embedder"].get("dim"), 1)):
        fail("usage", "invalid_arguments", "models file")
    return given


async def _model_arms(models: Mapping[str, Any], pools: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    from .bench.corpus import REVISION
    from .bench.local_models import local_embedder, local_reranker

    arms: dict[str, dict[str, Any]] = {}
    by_words = ["exact", "lexical"]
    learned: dict[str, Any] = {}
    if e := models.get("embedder"):
        embedder, documents = local_embedder(e["url"], e, query_prefix=e.get("query_prefix")), pools["documents"]
        view = documents["store"].view(use="embedding", purpose=documents["purpose"], audience=documents["audience"])
        learned = {"embedder": embedder, "vectors": {
            "documents": await build_vectors(embedder=embedder, view=view, exclusion=pools["exclusion"]),
            "code": await build_vectors(embedder=embedder, chunks=pools["code"].chunks(), scope={"revision": REVISION}, exclusion=pools["exclusion"]),
        }}
        arms["learned"] = {**learned, "config": {"arms": [*by_words, "learned"], "min_similarity": e["min_similarity"]}}
    if r := models.get("reranker"):
        reranker = local_reranker(r["url"], r)
        arms["reranked"] = {"reranker": reranker, "config": {"arms": by_words, "min_rerank": r["min_rerank"]}}
        if learned:
            arms["learned+reranked"] = {**learned, "reranker": reranker, "config": {"arms": [*by_words, "learned"], "min_rerank": r["min_rerank"]}}
    return arms


async def _bench(models_file: str | None, rows: bool, metrics: bool, independent_support: bool) -> dict[str, Any]:
    from .bench.corpus import DEV, REVISION, dev_pools

    pools, models = dev_pools(), _read_models(models_file)
    cases = {"queries": DEV["queries"], "revision": REVISION, "as_of": DEV["as_of"], "metrics": metrics}
    arms = {label: await _measure({**pools, "config": {"arms": list_}}, cases, rows, independent_support=independent_support) for label, list_ in _ARMS.items()}
    # A model is slow and already loaded, so one pass is enough.
    for label, options in (await _model_arms(models, pools)).items():
        arms[label] = await _measure({**pools, **options}, cases, rows, independent_support=independent_support, warm=False)
    not_run = {"website": "the import gate does not allow the website file"}
    for label, model in (("learned", "embedder"), ("reranked", "reranker")):
        if model not in models:
            not_run[label] = "pass --models FILE.json"
    pins = {k: {f: models[k][f] for f in ("name", "version", "digest")} if k in models else None for k in ("embedder", "reranker")}
    return {"schema": "dsi.retrieval-bench.v1", "dataset": digest(DEV), "arms": arms, "models": pins, "not_run": not_run}


async def run(argv: Sequence[str], io: Any) -> int:
    values, actions = parse(argv, {"models": "text", "rows": "flag", "metrics": "flag", "independent-support": "flag", "passages": "text"}, positionals=True)
    models, rows, passages = values.get("models"), values.get("rows", False), values.get("passages")
    metrics = values.get("metrics", False)
    independent_support = values.get("independent-support", False)
    match actions:
        case ["scenarios"] if models is None and passages is None:
            out = await _scenarios(rows, metrics, independent_support)
        case ["independent"] if models is None and passages is None:
            out = await _independent(rows, metrics, independent_support)
        case ["support"] if models is None and passages is None and not (metrics or independent_support):
            out = await _support(rows)
        case ["calibrate"] if models is None and passages is None and not (metrics or independent_support):
            from .bench.support import calibrate

            out = await calibrate()
            if not rows:
                del out["curves"]
        case ["scale"] if models is None and not rows and not (metrics or independent_support):
            out = await _scale(passages)
        case ["bench"] if passages is None:
            out = await _bench(models, rows, metrics, independent_support)
        case _:
            fail("usage", "unknown_action", "bench, scenarios, independent or scale")  # the exact words of the reference; the usage line has `support`
    io.out(pretty(out))
    return EXIT["ok"]
