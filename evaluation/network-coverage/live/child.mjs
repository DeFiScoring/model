// Runs the pinned position readers, the score pillar and the alert reader of
// the website against answers that the test invents. The limits are in
// ../upstream/launch.mjs. `fetch` never leaves this process.
import { createHash } from "node:crypto";
import { registerHooks } from "node:module";
import { pathToFileURL } from "node:url";

const root = pathToFileURL(process.argv[2]).href, CRON = "worker/handlers/cron.js";
// Packages that are not installed here. These functions need only a plain hash, for the reference in a log line.
globalThis.__sha256 = (b) => new Uint8Array(createHash("sha256").update(b).digest());
const stub = "data:text/javascript,const sha=globalThis.__sha256,utf8=(t)=>new TextEncoder().encode(t),hex=(b)=>Buffer.from(b).toString('hex'),no=()=>{throw new Error('package not available')};export{sha as sha256,hex as bytesToHex,utf8 as utf8ToBytes,no as hexToBytes,no as hmac,no as keccak_256,no as secp256k1}";
registerHooks({
  resolve: (s, c, next) => (s.startsWith("@noble/") ? { url: stub, shortCircuit: true } : next(s, c)),
  load(u, c, next) {
    const m = next(u, u.startsWith("file:") && !u.endsWith(".json") ? { ...c, format: "module" } : c);
    // The alert readers are private to their module. One export line is added in memory; their code does not change.
    return u === `${root}/${CRON}` ? { ...m, source: `${m.source}\nexport { liveLendingHealth, fetchWalletState };` } : m;
  },
});
const at = (p) => import(`${root}/${p}`);
const [defi, morpho, score, cron, { CHAINS_BY_ID }, route, { failedInputs }, { evaluateRule }] = await Promise.all(["worker/lib/defi.js", "worker/lib/morpho.js", "worker/lib/score.js", CRON, "worker/lib/chains.js", "worker/handlers/defi.js", "worker/lib/score-inputs.js", "worker/lib/alerts.js"].map(at));

const ZERO = `0x${"0".repeat(64 * 8)}`, WALLET = `0x${"ab".repeat(20)}`;
/** A read that is listed gets its value, or an error when that is null. Any other contract read answers zero. `logs` come from the explorer and `node_logs` from a node; null is a failure. */
function serve(reads, logs, nodeLogs) {
  const one = ({ id, method, params: [{ to, data }] }) => {
    if (method === "eth_getLogs") return nodeLogs === null ? { jsonrpc: "2.0", id, error: { message: "synthetic failure" } } : { jsonrpc: "2.0", id, result: nodeLogs };
    const key = `${to}:${data}`.toLowerCase(), hit = Object.hasOwn(reads, key) ? reads[key] : ZERO;
    return hit === null ? { jsonrpc: "2.0", id, error: { message: "synthetic failure" } } : { jsonrpc: "2.0", id, result: hit };
  };
  globalThis.fetch = async (url, init) => {
    if (init?.body) { const b = JSON.parse(init.body); return Response.json(Array.isArray(b) ? b.map(one) : one(b)); }
    const q = new URL(url).searchParams;
    if (q.get("module") === "logs") return Response.json(logs === null ? { status: "0", message: "NOTOK", result: "synthetic failure" } : { status: "1", result: logs });
    return Response.json({ jsonrpc: "2.0", id: 1, error: { message: "synthetic failure" } });
  };
}
function store() { const m = new Map(), life = {}; return { life, kv: { get: async (k, t) => (m.has(k) ? (t === "json" ? JSON.parse(m.get(k)) : m.get(k)) : null), put: async (k, v, o) => { m.set(k, v); life[k.split(":").slice(0, 2).join(":")] = { value: v, seconds: o?.expirationTtl }; } } }; }

const run = {
  async read({ steps }) {
    console.warn = () => {}; // a warning repeats account references
    const s = store(), env = { ALCHEMY_KEY: "x", ETHERSCAN_API_KEY: "x", DEFI_CACHE: s.kv }, chain = CHAINS_BY_ID.ethereum, out = [];
    for (const { reads, logs = [], node_logs = null, what, snapshot } of steps) {
      serve(reads, logs, node_logs);
      if (what === "alert") { out.push({ ...(await cron.liveLendingHealth(env, WALLET, { take: () => true })), stored: s.life["hfpos:v1"] ?? null }); continue; }
      if (what === "alert_state") {
        const row = snapshot === undefined ? null : { score: 700, source_json: JSON.stringify({ health_factor: snapshot }) }, db = { prepare: () => ({ bind: () => ({ first: async () => row }) }) };
        const { health, score: kept } = await cron.fetchWalletState({ ...env, HEALTH_DB: db }, WALLET, new Set(["health_factor"]), { budget: { take: () => true }, prices: {} });
        const rule = evaluateRule({ kind: "liquidation_risk", params: { threshold: 1.1 } }, { health }); out.push({ health, snapshot_usable: kept !== null, rule: { fire: rule.fire, reason: rule.reason } }); continue;
      }
      const chains = await defi.getAllDeFiPositions(env, WALLET, [chain]), p = (n) => chains[0].protocols.find((x) => x.protocol === n);
      const pillar = score.pillarLoanReliability(chains), page = await (await route.handleDeFi(new Request(`https://x.invalid/?address=${WALLET}&chains=ethereum`), env)).json();
      out.push({ aave: p("aave-v3"), compound: p("compound-v3"), morpho: p("morpho-blue"), pillar: { real: pillar.real, value: pillar.value, lowest: pillar.lowestHealthFactor, text: pillar.rationale }, band: page.healthSummary.band, complete: page.healthSummary.complete ?? null, partial: failedInputs({ defiByChain: chains }).some((f) => !f.source.startsWith("uniswap")), kept: s.life["comet:assets"]?.value ? { assets: JSON.parse(s.life["comet:assets"].value).length, seconds: s.life["comet:assets"].seconds } : null });
    }
    return out;
  },
  morpho: (x) => { const b = Object.fromEntries(Object.entries(x).map(([k, v]) => [k, BigInt(v)])); return { hf: morpho.healthFactorFor(b) }; },
};
let text = "";
for await (const c of process.stdin.setEncoding("utf8")) text += c;
const out = [];
for (const [kind, input] of JSON.parse(text)) { try { out.push({ ok: await run[kind](input) }); } catch (e) { out.push({ error: String(e.message).slice(0, 200) }); } }
process.stdout.write(JSON.stringify(out));
