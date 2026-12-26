// Collects the metadata for one issue and normalizes it. Field lists are explicit: nothing else is kept.
import { compare, digest } from "../../lib/canonical.mjs";
import { fail } from "../../lib/errors.mjs";
import { cleanPath, line, sanitize } from "./sanitize.mjs";
import { verdict } from "./verdict.mjs";

const SHA = /^[0-9a-f]{40}$/;
const sha = (v) => (SHA.test(v ?? "") ? v : fail("unavailable", "bad_commit_in_response"));
/** GitHub accepts 65,536 characters in a body. A longer text is cut and says so. */
const MAX_BODY = 65536;
const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** Issue numbers of this repository that a text names with a keyword: { closes, refs }. */
export function links(repo, text) {
  const target = `(?:https://github\\.com/${esc(repo)}/issues/|${esc(repo)}#|(?<![\\w/-])(?:#|GH-))(\\d{1,9})\\b`;
  // [#7](address) and "issue #7" name the same thing as #7.
  const one = `(?:issues?\\s+)?\\[?(?:${target.replace("(\\d", "(?:\\d")})(?:\\]\\([^\\s)]{0,300}\\))?`;
  const list = `${one}(?:\\s*(?:,|and|&)\\s*${one})*`;
  const find = (words) => new Set([...text.matchAll(new RegExp(`\\b(?:${words})\\b:?\\s+${list}`, "gi"))].flatMap((m) => [...m[0].matchAll(new RegExp(target, "gi"))].map((x) => Number(x[1]))));
  const closes = find("close[sd]?|fix(?:e[sd])?|resolve[sd]?");
  const refs = find("refs?|references|part of|implement(?:s|ed)?|address(?:es|ed)?");
  return { closes: [...closes].sort((a, b) => a - b), refs: [...refs].filter((n) => !closes.has(n)).sort((a, b) => a - b) };
}

/** Changed paths, both sides of a rename. A path that breaks the contract form is a gap, not a silent drop. */
function filesOf(list, stated) {
  const paths = new Set();
  let odd = false;
  for (const f of list.items) for (const p of [f.filename, f.previous_filename]) {
    if (p === undefined) continue;
     
    if (typeof p !== "string" || !p || /[\u0000-\u001f\u007f\\]|^\/|(?:^|\/)\.{1,2}(?:\/|$)/.test(p)) { odd = true; continue; }
    const c = cleanPath(p);
    if (c.altered) odd = true;
    paths.add(c.path);
  }
  return { paths: [...paths].sort(compare), complete: list.complete && list.items.length === stated && !odd };
}

export async function collect(client, { issue, pull = null, required = [], artifacts = [], queue = null }) {
  const { repo } = client;
  const meta = await client.get("");
  if (String(meta.full_name).toLowerCase() !== repo.toLowerCase()) fail("refused", "repository_moved");
  if (meta.private !== false) fail("refused", "repository_not_public");
  const branch = meta.default_branch;
  if (!/^[\w./-]{1,200}$/.test(branch)) fail("unavailable", "bad_branch_name");
  const base = sha((await client.get(`/git/ref/heads/${branch}`)).object?.sha);
  const raw = await client.get(`/issues/${issue}`);
  if (raw.pull_request) fail("usage", "number_is_a_pull_request");
  const title = sanitize(raw.title, 200);
  const body = sanitize(raw.body ?? "", MAX_BODY);

  const open = await client.list("/pulls?state=open&per_page=100");
  const pulls = [];
  for (const { number } of open.items) {
    const p = await client.get(`/pulls/${number}`);
    const files = filesOf(await client.list(`/pulls/${number}/files?per_page=100`), p.changed_files);
    const text = sanitize(p.body ?? "", MAX_BODY);
    pulls.push({
      number, title: line(p.title), draft: p.draft === true, state: p.state, head_sha: sha(p.head.sha), base_sha: sha(p.base.sha), base_ref: line(p.base.ref),
      // A fork can put anything in its branch name, files and checks. A deleted fork has no repository.
      from_fork: p.head.repo?.full_name?.toLowerCase() !== repo.toLowerCase(),
      links: links(repo, `${p.title}\n${text.text}`), text_complete: !text.truncated, paths: files.paths, paths_complete: files.complete,
    });
  }
  pulls.sort((a, b) => a.number - b.number);

  const own = pull === null ? null : pulls.find((p) => p.number === pull) ?? fail("unavailable", "pull_request_not_open");
  const subject = own ? own.head_sha : base;
  const runsOf = async (commit) => {
    const list = await client.list(`/actions/runs?head_sha=${commit}&per_page=100`, "workflow_runs"), runs = [];
    for (const run of list.items) runs.push({ run, jobs: await client.list(`/actions/runs/${run.id}/jobs?filter=all&per_page=100`, "jobs") });
    return { runs, complete: list.complete };
  };
  const { runs, complete } = await runsOf(subject);
  const ci = verdict({ sha: subject, event: own ? "pull_request" : "push", required, runs, complete });
  // The merge queue tests another commit. Its result is a second verdict and never replaces the first.
  let queueCi = null;
  if (queue !== null) {
    if (!own) fail("usage", "queue_needs_a_pull_request");
    const q = await runsOf(SHA.test(queue) ? queue : fail("usage", "bad_queue_commit"));
    queueCi = verdict({ sha: queue, event: "merge_group", required, ...q });
    const branches = q.runs.map(({ run }) => run).filter((r) => r.event === "merge_group" && r.head_sha === queue).map((r) => /^gh-readonly-queue\/(.+)\/pr-(\d+)-[0-9a-f]{40}$/.exec(r.head_branch ?? ""));
    // The branch names only the pull request, and an older head of it has the same name. A merge commit names the head itself.
    // A queue that squashes or rebases leaves no such trace, so its result stays unproven.
    if (!/^[\w./-]{1,200}$/.test(own.base_ref)) fail("unavailable", "bad_branch_name");
    const target = own.base_ref === branch ? base : sha((await client.get(`/git/ref/heads/${own.base_ref}`)).object?.sha);
    const { parents } = await client.get(`/git/commits/${queue}`), loose = [];
    if (!branches.length || branches.some((m) => m?.[1] !== own.base_ref || Number(m[2]) !== pull)) loose.push("queue_commit_not_bound_to_pull_request");
    if (!Array.isArray(parents) || !parents.some((p) => p?.sha === own.head_sha)) loose.push("queue_commit_not_bound_to_head");
    // Without the current base as the other parent, the queue tested this head together with something else.
    if (queue === own.head_sha || !Array.isArray(parents) || !parents.some((p) => p?.sha === target)) loose.push("queue_commit_has_another_base");
    if (loose.length) { queueCi.gaps = [...new Set([...queueCi.gaps, ...loose])].sort(compare); if (queueCi.result === "passed") queueCi.result = "incomplete"; }
  }
  const kept = [];
  let artifactsComplete = true;
  if (artifacts.length) for (const { run } of runs) {
    const page = await client.list(`/actions/runs/${run.id}/artifacts?per_page=100`, "artifacts");
    if (!page.complete) artifactsComplete = false;
    // Only a named artifact with a digest is recorded. Its content and download link are not requested.
    for (const a of page.items) if (artifacts.includes(a.name) && a.expired === false && /^sha256:[0-9a-f]{64}$/.test(a.digest ?? "")) kept.push({ run_id: run.id, name: a.name, digest: a.digest.slice(7) });
  }
  kept.sort((a, b) => a.run_id - b.run_id || compare(a.name, b.name));

  // The repository can change while pages load. Read the moving references again.
  const again = sha((await client.get(`/git/ref/heads/${branch}`)).object?.sha);
  const headAgain = own ? sha((await client.get(`/pulls/${pull}`)).head.sha) : null;
  const src = client.sources();
  const snapshot = {
    schema: "dsi.github-snapshot.v1", repo, observed_at: src.observed_at, branch: { name: branch, sha: base },
    issue: { number: raw.number, state: raw.state, title: title.text, body: body.text, updated_at: raw.updated_at, redactions: [...new Set([...title.redactions, ...body.redactions])].sort(compare), truncated: title.truncated || body.truncated, exact: raw.title === title.text && (raw.body ?? "") === body.text },
    pull, pulls, pulls_complete: open.complete, ci, queue_ci: queueCi, artifacts: kept, artifacts_complete: artifactsComplete, artifacts_missing: [...new Set(artifacts)].filter((n) => !kept.some((a) => a.name === n)).sort(compare), moved: again !== base || (own !== null && headAgain !== own.head_sha),
    sources: src.rows.map(({ url, body: b }) => ({ url, body_sha256: b })),
  };
  return { snapshot, digest: digest(snapshot) };
}
