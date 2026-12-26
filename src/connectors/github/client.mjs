// A GitHub reader. It can only build GET requests to a fixed list of public metadata endpoints, so there is
// nothing here that could write a comment, claim, label, dispatch or assignment. Logs are not on the list.
import { compare, sha256 } from "../../lib/canonical.mjs";
import { fail } from "../../lib/errors.mjs";
import { utcMillis } from "../../contracts/index.mjs";

const HOST = "https://api.github.com";
const REPO = /^[A-Za-z0-9][A-Za-z0-9-]{0,38}\/[A-Za-z0-9_][A-Za-z0-9._-]{0,99}$/;
const ENDPOINTS = [
  /^$/, /^\/git\/ref\/heads\/[\w./-]+$/, /^\/git\/commits\/[0-9a-f]{40}$/, /^\/issues\/\d+$/, /^\/pulls$/, /^\/pulls\/\d+$/, /^\/pulls\/\d+\/files$/,
  /^\/commits\/[0-9a-f]{40}\/check-runs$/, /^\/actions\/runs$/, /^\/actions\/runs\/\d+\/jobs$/, /^\/actions\/runs\/\d+\/artifacts$/,
];
const PARAMS = new Set(["state", "per_page", "page", "filter", "head_sha", "after", "before"]);

function checkUrl(repo, value) {
  let url;
  try { url = new URL(value, HOST); } catch { fail("refused", "endpoint_not_allowed"); }
  const root = `/repos/${repo}`;
  const path = url.pathname;
  const rest = path.toLowerCase().startsWith(root.toLowerCase()) ? path.slice(root.length) : null;
  if (url.origin !== HOST || url.username || url.hash || rest === null || path.includes("..") || path.includes("%") || !ENDPOINTS.some((re) => re.test(rest))) fail("refused", "endpoint_not_allowed");
  for (const k of url.searchParams.keys()) if (!PARAMS.has(k)) fail("refused", "endpoint_not_allowed");
  return url;
}

function nextLink(header) {
  for (const part of (header ?? "").split(/,\s*(?=<)/)) { const m = /^<([^>]+)>\s*;(?=.*\brel="next")/.exec(part); if (m) return m[1]; }
  return null;
}

/**
 * @param transport async ({ url, headers }) => { status, headers, body, at }. `at` is when GitHub answered.
 * @param cache Map of url → { etag, body, headers, at } for conditional requests.
 */
export function createClient({ repo, transport, cache = new Map(), maxPages = 30 }) {
  if (!REPO.test(repo) || repo.split("/")[1].match(/^\.+$/)) fail("usage", "bad_repo");
  const seen = [];

  async function get(value) {
    const url = checkUrl(repo, value).href;
    const old = cache.get(url);
    const r = await transport({ url, headers: { accept: "application/vnd.github+json", "x-github-api-version": "2022-11-28", ...(old ? { "if-none-match": old.etag } : {}) } });
    const h = Object.fromEntries(Object.entries(r.headers ?? {}).map(([k, v]) => [k.toLowerCase(), v]));
    if (Number.isNaN(utcMillis(r.at ?? ""))) fail("usage", "response_without_time");
    // A limit is a refusal to answer. It is never an empty answer, and this client does not wait and retry.
    if (r.status === 429 || (r.status === 403 && (h["retry-after"] !== undefined || h["x-ratelimit-remaining"] === "0"))) fail("unavailable", "rate_limited", /^\d+$/.test(h["x-ratelimit-reset"] ?? "") ? `resets at ${h["x-ratelimit-reset"]}` : "");
    if (r.status === 304) {
      if (!old) fail("unavailable", "not_modified_without_cache");
      seen.push({ url, status: 304, body: sha256(old.body), at: r.at });
      return { body: JSON.parse(old.body), link: old.link };
    }
    if (r.status === 404 || r.status === 410) fail("unavailable", "not_found");
    if (r.status !== 200) fail("unavailable", "unexpected_status", String(r.status));
    const text = typeof r.body === "string" ? r.body : JSON.stringify(r.body);
    let body;
    try { body = JSON.parse(text); } catch { fail("unavailable", "bad_json"); }
    if (h.etag) cache.set(url, { etag: h.etag, body: text, link: h.link ?? null });
    seen.push({ url, status: 200, body: sha256(text), at: r.at });
    return { body, link: h.link ?? null };
  }

  /**
   * All pages of a list. `complete` is false when any page is missing, repeated, short of the stated total
   * or past the page limit. The caller must treat an incomplete list as unknown, not as empty.
   */
  async function list(value, key = null) {
    const items = new Map();
    const visited = new Set(), pages = new Map();
    const idOf = (row) => String(row.id ?? row.number ?? row.filename);
    let url = value;
    let total = null;
    let reason = null;
    for (let page = 0; url; page++) {
      if (page >= maxPages) { reason = "page_limit"; break; }
      const href = checkUrl(repo, url).href;
      if (visited.has(href)) { reason = "pagination_loop"; break; }
      visited.add(href);
      let r;
      try { r = await get(href); } catch (e) { if (page === 0 || e.code === "rate_limited") throw e; reason = "page_missing"; break; }
      const rows = key ? r.body?.[key] : r.body;
      if (!Array.isArray(rows)) { reason = "unexpected_shape"; break; }
      if (key && Number.isInteger(r.body.total_count)) { if (total !== null && total !== r.body.total_count) reason = "total_changed"; total = r.body.total_count; }
      for (const row of rows) {
        const id = idOf(row);
        if (items.has(id)) reason ??= "list_changed_between_pages";
        items.set(id, row);
      }
      pages.set(href, rows.map(idOf).join());
      url = nextLink(r.link);
    }
    if (!reason && total !== null && total !== items.size) reason = "short_of_total";
    // An entry that disappears moves the others forward, so one can slip between two pages. Then an earlier page looks different now.
    if (!reason && total === null) for (const [href, ids] of [...pages].slice(0, -1)) {
      let again; try { again = (await get(href)).body; } catch (e) { if (e.code === "rate_limited") throw e; again = null; }
      if (!Array.isArray(again) || again.map(idOf).join() !== ids) { reason = "list_changed_between_pages"; break; }
    }
    return { items: [...items.values()], complete: reason === null, reason };
  }

  return Object.freeze({
    repo, get: async (p) => (await get(`/repos/${repo}${p}`)).body, list: (p, key) => list(`/repos/${repo}${p}`, key),
    /** Every response used so far, in a stable order, with the oldest answer time. */
    sources() {
      const rows = [...new Map(seen.map((s) => [s.url, s])).values()].sort((a, b) => compare(a.url, b.url));
      const times = seen.map((s) => s.at).sort(compare);
      return { rows, observed_at: times[0] ?? null, last_at: times.at(-1) ?? null };
    },
  });
}

const KEEP = new Set(["etag", "link", "date", "retry-after", "x-ratelimit-remaining", "x-ratelimit-reset"]);

/** Live transport. Anonymous unless a token is given. Redirects are refused so that a token cannot leave the host. */
export const httpTransport = ({ token = null, fetch: f = globalThis.fetch, clock = () => new Date(), timeoutMs = 20000 } = {}) => async ({ url, headers }) => {
  if (new URL(url).origin !== HOST) fail("refused", "host_not_allowed");
  let r;
  try { r = await f(url, { method: "GET", redirect: "error", signal: AbortSignal.timeout(timeoutMs), headers: { ...headers, "user-agent": "dsi-reader", ...(token ? { authorization: `Bearer ${token}` } : {}) } }); } catch { return fail("unavailable", "network_error"); }
  return { status: r.status, headers: Object.fromEntries([...r.headers].filter(([k]) => KEEP.has(k))), body: await r.text(), at: clock().toISOString() };
};

/** Answers of an earlier recording, for conditional requests. */
export const cacheFrom = (log) => new Map(log.filter((e) => e.status === 200 && e.headers?.etag).map((e) => [e.url, { etag: e.headers.etag, body: typeof e.body === "string" ? e.body : JSON.stringify(e.body), link: e.headers.link ?? null }]));

/**
 * Records each exchange, without request headers, so that no credential reaches the file. An answer "not modified"
 * is recorded with the body it stands for, so that the new recording can be replayed alone.
 */
export const recordingTransport = (inner, log, cache = new Map()) => async (req) => {
  const r = await inner(req), old = r.status === 304 ? cache.get(req.url) : null;
  if (old) { log.push({ url: req.url, conditional: true, revalidated: true, status: 200, headers: { etag: old.etag, ...(old.link ? { link: old.link } : {}) }, body: old.body, at: r.at }); return r; }
  log.push({ url: req.url, conditional: "if-none-match" in req.headers, status: r.status, headers: r.headers ?? {}, body: r.body, at: r.at });
  return r;
};

/** Answers from a recording, in order per URL. The last answer repeats. An unrecorded request is unavailable. */
export function replayTransport(log) {
  const queues = new Map();
  for (const e of log) (queues.get(e.url) ?? queues.set(e.url, []).get(e.url)).push(e);
  return async ({ url }) => {
    const q = queues.get(url) ?? fail("unavailable", "not_recorded");
    return q.length > 1 ? q.shift() : q[0];
  };
}
