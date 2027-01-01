"""Shared by the retrieval tests: pools, a stand-in embedder, and the driver of the legacy reference."""

from __future__ import annotations

import asyncio
import json
import subprocess
from collections.abc import Awaitable, Iterable
from typing import Any

from legacy import ROOT

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.knowledge.release.exclusion import exclusion_list
from dsi_intelligence.retrieval.bench.corpus import REVISION, chunk_of, document_of, memory_store
from dsi_intelligence.retrieval.pack import pack_context
from dsi_intelligence.retrieval.rank import build_index, words
from dsi_intelligence.retrieval.retriever import create_retriever
from dsi_intelligence.retrieval.vectors import build_vectors

NONE, AT = exclusion_list(version="none"), "2026-06-01T00:00:00Z"
USE = {"purpose": "engineering", "audience": "programme"}


def run[T](work: Awaitable[T]) -> T:
    async def go() -> T:
        return await work

    return asyncio.run(go())


def pool(docs: Iterable[dict[str, Any]], **o: Any) -> dict[str, Any]:
    return {"store": memory_store([document_of(d) for d in docs], **o), **USE}


def doc(name: str, text: str, **o: Any) -> dict[str, Any]:
    return {"id": f"doc.{name}", "title": name, "text": text, **o}


def ask(r: Any, query: str, **o: Any) -> dict[str, Any]:
    return run(r.search(**{"query": query, "as_of": AT, "revision": REVISION, **o}))


def ids(x: dict[str, Any]) -> list[str]:
    return [p["id"] for p in x["passages"]]


class Code:
    """A code port over fixed chunks."""

    def __init__(self, chunks: list[dict[str, Any]], revision: str = REVISION) -> None:
        self.revision, self._chunks = revision, chunks

    def chunks(self) -> list[dict[str, Any]]:
        return self._chunks


CONCEPTS = (("feed", "oracle", "price", "number"), ("stale", "outdated", "old"), ("bridge", "wrapped"), ("lease", "worker"))


class ConceptEmbedder:
    """Stands in for a learned model: words of one concept share a dimension. It knows nothing else."""

    name, model_digest, learned, query_prefix = "synthetic-concepts", "f" * 64, True, ""

    def __init__(self, version: str = "1", broken: bool = False) -> None:
        self.version, self.broken, self.dim = version, broken, len(CONCEPTS) + 1
        self.seen: list[str] = []

    async def embed(self, texts: list[str], *, signal: Any = None) -> list[list[float]]:
        self.seen += texts
        if self.broken:
            return [[float("nan")]]
        out = []
        for t in texts:
            w = set(words(t))
            out.append([*(float(any(c in w or words(c)[0] in w for c in cs)) for cs in CONCEPTS), 0.01])
        return out


class Reranker:
    def __init__(self, score: Any, name: str = "r", version: str = "1") -> None:
        self.name, self.version, self._score = name, version, score

    async def score(self, query: str, texts: list[str], *, signal: Any = None) -> Any:
        return self._score(query, texts)


# The same job for both implementations. The driver holds no rule of the port, only the calls and the stand-ins.
_DRIVER = """
import { readFileSync } from "node:fs";
const { root, jobs } = JSON.parse(readFileSync(0, "utf8"));
const load = (f) => import(`${root}/src/retrieval/${f}.mjs`);
const { buildIndex, words } = await load("rank"), { createRetriever } = await load("retriever"), { packContext } = await load("pack");
const { buildVectors } = await load("vectors"), { codePool } = await load("code-pool"), { chunkOf, documentOf, memoryStore, REVISION } = await load("bench/corpus");
const { exclusionList } = await import(`${root}/src/knowledge/release/exclusion.mjs`), { digest } = await import(`${root}/src/lib/canonical.mjs`);
const CONCEPTS = [["feed", "oracle", "price", "number"], ["stale", "outdated", "old"], ["bridge", "wrapped"], ["lease", "worker"]];
const embedder = { name: "synthetic-concepts", version: "1", model_digest: "f".repeat(64), dim: 5, learned: true, query_prefix: "", embed: async (texts) => texts.map((t) => {
  const w = new Set(words(t)); return Float64Array.from({ length: 5 }, (_, i) => (CONCEPTS[i] ? Number(CONCEPTS[i].some((c) => w.has(c) || w.has(words(c)[0]))) : 0.01)); }) };
const reranker = { name: "r", version: "1", score: async (_q, ts) => ts.map((t) => (t.length * 37) % 11 / 10) };
const DO = {
  index({ docs, queries, names, dim }) {
    const x = buildIndex(docs, { dim });
    return queries.map((q) => ({ arms: ["exact", "lexical", "hashed", "symbol"].map((a) => x[a](q)), each: docs.map((_, i) => [x.coverage(q, i), x.coverage(q, i, 0.5), x.about(q, i, 0.5), x.related(q, i), x.holds(names, i)]) }));
  },
  async search({ docs, code, exclude, hide, model, rerank, config, asks }) {
    const store = memoryStore(docs.map((d) => ({ ...documentOf(d), ...(d.extra ?? {}) })), hide), nodes = [], impact = { register: (a) => { nodes.push(a); }, isLive: () => true };
    const chunks = code.map((c) => ({ ...chunkOf(c), ...(c.symbols ? { symbols: c.symbols } : {}) })), documents = { store, purpose: "engineering", audience: "programme" };
    const o = { documents, code: { revision: REVISION, chunks: () => chunks }, exclusion: exclusionList({ version: "p", ids: exclude }), config, impact };
    if (model) Object.assign(o, { embedder, vectors: { documents: await buildVectors({ embedder, view: store.view({ use: "embedding" }) }), code: await buildVectors({ embedder, chunks, scope: { revision: REVISION } }) } });
    if (rerank) o.reranker = reranker;
    const r = createRetriever(o), out = [];
    for (const { withdraw, budget, ...a } of asks) {
      if (withdraw) store.withdraw(...withdraw);
      const x = await r.search(a);
      out.push({ x, digest: digest(x), pack: packContext({ query: a.query, result: x, budget_tokens: budget }), found: x.passages.map((p) => r.resolve(p.source, { as_of: a.as_of })) });
    }
    return { out, nodes, vectors: Object.values(o.vectors ?? {}).map((v) => [...v.entries].map(([k, e]) => [k, { ...e, vector: [...e.vector] }])) };
  },
  pool({ index, files, max_bytes }) {
    const p = codePool({ index, read: (paths) => new Map(paths.map((f) => [f, Buffer.from(files[f], "base64")])), max_bytes });
    return { chunks: p.chunks(), skipped: p.skipped, digest: p.index_digest, revision: p.revision };
  },
  async call({ file, name, args }) { return (await load(file))[name](...args); },
  async many({ file, name, each }) { const f = (await load(file))[name]; return each.map((x) => f(x)); },
  async forms({ queries, texts }) { const { answerForm } = await load("question"); return queries.map((q) => { const f = answerForm(q); return f && texts.map(f); }); },
};
const done = [];
for (const [name, job] of jobs) { try { done.push({ ok: (await DO[name](job)) ?? null }); } catch (e) { done.push({ error: e.code ?? String(e) }); } }
process.stdout.write(JSON.stringify(done));
"""


def legacy_jobs(jobs: list[tuple[str, dict[str, Any]]]) -> list[dict[str, Any]]:
    """[(job, arguments)] -> [{ok} or {error}], from the legacy reference."""
    r = subprocess.run(
        ["node", "--no-warnings", "--input-type=module", "-e", _DRIVER], input=json.dumps({"root": ROOT, "jobs": jobs}).encode(), capture_output=True, check=True,
    )
    return json.loads(r.stdout)


class _Nodes:
    """An impact map that only writes down what it is told."""

    def __init__(self) -> None:
        self.seen: list[dict[str, Any]] = []

    def register(self, **a: Any) -> None:
        self.seen.append(a)

    def is_live(self, _id: str) -> bool:
        return True


def index_job(*, docs: list[dict[str, Any]], queries: list[str], names: list[list[str]], dim: int) -> list[dict[str, Any]]:
    x = build_index(docs, dim=dim)
    return [
        {"arms": [getattr(x, a)(q) for a in ("exact", "lexical", "hashed", "symbol")],
         "each": [[x.coverage(q, i), x.coverage(q, i, 0.5), x.about(q, i, 0.5), x.related(q, i), x.holds(names, i)] for i in range(len(docs))]}
        for q in queries
    ]


def search_job(
    *, docs: list[dict[str, Any]], code: list[dict[str, Any]], exclude: list[str], hide: dict[str, list[str]], model: bool, rerank: bool, config: dict[str, Any],
    asks: list[dict[str, Any]],
) -> dict[str, Any]:
    async def go() -> dict[str, Any]:
        store = memory_store([{**document_of(d), **d.get("extra", {})} for d in docs], no_embedding=hide["noEmbedding"], other_audience=hide["otherAudience"])
        chunks, impact = [{**chunk_of(c), **({"symbols": c["symbols"]} if c.get("symbols") else {})} for c in code], _Nodes()
        o: dict[str, Any] = {"documents": {"store": store, **USE}, "code": Code(chunks), "exclusion": exclusion_list(version="p", ids=exclude), "config": config, "impact": impact}
        if model:
            e = ConceptEmbedder()
            o |= {"embedder": e, "vectors": {
                "documents": await build_vectors(embedder=e, view=store.view(use="embedding"), exclusion=o["exclusion"]),
                "code": await build_vectors(embedder=e, chunks=chunks, scope={"revision": REVISION}, exclusion=o["exclusion"]),
            }}
        if rerank:
            o["reranker"] = Reranker(lambda _q, ts: [(len(t.encode("utf-16-le")) // 2 * 37) % 11 / 10 for t in ts])
        r, out = create_retriever(**o), []
        for a in asks:
            a = dict(a)
            store.withdraw(*a.pop("withdraw", ()))
            budget = a.pop("budget")
            x = await r.search(**a)
            out.append({"x": x, "digest": digest(x), "pack": pack_context(query=a["query"], result=x, budget_tokens=budget),
                        "found": [r.resolve(p["source"], as_of=a["as_of"]) for p in x["passages"]]})
        return {"out": out, "nodes": impact.seen, "vectors": [[[k, e] for k, e in v["entries"].items()] for v in o.get("vectors", {}).values()]}

    return run(go())
