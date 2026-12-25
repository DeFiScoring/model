// The stable interface of retrieval for other modules (Session 04 uses it for `dsi ask`).
//
//   search({ query, revision?, release?, as_of, k?, filters?, signal? }) -> result
//   resolve(source, { as_of }) -> { ok: true, id, digest, text, state } | { ok: false, code }
//
// Within v1, fields are only added. A consumer ignores the fields that it does not know, and it treats every status
// other than "ok" as an abstention.
import { problems } from "../contracts/index.mjs";
import { sha256 } from "../lib/canonical.mjs";

export const RETRIEVAL_INTERFACE = "dsi.retrieval.v1";
const isObj = (x) => x !== null && typeof x === "object" && !Array.isArray(x), text = (x) => typeof x === "string";

/** What is wrong with a result, as a list. An empty list means that the result keeps the interface. */
export function resultProblems(r) {
  const out = [], need = (ok, what) => { if (!ok) out.push(what); };
  if (!isObj(r)) return ["result"];
  need(["ok", "refused"].includes(r.status), "status");
  need(r.revision === null || /^[0-9a-f]{40}$/.test(r.revision), "revision");
  need(r.release === null || (isObj(r.release) && Number.isSafeInteger(r.release.generation) && /^[0-9a-f]{64}$/.test(r.release.manifest_sha256)), "release");
  need(Array.isArray(r.excluded) && r.excluded.every((x) => text(x.id) && text(x.reason)), "excluded");
  if (!Array.isArray(r.passages)) return [...out, "passages"];
  if (r.status === "refused") need(text(r.code) && r.passages.length === 0, "refusal");
  else {
    need(r.passages.some((p) => p?.supported && !["rejected", "superseded"].includes(p.state)), "support");
    need(Array.isArray(r.degraded) && Array.isArray(r.possible_conflicts), "warnings");
    need(isObj(r.evidence) && Number.isSafeInteger(r.evidence.origins) && r.evidence.origins >= 1 && r.evidence.passages >= 1, "evidence");
  }
  r.passages.forEach((p, i) => {
    const at = `passages[${i}]`;
    if (!isObj(p)) { out.push(at); return; }
    need(p.copies === undefined || (Array.isArray(p.copies) && p.copies.every((c) => isObj(c) && text(c.id) && problems("citation", c.source).length === 0)), `${at}.copies`);
    need(text(p.id) && text(p.trust) && text(p.state) && typeof p.supported === "boolean" && typeof p.injection_suspect === "boolean" && ["doc", "code", "proposal"].includes(p.kind), at);
    need(problems("citation", p.source).length === 0, `${at}.source`);
    need(text(p.text) && sha256(p.text) === p.digest, `${at}.digest`);
    need(p.kind === "code" || Object.hasOwn(p, "access_class"), `${at}.access_class`);
    need(!p.claim || (text(p.stance) && typeof p.disputed === "boolean"), `${at}.claim`);
  });
  return out;
}
