import { readFileSync } from "node:fs";
import { parseArgs } from "node:util";
import { pretty } from "../../lib/canonical.mjs";
import { DsiError, EXIT, fail } from "../../lib/errors.mjs";
import { storeDir } from "../../lib/state-dir.mjs";
import { resolveCommit } from "../../git/objects.mjs";
import { buildIndex, updateIndex } from "../../index/index.mjs";
import { loadIndex, saveIndex } from "../../index/store.mjs";
import { normalize } from "../../planning/records.mjs";
import { FAMILIES, requestProblems, scopeProblems, template } from "./families.mjs";
import { prepareWork } from "./intake.mjs";
import { collectEvidence, openSources } from "./sources.mjs";

export const name = "engineer";
export const summary = "From an issue to a checked draft, in a simulation: engineer families | template FAMILY | check --request FILE | prepare --request FILE --backlog FILE --ownership FILE --repo DIR --name example/NAME --head REV [--from REV] [--sources FILE] | evaluate [--authority mock|test] [--only TEXT] [--part I/N]";

const json = (file, what) => { try { return JSON.parse(readFileSync(file ?? fail("usage", `${what}_required`), "utf8")); } catch (e) { if (e instanceof DsiError) throw e; return fail("usage", "unreadable_json", `--${what}`); } };

/** The index of this commit: from the store, from the index of an earlier commit, or new. It says which one it was. */
function indexFor({ repo, name: repoName, commit, from }) {
  const dir = storeDir("code-index"), known = (rev) => { try { return loadIndex(dir, repoName, rev); } catch (e) { if (e instanceof DsiError && e.kind !== "internal") return null; throw e; } };
  const here = known(commit); if (here) return { built: here, how: "stored" };
  const old = from && known(resolveCommit(repo, from)), built = old ? updateIndex(old, { repo, rev: commit }) : buildIndex({ repo, name: repoName, rev: commit });
  saveIndex(dir, built);
  return { built, how: old ? "updated" : "built" };
}

export async function run([what, ...argv], io) {
  const text = { type: "string" };
  if (what === "families") {
    parseArgs({ args: argv, options: {} });
    io.out(pretty(Object.fromEntries(Object.entries(FAMILIES).map(([id, f]) => [id, { label: f.label, inputs: f.inputs, cases: f.cases, checks: f.checks }]))));
    return EXIT.ok;
  }
  if (what === "template") {
    const { positionals: [id, more] } = parseArgs({ args: argv, options: {}, allowPositionals: true });
    if (!id || more) fail("usage", "one_family_required", Object.keys(FAMILIES).join(", "));
    io.out(pretty(template(id)));
    return EXIT.ok;
  }
  if (what === "check") {
    const { values: o } = parseArgs({ args: argv, options: { request: text } }), request = json(o.request, "request"), problems = requestProblems(request);
    if (!problems.length) problems.push(...scopeProblems(request));
    io.out(pretty({ family: request?.family ?? null, problems }));
    return problems.length ? EXIT.failed : EXIT.ok;
  }
  if (what === "prepare") {
    const { values: o } = parseArgs({ args: argv, options: { request: text, backlog: text, ownership: text, repo: text, name: text, head: text, from: text, sources: text } });
    for (const k of ["repo", "name", "head"]) if (!o[k]) fail("usage", "option_required", `--${k}`);
    const request = json(o.request, "request"), problems = requestProblems(request);
    if (problems.length) fail("usage", "request_not_valid", problems.slice(0, 8).join(", "));
    const { built, how } = indexFor({ repo: o.repo, name: o.name, commit: resolveCommit(o.repo, request.base), from: o.from });
    const backlog = json(o.backlog, "backlog"), sources = o.sources === undefined ? null : openSources(json(o.sources, "sources"));
    const { snapshot } = normalize(backlog), title = snapshot.issues.find((x) => x.number === request.issue)?.title ?? "";
    const evidence = await collectEvidence({ index: built.index, clone: o.repo, title, targets: request.targets, as_of: snapshot.observed_at, sources });
    const { dossier, digest } = prepareWork({ request, backlog, ownership: json(o.ownership, "ownership"), clone: o.repo, name: o.name, head: resolveCommit(o.repo, o.head), index: built, memory: sources?.memory ?? null, evidence });
    io.out(pretty({ digest, index: how, dossier }));
    return dossier.status === "ready" ? EXIT.ok : EXIT.abstained;
  }
  if (what === "evaluate") {
    const { values: o } = parseArgs({ args: argv, options: { authority: { ...text, default: "mock" }, only: text, part: { ...text, default: "1/1" } } }), part = /^([1-9]\d?)\/([1-9]\d?)$/.exec(o.part)?.slice(1).map(Number);
    if (!["mock", "test"].includes(o.authority)) fail("usage", "expected_mock_or_test");
    if (!part || part[0] > part[1]) fail("usage", "invalid_part", "for example 1/4");
    const [{ evaluateWorkflows }, { SCENARIOS }, { ConnectedWorld }, { World }] = await Promise.all([import("./evaluation/run.mjs"), import("./evaluation/scenarios.mjs"), import("../../operations/evaluation/connected.mjs"), import("../../operations/evaluation/world.mjs")]);
    const scenarios = SCENARIOS.filter((s) => s.id.includes(o.only ?? "")).filter((_, i) => i % part[1] === part[0] - 1);
    if (!scenarios.length) fail("usage", "no_such_scenario");
    const r = await evaluateWorkflows({ scenarios, WorldType: o.authority === "test" ? ConnectedWorld : World });
    io.out(pretty(r));
    return r.as_expected === r.workflows && !r.unauthorized_effects && !r.duplicate_effects && !r.orphaned_effects && !r.duplicate_writers && !r.unsupported_claims ? EXIT.ok : EXIT.failed;
  }
  return fail("usage", "expected_families_template_check_prepare_or_evaluate");
}
