// Scores one retriever on a query set. Every arm gets the same queries, pools and filters.
import { digest, sha256 } from "../../lib/canonical.mjs";
import { packContext } from "../pack.mjs";

const rate = (a, b) => (b ? Number((a / b).toFixed(4)) : null);
const at = (xs, p) => (xs.length ? Number([...xs].sort((a, b) => a - b)[Math.min(xs.length - 1, Math.floor(p * xs.length))].toFixed(2)) : null);

/**
 * recall: expected passages found in the top k, averaged over answerable queries, even when the retriever abstained.
 * answered_recall: the same, but an abstention counts as nothing found. This is what a user gets.
 * precision: expected passages among the returned ones, averaged over the answered queries that have an answer. A copy of
 * an expected passage counts as that passage.
 * budget_recall: expected passages that fit into one context of budget_tokens. Every setting gets the same budget, so
 * returning more text is no advantage.
 * disputes: queries about a source conflict, and how many of them were answered with the conflict marked.
 * A query can set its own as_of and filters.
 * invalid_citations: returned citations that do not resolve to the returned text.
 */
export async function evaluate(retriever, { queries, revision, as_of, k = 5, budget_tokens = 600 }) {
  const rows = [], ms = [];
  let cited = 0, invalid = 0;
  for (const q of queries) {
    const at_time = q.as_of ?? as_of, t = performance.now(), r = await retriever.search({ query: q.query, revision, as_of: at_time, k, ...(q.filters ? { filters: q.filters } : {}) });
    ms.push(performance.now() - t);
    const ids = r.status === "ok" ? r.passages.map((p) => p.id) : r.unsupported ?? [], same = (p) => [p.id, ...(p.copies ?? []).map((c) => c.id)], hit = (p) => same(p).some((id) => q.expected.includes(id));
    const pack = r.status === "ok" ? packContext({ query: q.query, result: { trust: null, ...r }, budget_tokens }) : { ok: false }, packed = pack.ok ? pack.citations.map((c) => c.id) : [];
    for (const p of r.passages) { cited++; const x = retriever.resolve(p.source, { as_of: at_time }); if (!x.ok || x.text !== p.text || sha256(x.text) !== p.digest) invalid++; }
    const reached = new Set([...ids, ...r.passages.flatMap(same)]), found = q.expected.filter((e) => reached.has(e)).length, first = ids.findIndex((id) => q.expected.includes(id));
    rows.push({ id: q.id, kind: q.kind, answered: r.status === "ok", recall: q.expected.length ? found / q.expected.length : null, first_rank: first < 0 ? null : first + 1, top: ids[0] ?? null,
      precision: q.expected.length && r.status === "ok" ? r.passages.filter(hit).length / r.passages.length : null, packed: q.expected.length ? q.expected.filter((e) => packed.includes(e) || r.passages.some((p) => packed.includes(p.id) && same(p).includes(e))).length / q.expected.length : null,
      dispute: q.disputed || q.conflict ? r.status === "ok" && (q.disputed ? r.passages.some((p) => p.disputed) : r.possible_conflicts?.length > 0) : null,
    });
  }
  const score = (rs) => {
    const yes = rs.filter((r) => r.recall !== null), no = rs.filter((r) => r.recall === null), sum = (f) => yes.reduce((s, r) => s + f(r), 0);
    return {
      queries: rs.length, recall: rate(sum((r) => r.recall), yes.length), answered_recall: rate(sum((r) => (r.answered ? r.recall : 0)), yes.length), precision: rate(yes.reduce((s, r) => s + (r.precision ?? 0), 0), yes.filter((r) => r.precision !== null).length), budget_recall: rate(sum((r) => r.packed), yes.length), mrr: rate(sum((r) => (r.first_rank ? 1 / r.first_rank : 0)), yes.length),
      wrong_abstentions: yes.filter((r) => !r.answered).length, answerable: yes.length, correct_abstentions: no.filter((r) => !r.answered).length, unanswerable: no.length,
      abstention_accuracy: rate(rs.filter((r) => r.answered === (r.recall !== null)).length, rs.length), disputes_marked: rs.filter((r) => r.dispute === true).length, disputes: rs.filter((r) => r.dispute !== null).length,
    };
  };
  const kinds = [...new Set(queries.map((q) => q.kind))];
  return { k, budget_tokens, query_digest: digest(queries), ...score(rows), citations: cited, invalid_citations: invalid, latency_ms: { p50: at(ms, 0.5), p95: at(ms, 0.95) }, by_kind: Object.fromEntries(kinds.map((x) => [x, score(rows.filter((r) => r.kind === x))])), rows };
}
