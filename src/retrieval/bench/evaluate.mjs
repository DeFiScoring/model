// Scores one retriever on a query set. Every arm gets the same queries, pools and filters.
import { digest, sha256 } from "../../lib/canonical.mjs";

const rate = (a, b) => (b ? Number((a / b).toFixed(4)) : null);
const at = (xs, p) => (xs.length ? Number([...xs].sort((a, b) => a - b)[Math.min(xs.length - 1, Math.floor(p * xs.length))].toFixed(2)) : null);

/**
 * recall: expected passages found in the top k, averaged over answerable queries, even when the retriever abstained.
 * answered_recall: the same, but an abstention counts as nothing found. This is what a user gets.
 * invalid_citations: returned citations that do not resolve to the returned text.
 */
export async function evaluate(retriever, { queries, revision, as_of, k = 5 }) {
  const rows = [], ms = [];
  let cited = 0, invalid = 0;
  for (const q of queries) {
    const t = performance.now(), r = await retriever.search({ query: q.query, revision, as_of, k });
    ms.push(performance.now() - t);
    const ids = r.status === "ok" ? r.passages.map((p) => p.id) : r.unsupported ?? [];
    for (const p of r.passages) { cited++; const x = retriever.resolve(p.source, { as_of }); if (!x.ok || x.text !== p.text || sha256(x.text) !== p.digest) invalid++; }
    const found = q.expected.filter((e) => ids.includes(e)).length, first = ids.findIndex((id) => q.expected.includes(id));
    rows.push({ id: q.id, kind: q.kind, answered: r.status === "ok", recall: q.expected.length ? found / q.expected.length : null, first_rank: first < 0 ? null : first + 1, top: ids[0] ?? null });
  }
  const score = (rs) => {
    const yes = rs.filter((r) => r.recall !== null), no = rs.filter((r) => r.recall === null), sum = (f) => yes.reduce((s, r) => s + f(r), 0);
    return {
      queries: rs.length, recall: rate(sum((r) => r.recall), yes.length), answered_recall: rate(sum((r) => (r.answered ? r.recall : 0)), yes.length), mrr: rate(sum((r) => (r.first_rank ? 1 / r.first_rank : 0)), yes.length),
      wrong_abstentions: yes.filter((r) => !r.answered).length, answerable: yes.length, correct_abstentions: no.filter((r) => !r.answered).length, unanswerable: no.length,
    };
  };
  const kinds = [...new Set(queries.map((q) => q.kind))];
  return { k, query_digest: digest(queries), ...score(rows), citations: cited, invalid_citations: invalid, latency_ms: { p50: at(ms, 0.5), p95: at(ms, 0.95) }, by_kind: Object.fromEntries(kinds.map((x) => [x, score(rows.filter((r) => r.kind === x))])), rows };
}
