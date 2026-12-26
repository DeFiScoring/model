// One process of search.mjs. It prints how long each question took, and a digest of the answers.
import path from "node:path";
import { ask, render } from "../../src/assistant/ask.mjs";
import { openSources } from "../../src/assistant/sources.mjs";
import { digest } from "../../src/lib/canonical.mjs";

const { clone, repo, revision, home, questions, use_cache = true, index } = JSON.parse(process.argv[2]), NOW = "2026-06-01T00:00:00.000Z";
if (index) {
  const [{ buildIndex }, { saveIndex }] = await Promise.all([import("../../src/index/index.mjs"), import("../../src/index/store.mjs")]);
  saveIndex(path.join(home, "code-index"), buildIndex({ repo: clone, name: repo, rev: revision }));
  process.stdout.write("{}");
} else {
  const s = openSources({ clone, repo, revision, release: "none", env: { ...process.env, DSI_HOME: home }, clock: () => Date.parse(NOW), now: NOW, use_cache }), each_ms = [], answers = [];
  const ctx = { started_at: NOW, clock: () => NOW, revision_time: "2026-01-01T00:00:00.000Z", environment: { platform: process.platform, runtime: `node ${process.versions.node}`, isolation: "none", network: "unverified" } };
  for (const question of questions) {
    const t = performance.now(), a = await ask({ question, repo, revision, release: "none", as_of: null }, { source: s.source, facts: s.facts, infer: null, ctx });
    render(a); each_ms.push(performance.now() - t); answers.push(a.receipt.id);
  }
  process.stdout.write(JSON.stringify({ each_ms, answers: digest(answers), timing: s.timing, files: s.size.files, passages: s.size.passages(), peak_bytes: process.resourceUsage().maxRSS * 1024 }));
}
