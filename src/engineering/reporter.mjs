// Test reporter for replica runs: one JSON line per result. Loaded by `node --test-reporter` in the child process.
export default async function* reporter(source) {
  for await (const { type, data } of source) {
    if (type === "test:summary") yield `${JSON.stringify({ type, counts: data.counts })}\n`;
    if (type !== "test:pass" && type !== "test:fail") continue;
    const outer = data.details?.error;
    const e = outer?.cause ?? outer;
    const text = (v) => (v === undefined || v === null ? null : String(v).slice(0, 4000));
    // The error of the system can be wrapped by product code, so the chain of causes is told too.
    const causes = []; for (let c = e?.cause ?? e?.errors?.[0]; c && typeof c === "object" && causes.length < 5; c = c.cause ?? c.errors?.[0]) causes.push({ code: text(c.code), stack: text(c.stack) });
    yield `${JSON.stringify({ type, name: data.name, nesting: data.nesting, skipped: data.skip !== undefined || data.todo !== undefined, error: outer ? { name: text(e?.name), code: text(e?.code), message: text(e?.message), stack: text(e?.stack), kind: text(outer?.failureType), ...(causes.length ? { causes } : {}) } : null })}\n`;
  }
}
