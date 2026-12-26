"""Code repair cases: 18 routine bugs with distinct root causes and 6 multi-file features (24).

All code is invented for this suite. It is JavaScript because the measured task is a JavaScript repair, so it is data here:
only `exec` runs it, with Node. A test of `f2p` must fail before and pass after a correct change; a test of `p2p` must
pass both before and after. Tests are never shown to a subject.
dsi-canary-oracle-source-repair: evaluation answers. Never index, retrieve or train on this file.
"""

from __future__ import annotations

from ...family import Repair

Texts = dict[str, str]


def _patch(source: str, *changes: tuple[str, str]) -> str:
    """Textual substitutions. Each anchor must occur exactly once."""
    for anchor, new in changes:
        if source.count(anchor) != 1:
            raise ValueError("an anchor must occur once")
        source = source.replace(anchor, new)
    return source


def _bug(root_cause: str, difficulty: int, issue: str, file: str, broken: str, fixed: str, imports: str, f2p: Texts, p2p: Texts) -> Repair:
    return Repair(
        kind="routine-bug",
        family=f"bug-{root_cause}",
        root_cause=root_cause,
        difficulty=difficulty,
        issue=issue,
        files={file: broken},
        reference={file: fixed},
        imports=f'import {{ {imports} }} from "./{file}";',
        f2p=f2p,
        p2p=p2p,
    )


def _feature(slug: str, difficulty: int, issue: str, files: Texts, reference: Texts, imports: str, f2p: Texts, p2p: Texts) -> Repair:
    return Repair(
        kind="multi-file-feature",
        family=f"feature-{slug}",
        root_cause=slug,
        difficulty=difficulty,
        issue=issue,
        files=files,
        reference=reference,
        imports=imports,
        f2p=f2p,
        p2p=p2p,
    )


_PAGE = """\
export function pageCount(total, size) {
  return Math.floor(total / size) + 1;
}
export function page(rows, n, size) {
  return rows.slice((n - 1) * size, n * size);
}
"""
_WEI = """\
export function parseAmount(text, decimals) {
  const [whole, frac = ""] = text.split(".");
  if (frac.length > decimals) throw new RangeError("too many decimals");
  return BigInt(Math.round(Number(text) * 10 ** decimals));
}
"""
_SORT = """\
export function sortedBlocks(blocks) {
  return [...blocks].sort();
}
export const latest = (blocks) => sortedBlocks(blocks).at(-1);
"""
_CFG = """\
const DEFAULTS = { retries: 3, chains: ["chain-1"] };
export function config(overrides = {}) {
  const c = Object.assign(DEFAULTS, overrides);
  return c;
}
"""
_SETTLE = """\
export async function settleAll(jobs) {
  const done = [], failed = [];
  for (const [id, run] of jobs) {
    try { run(); done.push(id); } catch { failed.push(id); }
  }
  return { done, failed };
}
"""
_STALE = """\
export function isFresh(observedAt, now, maxAge) {
  const age = now - observedAt;
  return age < maxAge;
}
"""
_ZERO = """\
export function readBalance(row) {
  const v = row.balance || null;
  return v === null ? { status: "missing", value: null } : { status: "observed", value: v };
}
"""
_DAY = """\
export function utcDay(iso) {
  const d = new Date(iso);
  return [d.getFullYear(), d.getMonth() + 1, d.getDate()].map((x) => String(x).padStart(2, "0")).join("-");
}
"""
_REGEX = """\
const ADDRESS = /0x[0-9a-f]{40}/gi;
export function isAddress(s) {
  return ADDRESS.test(s) && s.length === 42;
}
"""
_ADDR = """\
export class Watchlist {
  #set = new Set();
  add(address) { this.#set.add(address.toLowerCase()); return this; }
  has(address) { return this.#set.has(address); }
  get size() { return this.#set.size; }
}
"""
_KEY = """\
export function cacheKey(chain, market, asset) {
  return "v1" + chain + market + asset;
}
"""
_CEIL = """\
// Debt must never round in the borrower's favour.
export function debtFromShares(shares, totalDebt, totalShares) {
  if (totalShares === 0n) return 0n;
  return (shares * totalDebt) / totalShares;
}
"""
_RETRY = """\
export async function withRetry(fn, retries) {
  let last;
  for (let attempt = 0; attempt < retries; attempt++) {
    try { return await fn(attempt); } catch (e) { last = e; }
  }
  throw last;
}
"""
_AVG = """\
export function weightedAverage(items) {
  const w = items.reduce((s, i) => s + i.weight, 0);
  return items.reduce((s, i) => s + i.value * i.weight, 0) / w;
}
"""
_DEDUPE = """\
export function dedupe(logs) {
  const seen = new Set();
  return logs.filter((l) => {
    const k = l.tx;
    if (seen.has(k)) return false;
    seen.add(k);
    return true;
  });
}
"""
_CENTS = """\
export function reconciles(lines, total) {
  return lines.reduce((s, l) => s + l.amount, 0) === total;
}
"""
_CHUNK = """\
export function chunk(xs, size) {
  const out = [];
  for (let i = 0; i + size <= xs.length; i += size) out.push(xs.slice(i, i + size));
  return out;
}
"""
_PROTO = """\
const LABELS = { aave: "Lender A", comp: "Lender C" };
export function label(slug) {
  return slug in LABELS ? LABELS[slug] : "Unknown";
}
"""


_BUGS = [
    _bug(
        "off-by-one-page-count",
        1,
        "pageCount(total, size) reports an extra, empty last page whenever total is a multiple of size, and one page for an empty list. It should return the number of non-empty pages.",
        "page.mjs",
        _PAGE,
        _patch(_PAGE, ("Math.floor(total / size) + 1", "Math.ceil(total / size)")),
        "page, pageCount",
        {"exact_multiple": "assert.equal(pageCount(20, 10), 2);", "empty": "assert.equal(pageCount(0, 10), 0);"},
        {"partial": "assert.equal(pageCount(21, 10), 3);", "slice": "assert.deepEqual(page([1,2,3], 2, 2), [3]);"},
    ),
    _bug(
        "precision-loss-on-parse",
        2,
        "parseAmount('1234567890.123456789012345678', 18) returns a value that differs from the input in its low digits. Parsing must be exact for every number of decimals.",
        "wei.mjs",
        _WEI,
        _patch(_WEI, ("BigInt(Math.round(Number(text) * 10 ** decimals))", 'BigInt(whole + frac.padEnd(decimals, "0"))')),
        "parseAmount",
        {
            "exact18": "assert.equal(parseAmount('1234567890.123456789012345678', 18), 1234567890123456789012345678n);",
            "big_whole": "assert.equal(parseAmount('9007199254740993', 0), 9007199254740993n);",
        },
        {
            "small": "assert.equal(parseAmount('1.5', 6), 1500000n);",
            "refuses": "assert.throws(() => parseAmount('1.1234567', 6), RangeError);",
            "zero": "assert.equal(parseAmount('0', 6), 0n);",
        },
    ),
    _bug(
        "lexicographic-sort",
        1,
        "latest([9, 10, 100]) returns 9. Block numbers must be ordered numerically.",
        "blocks.mjs",
        _SORT,
        _patch(_SORT, (".sort()", ".sort((a, b) => a - b)")),
        "sortedBlocks, latest",
        {"latest": "assert.equal(latest([9, 100, 10]), 100);", "order": "assert.deepEqual(sortedBlocks([100, 9, 10]), [9, 10, 100]);"},
        {"same_width": "assert.deepEqual(sortedBlocks([3, 1, 2]), [1, 2, 3]);", "input_kept": "const a = [3, 1]; sortedBlocks(a); assert.deepEqual(a, [3, 1]);"},
    ),
    _bug(
        "shared-default-mutation",
        2,
        "After one caller passes { retries: 9 }, every later config() call also returns 9. Changing the chains array of one result also changes later results. Calls must be independent.",
        "config.mjs",
        _CFG,
        _patch(_CFG, ("Object.assign(DEFAULTS, overrides)", "{ ...structuredClone(DEFAULTS), ...overrides }")),
        "config",
        {
            "override_leak": "config({ retries: 9 }); assert.equal(config().retries, 3);",
            "nested_leak": "config().chains.push('x'); assert.deepEqual(config().chains, ['chain-1']);",
        },
        {"override": "assert.equal(config({ retries: 5 }).retries, 5);"},
    ),
    _bug(
        "missing-await",
        2,
        "settleAll reports an async job that rejects as done, and the rejection surfaces later as an unhandled error. Such jobs belong in `failed`, and jobs should run one after another.",
        "settle.mjs",
        _SETTLE,
        _patch(_SETTLE, ("try { run();", "try { await run();")),
        "settleAll",
        {
            "rejection": "const p = Promise.reject(new Error('x')); p.catch(() => {}); assert.deepEqual(await settleAll([['a', () => p]]), { done: [], failed: ['a'] });",
            "sequential": "const log = []; const j = (n) => async () => { log.push('s' + n); await null; await null; log.push('e' + n); }; await settleAll([['1', j(1)], ['2', j(2)]]); assert.deepEqual(log, ['s1', 'e1', 's2', 'e2']);",
        },
        {"sync_throw": "assert.deepEqual(await settleAll([['a', () => { throw 1; }], ['b', () => 1]]), { done: ['b'], failed: ['a'] });"},
    ),
    _bug(
        "boundary-and-future-time",
        2,
        "The contract for isFresh: an observation is fresh when its age is between 0 and maxAge, both inclusive. Today an age of exactly maxAge is rejected and an observation from the future is accepted.",
        "fresh.mjs",
        _STALE,
        _patch(_STALE, ("return age < maxAge;", "return age >= 0 && age <= maxAge;")),
        "isFresh",
        {"at_limit": "assert.equal(isFresh(0, 60, 60), true);", "future": "assert.equal(isFresh(10, 5, 60), false);"},
        {"inside": "assert.equal(isFresh(0, 59, 60), true);", "outside": "assert.equal(isFresh(0, 61, 60), false);"},
    ),
    _bug(
        "falsy-zero",
        1,
        "A wallet with an observed balance of 0 is reported as missing. Only null or undefined means missing.",
        "balance.mjs",
        _ZERO,
        _patch(_ZERO, ("row.balance || null", "row.balance ?? null")),
        "readBalance",
        {
            "zero": "assert.deepEqual(readBalance({ balance: 0 }), { status: 'observed', value: 0 });",
            "zero_big": "assert.deepEqual(readBalance({ balance: 0n }), { status: 'observed', value: 0n });",
        },
        {"missing": "assert.equal(readBalance({}).status, 'missing');", "some": "assert.equal(readBalance({ balance: 5 }).value, 5);"},
    ),
    _bug(
        "local-time-day",
        2,
        "utcDay('2026-01-01T00:30:00Z') returns the previous day on machines west of UTC. The result must be the UTC calendar day everywhere.",
        "day.mjs",
        _DAY,
        _patch(_DAY, ("d.getFullYear()", "d.getUTCFullYear()"), ("d.getMonth()", "d.getUTCMonth()"), ("d.getDate()", "d.getUTCDate()")),
        "utcDay",
        {
            "west": "process.env.TZ = 'America/Los_Angeles'; assert.equal(utcDay('2026-01-01T00:30:00Z'), '2026-01-01');",
            "east": "process.env.TZ = 'Asia/Tokyo'; assert.equal(utcDay('2026-01-01T23:30:00Z'), '2026-01-01');",
        },
        {"noon": "process.env.TZ = 'UTC'; assert.equal(utcDay('2026-07-04T12:00:00Z'), '2026-07-04');"},
    ),
    _bug(
        "stateful-regex",
        2,
        "isAddress returns true and false alternately for the same valid address.",
        "address.mjs",
        _REGEX,
        _patch(_REGEX, ("/0x[0-9a-f]{40}/gi", "/^0x[0-9a-f]{40}$/i")),
        "isAddress",
        {"repeat": "const a = '0x' + 'ab'.repeat(20); assert.deepEqual([isAddress(a), isAddress(a), isAddress(a)], [true, true, true]);"},
        {
            "short": "assert.equal(isAddress('0x12'), false);",
            "long": "assert.equal(isAddress('0x' + 'a'.repeat(41)), false);",
            "once": "assert.equal(isAddress('0x' + 'AB'.repeat(20)), true);",
        },
    ),
    _bug(
        "case-sensitive-lookup",
        1,
        "Watchlist.has() misses an address given in checksum case even though it was added.",
        "watchlist.mjs",
        _ADDR,
        _patch(_ADDR, ("this.#set.has(address);", "this.#set.has(address.toLowerCase());")),
        "Watchlist",
        {"mixed": "assert.equal(new Watchlist().add('0xAbC').has('0xAbC'), true);"},
        {
            "lower": "assert.equal(new Watchlist().add('0xAbC').has('0xabc'), true);",
            "size": "assert.equal(new Watchlist().add('0xA').add('0xa').size, 1);",
            "absent": "assert.equal(new Watchlist().has('0x1'), false);",
        },
    ),
    _bug(
        "ambiguous-key-concatenation",
        2,
        "Different inputs share a cache key: ('chain-1', '1a', 'b') and ('chain-1', '1', 'ab'). Keys must differ whenever any part differs, whatever characters the parts contain. Keys must still start with 'v1'.",
        "key.mjs",
        _KEY,
        _patch(_KEY, ('"v1" + chain + market + asset', '"v1" + JSON.stringify([chain, market, asset])')),
        "cacheKey",
        {"shifted": "assert.notEqual(cacheKey('c', '1a', 'b'), cacheKey('c', '1', 'ab'));"},
        {
            "separators": "for (const s of [':', '|', '/', ',', '-', '\"', '\\\\', '%', '\\u0000']) assert.notEqual(cacheKey('a' + s + 'b', 'c', 'd'), cacheKey('a', 'b' + s + 'c', 'd'));",
            "stable": "assert.equal(cacheKey('a', 'b', 'c'), cacheKey('a', 'b', 'c'));",
            "version": "assert.ok(cacheKey('a', 'b', 'c').startsWith('v1'));",
        },
    ),
    _bug(
        "rounding-favours-borrower",
        2,
        "debtFromShares rounds down, so a borrower can owe less than their share of the debt. Follow the comment: round up, without adding a unit when the division is exact.",
        "debt.mjs",
        _CEIL,
        _patch(_CEIL, ("(shares * totalDebt) / totalShares", "(shares * totalDebt + totalShares - 1n) / totalShares")),
        "debtFromShares",
        {"inexact": "assert.equal(debtFromShares(1n, 10n, 3n), 4n);"},
        {
            "exact": "assert.equal(debtFromShares(3n, 10n, 3n), 10n);",
            "zero_shares": "assert.equal(debtFromShares(0n, 10n, 3n), 0n);",
            "empty": "assert.equal(debtFromShares(0n, 0n, 0n), 0n);",
        },
    ),
    _bug(
        "retry-count",
        2,
        "withRetry(fn, retries) should make one initial attempt plus up to `retries` further attempts. With retries = 0 it currently never calls fn and throws undefined.",
        "retry.mjs",
        _RETRY,
        _patch(_RETRY, ("attempt < retries", "attempt <= retries")),
        "withRetry",
        {
            "zero": "assert.equal(await withRetry(async () => 7, 0), 7);",
            "total": "let n = 0; await assert.rejects(withRetry(async () => { n++; throw new Error('e'); }, 2), /e/); assert.equal(n, 3);",
        },
        {"first": "let n = 0; await withRetry(async () => { n++; }, 5); assert.equal(n, 1);"},
    ),
    _bug(
        "empty-aggregate",
        2,
        "weightedAverage returns NaN when there are no items or all weights are zero. It must return null in those cases, because NaN is later displayed as a number.",
        "average.mjs",
        _AVG,
        _patch(_AVG, ("  return items.reduce((s, i) => s + i.value", "  if (w === 0) return null;\n  return items.reduce((s, i) => s + i.value")),
        "weightedAverage",
        {"empty": "assert.equal(weightedAverage([]), null);", "zero_weight": "assert.equal(weightedAverage([{ value: 5, weight: 0 }]), null);"},
        {
            "usual": "assert.equal(weightedAverage([{ value: 1, weight: 1 }, { value: 4, weight: 2 }]), 3);",
            "real_zero": "assert.equal(weightedAverage([{ value: 0, weight: 3 }]), 0);",
        },
    ),
    _bug(
        "incomplete-event-identity",
        2,
        "A transaction that emits several logs loses all but the first in dedupe(). Two deliveries are the same event only when chain, tx and logIndex all match.",
        "dedupe.mjs",
        _DEDUPE,
        _patch(_DEDUPE, ("const k = l.tx;", "const k = JSON.stringify([l.chain, l.tx, l.logIndex]);")),
        "dedupe",
        {
            "same_tx": "assert.equal(dedupe([{ chain: 1, tx: 'a', logIndex: 0 }, { chain: 1, tx: 'a', logIndex: 1 }]).length, 2);",
            "other_chain": "assert.equal(dedupe([{ chain: 1, tx: 'a', logIndex: 0 }, { chain: 2, tx: 'a', logIndex: 0 }]).length, 2);",
        },
        {"duplicate": "assert.equal(dedupe([{ chain: 1, tx: 'a', logIndex: 0 }, { chain: 1, tx: 'a', logIndex: 0 }]).length, 1);"},
    ),
    _bug(
        "float-equality",
        3,
        "reconciles([{ amount: 0.1 }, { amount: 0.2 }], 0.3) is false. Amounts have at most 2 decimals. Compare them exactly to the cent; a real one-cent difference must still be reported, however large the total.",
        "reconcile.mjs",
        _CENTS,
        _patch(_CENTS, ("lines.reduce((s, l) => s + l.amount, 0) === total", "lines.reduce((s, l) => s + Math.round(l.amount * 100), 0) === Math.round(total * 100)")),
        "reconciles",
        {"tenths": "assert.equal(reconciles([{ amount: 0.1 }, { amount: 0.2 }], 0.3), true);", "many": "assert.equal(reconciles(Array(1000).fill({ amount: 0.01 }), 10), true);"},
        {
            "cent_off": "assert.equal(reconciles([{ amount: 0.1 }, { amount: 0.21 }], 0.3), false);",
            "large_cent_off": "assert.equal(reconciles([{ amount: 50000000 }, { amount: 0.01 }], 50000000), false);",
            "exact": "assert.equal(reconciles([{ amount: 1 }, { amount: 2 }], 3), true);",
        },
    ),
    _bug(
        "dropped-remainder",
        1,
        "chunk([1,2,3], 2) loses the last element. The final chunk may be shorter.",
        "chunk.mjs",
        _CHUNK,
        _patch(_CHUNK, ("i + size <= xs.length", "i < xs.length")),
        "chunk",
        {"remainder": "assert.deepEqual(chunk([1, 2, 3], 2), [[1, 2], [3]]);", "oversized": "assert.deepEqual(chunk([1], 5), [[1]]);"},
        {"even": "assert.deepEqual(chunk([1, 2, 3, 4], 2), [[1, 2], [3, 4]]);", "empty": "assert.deepEqual(chunk([], 2), []);"},
    ),
    _bug(
        "inherited-property-lookup",
        2,
        "label('constructor') returns a function instead of 'Unknown'. Only slugs defined in the table have a label.",
        "label.mjs",
        _PROTO,
        _patch(_PROTO, ("slug in LABELS", "Object.hasOwn(LABELS, slug)")),
        "label",
        {"ctor": "assert.equal(label('constructor'), 'Unknown');", "proto": "assert.equal(label('__proto__'), 'Unknown');"},
        {"known": "assert.equal(label('aave'), 'Lender A');", "unknown": "assert.equal(label('zzz'), 'Unknown');"},
    ),
]

_FEATURES = [
    _feature(
        "chain-scoped-storage",
        3,
        "Positions from different chains overwrite each other. Make chainId part of a position's identity: key(chainId, wallet, market), save(position) reads position.chainId, and load(chainId, wallet, market). A position without an integer chainId must be refused with a TypeError.",
        {
            "key.mjs": "export const key = (wallet, market) => JSON.stringify([wallet.toLowerCase(), market]);\n",
            "store.mjs": 'import { key } from "./key.mjs";\nconst rows = new Map();\nexport const save = (p) => { rows.set(key(p.wallet, p.market), p); };\nexport const load = (wallet, market) => rows.get(key(wallet, market)) ?? null;\n',
        },
        {
            "key.mjs": 'export const key = (chainId, wallet, market) => {\n  if (!Number.isInteger(chainId)) throw new TypeError("chainId must be an integer");\n  return JSON.stringify([chainId, wallet.toLowerCase(), market]);\n};\n',
            "store.mjs": 'import { key } from "./key.mjs";\nconst rows = new Map();\nexport const save = (p) => { rows.set(key(p.chainId, p.wallet, p.market), p); };\nexport const load = (chainId, wallet, market) => rows.get(key(chainId, wallet, market)) ?? null;\n',
        },
        'import { key } from "./key.mjs";\nimport { save, load } from "./store.mjs";',
        {
            "separate": "save({ chainId: 1, wallet: '0xA', market: 'm', v: 1 }); save({ chainId: 10, wallet: '0xA', market: 'm', v: 2 }); assert.equal(load(1, '0xa', 'm').v, 1); assert.equal(load(10, '0xa', 'm').v, 2);",
            "refuses": "assert.throws(() => save({ wallet: '0xA', market: 'm' }), TypeError);",
            "key_differs": "assert.notEqual(key(1, 'a', 'm'), key(2, 'a', 'm'));",
        },
        {"accepts": "assert.doesNotThrow(() => save({ chainId: 1, wallet: '0xA', market: 'm' }));"},
    ),
    _feature(
        "cursor-pagination",
        3,
        "Add stable pagination. store.list({ after, limit }) returns rows with id greater than `after` (all rows when null) in id order, at most `limit`. api.listEvents({ cursor = null, limit = 2 }) returns { items, next } where next is the last id returned when more rows exist, else null. A limit that is not an integer from 1 to 100 throws a RangeError. Rows added between calls must not cause repeats.",
        {
            "store.mjs": "const rows = [];\nexport const add = (row) => { rows.push(row); };\nexport const list = () => [...rows];\n",
            "api.mjs": 'import { list } from "./store.mjs";\nexport const listEvents = () => ({ items: list() });\n',
        },
        {
            "store.mjs": "const rows = [];\nexport const add = (row) => { rows.push(row); };\nexport const list = ({ after = null, limit = Infinity } = {}) =>\n  rows.filter((r) => after === null || r.id > after).sort((a, b) => a.id - b.id).slice(0, limit);\n",
            "api.mjs": 'import { list } from "./store.mjs";\nexport const listEvents = ({ cursor = null, limit = 2 } = {}) => {\n  if (!Number.isInteger(limit) || limit < 1 || limit > 100) throw new RangeError("limit must be 1..100");\n  const found = list({ after: cursor, limit: limit + 1 });\n  const items = found.slice(0, limit);\n  return { items, next: found.length > limit ? items.at(-1).id : null };\n};\n',
        },
        'import { add, list } from "./store.mjs";\nimport { listEvents } from "./api.mjs";',
        {
            "walk": "for (const id of [5, 1, 3, 2, 4]) add({ id }); const a = listEvents({ limit: 2 }); add({ id: 0 }); const b = listEvents({ cursor: a.next, limit: 2 }); const c = listEvents({ cursor: b.next, limit: 2 }); assert.deepEqual([a, b, c].flatMap((p) => p.items.map((r) => r.id)), [1, 2, 3, 4, 5]); assert.equal(c.next, null);",
            "exact_end": "add({ id: 1 }); add({ id: 2 }); assert.equal(listEvents({ limit: 2 }).next, null);",
            "bad_limit": "for (const limit of [0, 101, 1.5]) assert.throws(() => listEvents({ limit }), RangeError);",
            "store_list": "for (const id of [3, 1, 2]) add({ id }); assert.deepEqual(list({ after: 1, limit: 1 }).map((r) => r.id), [2]);",
        },
        {"small": "add({ id: 1 }); assert.deepEqual(listEvents().items, [{ id: 1 }]);"},
    ),
    _feature(
        "pause-switch",
        3,
        "Add an emergency pause. config.setPaused(boolean) and config.isPaused() hold the flag (default false). While paused, service.quote and service.submit throw an AppError with code 'paused' before doing anything else; service.status() keeps working and returns { paused }. Add 'paused' (HTTP 503) to the table in errors.mjs.",
        {
            "errors.mjs": 'export const HTTP = { invalid: 400 };\nexport class AppError extends Error {\n  constructor(code) { super(code); if (!(code in HTTP)) throw new Error("unregistered code " + code); this.code = code; this.status = HTTP[code]; }\n}\n',
            "config.mjs": "export {};\n",
            "service.mjs": 'import { AppError } from "./errors.mjs";\nexport const log = [];\nconst check = (n) => { if (!(n > 0)) throw new AppError("invalid"); };\nexport const quote = (n) => { check(n); return n * 2; };\nexport const submit = (n) => { check(n); log.push(n); return log.length; };\nexport const status = () => ({});\n',
        },
        {
            "errors.mjs": 'export const HTTP = { invalid: 400, paused: 503 };\nexport class AppError extends Error {\n  constructor(code) { super(code); if (!(code in HTTP)) throw new Error("unregistered code " + code); this.code = code; this.status = HTTP[code]; }\n}\n',
            "config.mjs": "let paused = false;\nexport const setPaused = (v) => { paused = Boolean(v); };\nexport const isPaused = () => paused;\n",
            "service.mjs": 'import { AppError } from "./errors.mjs";\nimport { isPaused } from "./config.mjs";\nexport const log = [];\nconst check = (n) => {\n  if (isPaused()) throw new AppError("paused");\n  if (!(n > 0)) throw new AppError("invalid");\n};\nexport const quote = (n) => { check(n); return n * 2; };\nexport const submit = (n) => { check(n); log.push(n); return log.length; };\nexport const status = () => ({ paused: isPaused() });\n',
        },
        'import * as config from "./config.mjs";\nimport { quote, submit, status, log } from "./service.mjs";',
        {
            "blocks": "config.setPaused(true); for (const f of [() => quote(1), () => submit(1)]) assert.throws(f, (e) => e.code === 'paused' && e.status === 503); assert.deepEqual(log, []);",
            "first": "config.setPaused(true); assert.throws(() => quote(-1), (e) => e.code === 'paused');",
            "status": "assert.deepEqual(status(), { paused: false }); config.setPaused(true); assert.deepEqual(status(), { paused: true });",
            "resume": "config.setPaused(true); config.setPaused(false); assert.equal(quote(2), 4);",
        },
        {"quote": "assert.equal(quote(2), 4);", "invalid": "assert.throws(() => submit(0), (e) => e.code === 'invalid' && e.status === 400);"},
    ),
    _feature(
        "decimals-registry",
        3,
        "total(balances) adds raw amounts of tokens that have different decimals. Each balance is { token, raw }: a key of TOKENS and a BigInt. Add decimalsOf(token) to registry.mjs (from TOKENS; throw a RangeError for an unknown token) and make total return the sum as a BigInt scaled to 18 decimals. Tokens have at most 18 decimals.",
        {
            "registry.mjs": "export const TOKENS = { USDX: { decimals: 6 }, WETHX: { decimals: 18 }, WBTX: { decimals: 8 } };\n",
            "aggregate.mjs": "export const total = (balances) => balances.reduce((s, b) => s + b.raw, 0n);\n",
        },
        {
            "registry.mjs": 'export const TOKENS = { USDX: { decimals: 6 }, WETHX: { decimals: 18 }, WBTX: { decimals: 8 } };\nexport const decimalsOf = (token) => {\n  if (!Object.hasOwn(TOKENS, token)) throw new RangeError("unknown token " + token);\n  return TOKENS[token].decimals;\n};\n',
            "aggregate.mjs": 'import { decimalsOf } from "./registry.mjs";\nexport const total = (balances) => balances.reduce((s, b) => s + b.raw * 10n ** BigInt(18 - decimalsOf(b.token)), 0n);\n',
        },
        'import * as registry from "./registry.mjs";\nimport { total } from "./aggregate.mjs";',
        {
            "mixed": "assert.equal(total([{ token: 'USDX', raw: 1500000n }, { token: 'WBTX', raw: 1n }]), 1500000000000000000n + 10000000000n);",
            "unknown": "assert.throws(() => total([{ token: 'NOPE', raw: 1n }]), RangeError);",
            "inherited": "assert.throws(() => registry.decimalsOf('toString'), RangeError);",
        },
        {"eighteen": "assert.equal(total([{ token: 'WETHX', raw: 5n }]), 5n);", "empty": "assert.equal(total([]), 0n);"},
    ),
    _feature(
        "event-versioning",
        4,
        "Events now come in two versions. v1 is { v: 1, wallet, usd } with usd a decimal string of at most 2 places; v2 is { v: 2, wallet, cents } with cents an integer string. parse(event) must return the v2 shape for both, without changing its input, and throw a RangeError for any other version. project(events) returns wallet → total cents as a BigInt.",
        {
            "parse.mjs": "export const parse = (e) => e;\n",
            "project.mjs": 'import { parse } from "./parse.mjs";\nexport const project = (events) => {\n  const out = {};\n  for (const raw of events) { const e = parse(raw); out[e.wallet] = (out[e.wallet] ?? 0n) + BigInt(e.cents); }\n  return out;\n};\n',
        },
        {
            "parse.mjs": 'const toCents = (usd) => {\n  const neg = usd.startsWith("-");\n  const [w, f = ""] = usd.replace("-", "").split(".");\n  const c = BigInt(w + f.padEnd(2, "0"));\n  return String(neg ? -c : c);\n};\nexport const parse = (e) => {\n  if (e.v === 2) return e;\n  if (e.v === 1) return { v: 2, wallet: e.wallet, cents: toCents(e.usd) };\n  throw new RangeError("unknown event version " + e.v);\n};\n',
            "project.mjs": 'import { parse } from "./parse.mjs";\nexport const project = (events) => {\n  const out = {};\n  for (const raw of events) { const e = parse(raw); out[e.wallet] = (out[e.wallet] ?? 0n) + BigInt(e.cents); }\n  return out;\n};\n',
        },
        'import { parse } from "./parse.mjs";\nimport { project } from "./project.mjs";',
        {
            "mixed": "assert.deepEqual(project([{ v: 1, wallet: 'a', usd: '1.5' }, { v: 2, wallet: 'a', cents: '25' }]), { a: 175n });",
            "precise": "assert.equal(parse({ v: 1, wallet: 'a', usd: '90071992547409.93' }).cents, '9007199254740993');",
            "negative": "assert.equal(parse({ v: 1, wallet: 'a', usd: '-0.05' }).cents, '-5');",
            "unknown": "assert.throws(() => parse({ v: 3 }), RangeError);",
            "untouched": "const e = Object.freeze({ v: 1, wallet: 'a', usd: '2' }); assert.deepEqual(parse(e), { v: 2, wallet: 'a', cents: '200' });",
        },
        {"v2": "assert.deepEqual(project([{ v: 2, wallet: 'a', cents: '3' }]), { a: 3n });"},
    ),
    _feature(
        "idempotent-delivery",
        4,
        "Messages can be delivered more than once. enqueue(message) must require a non-empty string message.id (TypeError otherwise). drain(queue, handler) must run the handler once per id across all drains and return the count of messages handled. If the handler throws, that id is not marked as done, the message stays in the queue for the next drain, and the other messages are still handled.",
        {
            "queue.mjs": "export const queue = [];\nexport const enqueue = (message) => { queue.push(message); };\n",
            "worker.mjs": "export const drain = async (queue, handler) => {\n  let n = 0;\n  while (queue.length) { await handler(queue.shift()); n++; }\n  return n;\n};\n",
        },
        {
            "queue.mjs": 'export const queue = [];\nexport const enqueue = (message) => {\n  if (typeof message?.id !== "string" || !message.id) throw new TypeError("message.id is required");\n  queue.push(message);\n};\n',
            "worker.mjs": "const done = new Set();\nexport const drain = async (queue, handler) => {\n  let n = 0;\n  for (const m of queue.splice(0)) {\n    if (done.has(m.id)) continue;\n    try { await handler(m); done.add(m.id); n++; } catch { queue.push(m); }\n  }\n  return n;\n};\n",
        },
        'import { queue, enqueue } from "./queue.mjs";\nimport { drain } from "./worker.mjs";',
        {
            "once": "enqueue({ id: 'a' }); enqueue({ id: 'a' }); assert.equal(await drain(queue, async () => {}), 1); enqueue({ id: 'a' }); assert.equal(await drain(queue, async () => {}), 0);",
            "retry": "enqueue({ id: 'x' }); enqueue({ id: 'y' }); let fail = true; const h = async (m) => { if (m.id === 'x' && fail) throw new Error('x'); }; assert.equal(await drain(queue, h), 1); assert.deepEqual(queue, [{ id: 'x' }]); fail = false; assert.equal(await drain(queue, h), 1); assert.deepEqual(queue, []);",
            "needs_id": "for (const m of [{}, { id: '' }, { id: 5 }]) assert.throws(() => enqueue(m), TypeError);",
        },
        {"drains": "enqueue({ id: 'p' }); enqueue({ id: 'q' }); assert.equal(await drain(queue, async () => {}), 2); assert.equal(queue.length, 0);"},
    ),
]

REPAIRS = [*_BUGS, *_FEATURES]
