// Runs the pinned position readers, the score pillar and the alert reader of the website against answers that Python invents.
// `fetch` is replaced and never leaves this process.
import { registerHooks } from "node:module";
import { answer, type Handler, load, provideHash, ROOT_URL, type Untyped } from "./jobs.mts";

const CRON = "worker/handlers/cron.js";
const WALLET = `0x${"ab".repeat(20)}`;
const ZERO = `0x${"0".repeat(64 * 8)}`;

provideHash();
// Packages that are not installed here. The pinned functions need only a hash, for the reference in a log line.
const STUB = `data:text/javascript,${[
  "const sha=globalThis.__sha256,utf8=(t)=>new TextEncoder().encode(t),hex=(b)=>Buffer.from(b).toString('hex')",
  "no=()=>{throw new Error('package not available')}",
].join(",")};export{sha as sha256,hex as bytesToHex,utf8 as utf8ToBytes,no as hexToBytes,no as hmac,no as keccak_256,no as secp256k1}`;
registerHooks({
  resolve: (name, context, next) => (name.startsWith("@noble/") ? { url: STUB, shortCircuit: true } : next(name, context)),
  load(url, context, next) {
    const module = next(url, url.startsWith("file:") && !url.endsWith(".json") ? { ...context, format: "module" } : context);
    if (url !== `${ROOT_URL}/${CRON}`) return module;
    // The alert readers are private to their module. One export line is added in memory. Their code does not change.
    return { ...module, source: `${module.source}\nexport { liveLendingHealth, fetchWalletState };` };
  },
});
const [defi, morpho, score, cron, chains, route, inputs, alerts] = await Promise.all([
  load("worker/lib/defi.js"),
  load("worker/lib/morpho.js"),
  load("worker/lib/score.js"),
  load(CRON),
  load("worker/lib/chains.js"),
  load("worker/handlers/defi.js"),
  load("worker/lib/score-inputs.js"),
  load("worker/lib/alerts.js"),
]);

type Answers = Record<string, string | null>;
interface Call {
  id: number;
  method: string;
  params: [{ to: string; data: string }];
}
interface Step {
  reads: Answers;
  /** From the explorer. Null is a failure. */
  logs?: unknown[] | null;
  /** From a node. Null is a failure. */
  node_logs?: unknown[] | null;
  what?: "alert" | "alert_state";
  snapshot?: number;
}

/** A read that is listed gets its value, or an error when that is null. Any other contract read answers zero. */
function serve(reads: Answers, logs: unknown[] | null, nodeLogs: unknown[] | null): void {
  const reply = (id: number, result: unknown) =>
    result === null ? { jsonrpc: "2.0", id, error: { message: "synthetic failure" } } : { jsonrpc: "2.0", id, result };
  const one = ({ id, method, params: [{ to, data }] }: Call) => {
    if (method === "eth_getLogs") return reply(id, nodeLogs);
    const key = `${to}:${data}`.toLowerCase();
    return reply(id, Object.hasOwn(reads, key) ? reads[key] : ZERO);
  };
  globalThis.fetch = async (url, init) => {
    if (init?.body) {
      const body = JSON.parse(String(init.body)) as Call | Call[];
      return Response.json(Array.isArray(body) ? body.map(one) : one(body));
    }
    if (new URL(String(url)).searchParams.get("module") !== "logs") return Response.json(reply(1, null));
    return Response.json(logs === null ? { status: "0", message: "NOTOK", result: "synthetic failure" } : { status: "1", result: logs });
  };
}

interface Kept {
  value: string;
  seconds?: number;
}

/** A key-value store in memory that remembers how long each kind of key was to be kept. */
function memory() {
  const values = new Map<string, string>();
  const life = new Map<string, Kept>();
  const get = async (key: string, type?: string) => {
    const text = values.get(key);
    if (text === undefined) return null;
    return type === "json" ? JSON.parse(text) : text;
  };
  const put = async (key: string, value: string, options?: { expirationTtl?: number }) => {
    values.set(key, value);
    const seconds = options?.expirationTtl;
    life.set(key.split(":").slice(0, 2).join(":"), seconds === undefined ? { value } : { value, seconds });
  };
  return { life, kv: { get, put } };
}

const budget = { take: () => true };

async function alertState(env: Untyped, snapshot: number | undefined) {
  const row = snapshot === undefined ? null : { score: 700, source_json: JSON.stringify({ health_factor: snapshot }) };
  const HEALTH_DB = { prepare: () => ({ bind: () => ({ first: async () => row }) }) };
  const state = await cron.fetchWalletState({ ...env, HEALTH_DB }, WALLET, new Set(["health_factor"]), { budget, prices: {} });
  const rule = alerts.evaluateRule({ kind: "liquidation_risk", params: { threshold: 1.1 } }, { health: state.health });
  return { health: state.health, snapshot_usable: state.score !== null, rule: { fire: rule.fire, reason: rule.reason } };
}

async function positions(env: Untyped, life: ReadonlyMap<string, Kept>) {
  const found = await defi.getAllDeFiPositions(env, WALLET, [chains.CHAINS_BY_ID.ethereum]);
  const protocol = (name: string) => found[0].protocols.find((x: Untyped) => x.protocol === name);
  const pillar = score.pillarLoanReliability(found);
  const request = new Request(`https://x.invalid/?address=${WALLET}&chains=ethereum`);
  const page = await (await route.handleDeFi(request, env)).json();
  const kept = life.get("comet:assets");
  return {
    aave: protocol("aave-v3"),
    compound: protocol("compound-v3"),
    morpho: protocol("morpho-blue"),
    pillar: { real: pillar.real, value: pillar.value, lowest: pillar.lowestHealthFactor, text: pillar.rationale },
    band: page.healthSummary.band,
    complete: page.healthSummary.complete ?? null,
    partial: inputs.failedInputs({ defiByChain: found }).some((f: Untyped) => !f.source.startsWith("uniswap")),
    kept: kept?.value ? { assets: JSON.parse(kept.value).length, seconds: kept.seconds } : null,
  };
}

async function read({ steps }: { steps: Step[] }) {
  console.warn = () => {}; // a warning repeats account references
  const { life, kv } = memory();
  const env = { ALCHEMY_KEY: "x", ETHERSCAN_API_KEY: "x", DEFI_CACHE: kv };
  const out: unknown[] = [];
  for (const { reads, logs = [], node_logs = null, what, snapshot } of steps) {
    serve(reads, logs, node_logs);
    if (what === "alert") out.push({ ...(await cron.liveLendingHealth(env, WALLET, budget)), stored: life.get("hfpos:v1") ?? null });
    else out.push(what === "alert_state" ? await alertState(env, snapshot) : await positions(env, life));
  }
  return out;
}

function health(input: Record<string, string>) {
  const amounts = Object.fromEntries(Object.entries(input).map(([key, value]) => [key, BigInt(value)]));
  return { hf: morpho.healthFactorFor(amounts) };
}

await answer(
  new Map<string, Handler>([
    ["read", read],
    ["morpho", health],
  ]),
);
