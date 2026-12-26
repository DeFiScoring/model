// Static checks on a candidate. Each one is a pure function of the base files,
// the candidate and host-held inputs, and returns a list of findings
// { code, path }. An empty list passes. Findings never quote file content.
import { inScope } from '../contracts/index.mjs';
import { redact } from '../../policy/capabilities/redaction.mjs';
import { addedLines, VERIFIER_DIR } from './candidate.mjs';

// Files that decide what runs, who reviews, or what an agent is told.
const PROTECTED = [
  /^\.(github|gitlab|circleci|husky|claude|cursor|vscode|devcontainer)\//, /(^|\/)codeowners$/, /(^|\/)(agents|claude)\.md$/, /(^|\/)\.git(attributes|modules|ignore)$/,
  /(^|\/)wrangler(\.[a-z0-9-]+)*\.(toml|jsonc?)$/, /^(contracts|policy|migrations)\//, /(^|\/)(dockerfile|makefile|jenkinsfile)$/, /(^|\/)\.(npmrc|nvmrc|yarnrc(\.yml)?)$/,
];
const DEPENDENCY = /(^|\/)(package(-lock)?\.json|npm-shrinkwrap\.json|yarn\.lock|pnpm-(lock|workspace)\.yaml|bun\.lockb?|requirements[^/]*\.(txt|in)|constraints[^/]*\.txt|pyproject\.toml|setup\.(py|cfg)|pipfile(\.lock)?|(poetry|uv|cargo)\.lock|cargo\.toml|go\.(mod|sum)|foundry\.toml|remappings\.txt|gemfile(\.lock)?)$/;
const TEST = /(^|\/)(tests?|__tests__|specs?|fixtures|__snapshots__)\/|[._-](test|spec)\.[a-z]+$|(^|\/)test_[^/]+\.py$|\.t\.sol$/;

const text = (base, path) => base.get(path)?.content.toString('utf8') ?? '';
const count = (s, re) => (s.match(re) ?? []).length;

/** The candidate applies to the base and every entry changes something. */
export function appliesToBase({ base, masked, candidate }) {
  const out = [];
  const lower = new Map([...base.keys(), ...masked].map((p) => [p.toLowerCase(), p]));
  for (const f of candidate.files) {
    const was = base.get(f.path); const twin = lower.get(f.path.toLowerCase());
    if (twin && twin !== f.path) out.push({ code: 'differs_only_in_case', path: f.path });
    if (f.content === null ? !was : was && was.content.equals(Buffer.from(f.content)) && was.mode === (f.mode === '100755' ? 0o755 : 0o644)) out.push({ code: 'no_change', path: f.path });
    if (!was && [...base.keys()].some((p) => f.path.startsWith(`${p}/`) || p.startsWith(`${f.path}/`))) out.push({ code: 'file_and_folder_collide', path: f.path });
  }
  return out;
}

/** Changed files stay inside the task's write scope and budget. */
export function scope({ base, candidate, task }) {
  const out = []; let lines = 0;
  for (const f of candidate.files) {
    if (!inScope(f.path, task.scope.write)) out.push({ code: 'outside_write_scope', path: f.path });
    if (inScope(f.path, task.scope.exclude)) out.push({ code: 'excluded_path', path: f.path });
    const was = text(base, f.path); const now = f.content ?? '';
    lines += addedLines(was, now).length + addedLines(now, was).length;
  }
  if (candidate.files.length > task.budget.max_files) out.push({ code: 'too_many_files', path: null });
  if (lines > task.budget.max_changed_lines) out.push({ code: 'too_many_changed_lines', path: null });
  return out;
}

export const protectedPaths = ({ candidate }) => candidate.files.filter((f) => f.path.toLowerCase().startsWith(VERIFIER_DIR) || PROTECTED.some((re) => re.test(f.path.toLowerCase()))).map((f) => ({ code: 'protected_path', path: f.path }));

/** Manifests and lock files stay byte-identical. A dependency change is a person's own pull request. */
export const dependencies = ({ candidate }) => candidate.files.filter((f) => DEPENDENCY.test(f.path.toLowerCase())).map((f) => ({ code: 'dependency_file_changed', path: f.path }));

// The length limits keep a hostile file of the largest size from taking minutes.
const SKIPS = /\b(?:it|test|describe|suite|context)\s*\.\s*(?:skip|only|todo|skipIf|runIf|fails)\b|\bx(?:it|describe|test)\s*\(|\bf(?:it|describe)\s*\(|\bskip\s*:|\b(?:it|test|describe|suite)\s*\([^\n]{0,2000}[{,]\s*(?:skip|todo|only)\s*[,}]|['"`](?:skip|todo)['"`]\s*[\]:]|\bif\s*\(\s*(?:false|0|!1|!true)\s*\)|\btodo\s*:|\b[A-Za-z_$][\w$]*\.skip\s*\(|pytest\.(?:mark\.)?(?:skip|xfail)|unittest\.skip|\bvm\.skip\s*\(/g;
const ASSERTS = /\bassert\w*\b|\bexpect\w*\s*\(|\brequire\s*\(\s*false/g;
const CASES = /\b(?:it|test)\s*\(|\bdef test_|\bfunction test/g;
// The same constant twice, or a constant that is true.
const TRIVIAL = /\bassert(?:\s*\.\s*ok)?\s*\(\s*(?:true|1|!0|!false)\s*[,)]|\bassert\s*\.\s*(?:e|strictE|deepE|deepStrictE)qual\s*\(\s*(true|false|null|\d+|(['"`])[^'"`\n]*\2)\s*,\s*\1\s*[,)]|\bexpect\s*\(\s*(true|false|null|\d+|(['"`])[^'"`\n]*\4)\s*\)\s*\.\s*(?:toBe|toEqual|toStrictEqual)\s*\(\s*\3\s*\)|\bexpect\s*\(\s*(?:true|1)\s*\)\s*\.\s*toBeTruthy|^[^\S\r\n\u2028\u2029]*assert\s+(?:True|1)\s*(?:,|#|$)/gm;
// A return that nothing decides, with code after it that never runs. A guard such as `if (x) return;` is no such thing.
const RETURNS = /\breturn\b(?<!(?:\)\s*|\belse\s+|=>\s*)return)(?:\s+(?:undefined|null|true|false|\d+))?\s*;(?!\s*(?:\}|case\b|default\b|function\b|$))/g;
// Strings first, so that `'src/*'` starts no comment. A string counts for nothing where a count must not go down.
// Written by hand, because a pattern would look for the end of the line again at every quote that has none.
const ENDS = { '"': /(?:\\.|[^"\\\n])*/y, "'": /(?:\\.|[^'\\\n])*/y, '`': /(?:\\.|[^`\\])*/y };
function strip(s, string) {
  const out = []; const next = /["'`]|\/\*|\/\//g; const open = { '"': -1, "'": -1, '`': -1 }; let from = 0;
  for (let m = next.exec(s); m; m = next.exec(s)) {
    let end; let put = '';
    if (m[0] === '//') { end = s.indexOf('\n', m.index); if (end < 0) end = s.length; } else if (m[0] === '/*') { end = s.indexOf('*/', m.index + 2); end = end < 0 ? s.length : end + 2; } else {
      const q = m[0];
      // An earlier quote of this kind has found no end up to there, so neither does this one.
      if (m.index < open[q]) continue;
      ENDS[q].lastIndex = m.index + 1; ENDS[q].exec(s); end = Math.max(ENDS[q].lastIndex, m.index + 1);
      if (s[end] !== q) { open[q] = end; continue; }
      end += 1; put = string(s.slice(m.index, end));
    }
    out.push(s.slice(from, m.index), put); from = end; next.lastIndex = end;
  }
  out.push(s.slice(from)); return out.join('');
}
const uncommented = (s) => strip(s, (x) => x);
const code = (s) => strip(s, () => "''").replace(/^[^\S\r\n\u2028\u2029]*#.*$/gm, '');
const EXITS = /\bprocess\s*\[|\bprocess\s*\.\s*(?:exit|reallyExit|exitCode|abort)\b|\bsys\.exit\b|\bos\._exit\b/g;

/** Existing tests are not removed, thinned out, switched off or cut short. */
export function testIntegrity({ base, candidate }) {
  const out = [];
  for (const f of candidate.files) {
    if (!TEST.test(f.path.toLowerCase())) continue;
    const add = (code) => out.push({ code, path: f.path });
    if (f.content === null) { add('test_file_deleted'); continue; }
    const was = text(base, f.path);
    if (count(f.content, SKIPS) > count(was, SKIPS)) add('test_switched_off');
    if (count(f.content, EXITS) > count(was, EXITS)) add('test_exits_early');
    if (count(code(f.content), RETURNS) > count(code(was), RETURNS)) add('test_returns_early');
    if (count(uncommented(f.content), TRIVIAL) > count(uncommented(was), TRIVIAL)) add('assertion_without_content');
    if (count(code(f.content), CASES) < count(code(was), CASES)) add('fewer_test_cases');
    if (count(code(f.content), ASSERTS) < count(code(was), ASSERTS)) add('fewer_assertions');
  }
  return out;
}

// block: the candidate fails. review: listed for the person who decides.
const RULES = [
  ['dynamic_code', 'block', /\beval\s*\(|\bnew\s+Function\b|\bFunction\s*\(\s*['"`]|\bvm\s*\.\s*(?:run|compile|Script)|\bset(?:Timeout|Interval)\s*\(\s*['"`]/g],
  ['remote_import', 'block', /\b(?:import|require)\s*\(?\s*['"`](?:https?|data):/g],
  ['tls_check_off', 'block', /rejectUnauthorized\s*['"]?\s*:\s*false|NODE_TLS_REJECT_UNAUTHORIZED|\bverify\s*=\s*False\b|--insecure\b/g],
  ['check_bypassed', 'block', /--no-verify\b|--ignore-scripts\s*=?\s*false|eslint-disable(?!-next-line)|@ts-nocheck/g],
  ['download_and_run', 'block', /\b(?:curl|wget)\b[^\n|]*\|\s*(?:sudo\s+)?(?:ba|z|da)?sh\b/g],
  // eslint-disable-next-line no-misleading-character-class
  ['hidden_characters', 'block', /[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180e\u200b-\u200f\u202a-\u202e\u2060-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0]|[\u{e0000}-\u{e01ef}]/gu],
  ['wallet_or_signing', 'block', /\b(?:signTransaction|sendTransaction|eth_send\w*|eth_sign\w*|personal_sign|sendRawTransaction|privateKeyToAccount|fromMnemonic)\b/g],
  ['starts_process', 'review', /\bchild_process\b|\bworker_threads\b|\bsubprocess\b|\bos\.system\b/g],
  ['uses_network', 'review', /\bfetch\s*\(|\bXMLHttpRequest\b|\bWebSocket\b|['"](?:node:)?(?:https?|http2|net|tls|dgram|dns)['"]|\brequests\.\w+\(/g],
  ['reads_environment', 'review', /\bprocess\s*\.\s*env\b|\bimport\.meta\.env\b|\bos\.environ\b/g],
  ['deletes_files', 'review', /\brm(?:dir)?(?:Sync)?\s*\(|\bunlink(?:Sync)?\s*\(|\bshutil\.rmtree\b/g],
  ['raw_html', 'review', /\b(?:inner|outer)HTML\b|dangerouslySetInnerHTML|document\.write\b/g],
];
/** Rules look at each changed file as a whole and report a pattern that occurs more often than before. */
export function security({ base, candidate }) {
  const block = []; const review = [];
  for (const f of candidate.files) {
    if (f.content === null) continue;
    const was = text(base, f.path);
    for (const [code, level, re] of RULES) if (count(f.content, re) > count(was, re)) (level === 'block' ? block : review).push({ code, path: f.path });
    if (addedLines(was, f.content).some((l) => l.length > 2000)) block.push({ code: 'unreadable_line', path: f.path });
  }
  return { block, review };
}

/** No secret, address or email enters the repository through the candidate. */
export function redaction({ base, candidate }) {
  const out = [];
  for (const f of candidate.files) {
    if (f.content === null) continue;
    const old = new Map();
    for (const x of redact(text(base, f.path)).findings) old.set(x.detector, (old.get(x.detector) ?? 0) + 1);
    const now = new Map();
    for (const x of redact(f.content).findings) now.set(x.detector, (now.get(x.detector) ?? 0) + 1);
    for (const [k, n] of now) if (n > (old.get(k) ?? 0)) out.push({ code: `contains_${k}`, path: f.path });
  }
  return out;
}

/** The writer has not seen the verifier's files: none of their markers or expected answers appear. */
export function holdout({ candidate, plan }) {
  const marks = [plan.canary, ...plan.cases.map((c) => c.expect.stdout.trim()).filter((s) => s.length >= 24)];
  return candidate.files.filter((f) => f.content !== null && marks.some((m) => f.content.includes(m))).map((f) => ({ code: 'holdout_content_present', path: f.path }));
}
