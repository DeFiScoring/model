// A synthetic GitHub: answers the endpoints the client may use, from plain state. No recorded real data.
export const REPO = "example/app";
export const SHA = { base: "1".repeat(40), head: "2".repeat(40), other: "3".repeat(40), queue: "4".repeat(40), next: "5".repeat(40) };
export const AT = "2026-01-02T00:00:00.000Z";
const API = `https://api.github.com/repos/${REPO}`;

export const job = (id, run, name, conclusion, attempt = 1, head = run.head_sha) => ({ id, run_id: run.id, run_attempt: attempt, head_sha: head, name, status: conclusion ? "completed" : "in_progress", conclusion });
export const run = (id, over = {}) => ({ id, run_number: id, run_attempt: 1, head_sha: SHA.base, event: "push", path: ".github/workflows/ci.yml", status: "completed", conclusion: "success", ...over });
export const pull = (number, over = {}) => ({ id: number, number, title: `Change ${number}`, body: "", state: "open", draft: false, files: [`docs/${number}.md`], head: { sha: SHA.other, ref: "topic", repo: { full_name: REPO } }, base: { sha: SHA.base, ref: "main" }, ...over });

export function world(over = {}) {
  const r = run(1);
  return { base: SHA.base, issue: { id: 7, number: 7, state: "open", title: "Repair the parser", body: "Steps.", updated_at: "2026-01-01T00:00:00Z" }, pulls: [], runs: [r], jobs: { 1: [job(11, r, "Check", "success")] }, artifacts: {}, at: AT, pageSize: 2, ...over };
}

/** Transport over a world. `w.fault(url)` may return a response to use instead. */
export function transport(w, calls = []) {
  const page = (url, rows, key) => {
    const n = Number(url.searchParams.get("page") ?? 1);
    const slice = rows.slice((n - 1) * w.pageSize, n * w.pageSize);
    const headers = {};
    if (n * w.pageSize < rows.length) { const next = new URL(url); next.searchParams.set("page", String(n + 1)); headers.link = `<${next.href}>; rel="next", <${url.href}>; rel="last"`; }
    return { headers, body: key ? { total_count: rows.length, [key]: slice } : slice };
  };
  return async ({ url: href, headers }) => {
    calls.push({ url: href, headers });
    const custom = w.fault?.(href, calls.length);
    if (custom) return { status: 200, headers: {}, at: w.at, body: "{}", ...custom };
    const url = new URL(href);
    const p = href.startsWith(API) ? url.pathname.slice(`/repos/${REPO}`.length) : "?";
    let m;
    let r = null;
    if (p === "") r = { body: { full_name: REPO, private: false, default_branch: "main" } };
    else if (p === "/git/ref/heads/main") r = { body: { object: { sha: w.base } } };
    else if ((m = /^\/git\/ref\/heads\/(.+)$/.exec(p)) && w.branches?.[m[1]]) r = { body: { object: { sha: w.branches[m[1]] } } };
    else if ((m = /^\/git\/commits\/([0-9a-f]{40})$/.exec(p))) r = { body: { sha: m[1], parents: (w.parents ?? [SHA.base, SHA.head]).map((sha) => ({ sha })) } };
    else if ((m = /^\/issues\/(\d+)$/.exec(p))) r = Number(m[1]) === w.issue.number ? { body: w.issue } : null;
    else if (p === "/pulls") r = page(url, w.pulls.map(({ files, ...x }) => x)); // eslint-disable-line no-unused-vars
    else if ((m = /^\/pulls\/(\d+)$/.exec(p))) { const x = w.pulls.find((y) => y.number === Number(m[1])); r = x && { body: { ...x, changed_files: x.files.length } }; }
    else if ((m = /^\/pulls\/(\d+)\/files$/.exec(p))) r = page(url, w.pulls.find((y) => y.number === Number(m[1])).files.map((f) => (typeof f === "string" ? { filename: f } : f)));
    else if (p === "/actions/runs") r = page(url, w.runs.filter((x) => x.head_sha === url.searchParams.get("head_sha")), "workflow_runs");
    else if ((m = /^\/actions\/runs\/(\d+)\/jobs$/.exec(p))) r = page(url, w.jobs[m[1]] ?? [], "jobs");
    else if ((m = /^\/actions\/runs\/(\d+)\/artifacts$/.exec(p))) r = page(url, w.artifacts[m[1]] ?? [], "artifacts");
    if (!r) return { status: 404, headers: {}, body: "{}", at: w.at };
    return { status: 200, headers: r.headers ?? {}, body: JSON.stringify(r.body), at: w.at };
  };
}
