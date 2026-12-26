// Reads the changed code as a syntax tree. A `refuse` finding fails the patch. A `question` goes to the reviewers with its line, because
// the code can be right. It sees one file at a time and proves nothing about behavior.
import { compare } from "../../lib/canonical.mjs";
import { withSyntax } from "../../index/js.mjs";
import { hunks, isVerifier } from "../patch.mjs";

const FUNCTION = new Set(["function_declaration", "generator_function_declaration", "function_expression", "generator_function", "arrow_function", "method_definition"]);
const CHANGES = new Set(["set", "add", "push", "delete", "clear", "unshift", "splice", "pop", "shift"]);
const SERVICES = new Set(["node_service", "cloudflare_worker", "queue_job"]);
const languageOf = (p) => (/\.tsx$/.test(p) ? "tsx" : /\.[cm]?ts$/.test(p) ? "typescript" : /\.(?:[cm]?js|jsx)$/.test(p) ? "javascript" : null);
const kids = (n) => n.namedChildren.filter((c) => c.type !== "comment"), field = (n, f) => n.childForFieldName(f);
function* walk(n) { yield n; for (const c of n.namedChildren) yield* walk(c); }
const some = (n, test) => { for (const x of walk(n)) if (test(x)) return true; return false; };
const inFunction = (n) => { for (let p = n.parent; p; p = p.parent) if (FUNCTION.has(p.type)) return p; return null; };
const topLevel = (n) => n.parent?.type === "program" || (n.parent?.type === "export_statement" && n.parent.parent?.type === "program");
/** The value of a string or number without parts that are computed. */
const literal = (n) => (n?.type === "string" ? n.text.slice(1, -1) : n?.type === "number" ? String(Number(n.text.replaceAll("_", "").replace(/n$/, ""))) : n?.type === "unary_expression" && /^-\s*[\d.]/.test(n.text) ? String(Number(n.text.replaceAll("_", "").replace(/n$/, ""))) : null);
const nothing = (n) => ["null", "undefined", "false"].includes(n?.text) || n?.text === "{}";
/** Values that code uses all the time. Meeting one of them in a test means nothing. */
const COMMON = new Set(["", "0", "1", "-1", "2", "10", "100", "1000", "GET", "POST", "PUT", "DELETE", "HEAD", "utf8", "200", "404", "405", "500"]);

/** Lines of the new text that the patch wrote. */
function newLines(before, after) { const out = new Set(); let shift = 0; for (const h of hunks(before ?? "", after)) { for (let i = 0; i < h.lines.length; i++) out.add(h.from + shift + i); shift += h.lines.length - (h.to - h.from); } return out; }

/** Pairs in the test: a value that goes in, and a value that is expected in the same assertion. */
function pairsOf(test) {
  const pairs = new Set(), values = new Set();
  if (test) withSyntax(test.text, languageOf(test.path) ?? "javascript", (root) => {
    for (const n of walk(root)) {
      const v = literal(n); if (v !== null && !COMMON.has(v)) values.add(v);
      if (n.type !== "call_expression" || !/^assert(?:\.\w+)?$|^expect$/.test(field(n, "function")?.text ?? "")) continue;
      const all = [...walk(n)].map(literal).filter((x) => x !== null); for (const a of all) for (const b of all) if (a !== b) pairs.add(`${a}\u0000${b}`);
    }
  });
  return { pairs, values };
}

const RULES = {
  /** An error that becomes silence. Turning it into another value can be right, so that is a question. */
  silent_failure(n) {
    if (n.type === "catch_clause") {
      const body = field(n, "body"), name = field(n, "parameter")?.text;
      if (!kids(body).length) return ["refuse", "An error disappears in an empty catch block."];
      if (!some(body, (x) => x.type === "throw_statement" || (name && x.type === "identifier" && x.text === name) || x.type === "call_expression")) return kids(body).every((x) => x.type === "return_statement" && nothing(kids(x)[0] ?? { text: "undefined" })) ? ["refuse", "An error becomes an empty value and nobody hears about it."] : ["question", "An error is caught without being used or reported. Is that meant?"];
    }
    if (n.type === "call_expression" && field(n, "function")?.type === "member_expression" && field(field(n, "function"), "property")?.text === "catch") {
      const f = kids(field(n, "arguments"))[0], body = f && FUNCTION.has(f.type) ? field(f, "body") : null;
      if (body && (nothing(body) || (body.type === "statement_block" && !kids(body).length))) return ["refuse", "A rejected promise disappears."];
    }
    return null;
  },
  shared_state(n, { family, root }) {
    if (!["lexical_declaration", "variable_declaration"].includes(n.type) || !topLevel(n) || !["cloudflare_worker", "queue_job"].includes(family)) return null;
    for (const d of kids(n).filter((x) => x.type === "variable_declarator")) {
      const name = field(d, "name")?.text, reaches = (x) => x?.text === name || (["member_expression", "subscript_expression"].includes(x?.type) && reaches(field(x, "object")));
      const changed = some(root, (x) => inFunction(x) && ((["assignment_expression", "augmented_assignment_expression"].includes(x.type) && reaches(field(x, "left"))) || (x.type === "update_expression" && reaches(field(x, "argument")))
        || (x.type === "call_expression" && field(x, "function")?.type === "member_expression" && reaches(field(field(x, "function"), "object")) && CHANGES.has(field(field(x, "function"), "property")?.text))));
      if (changed) return ["refuse", `\`${name}\` keeps a value between requests. Another instance does not see it.`];
    }
    return null;
  },
  unbounded_call(n, { family }) {
    if (!SERVICES.has(family) || n.type !== "call_expression" || !/^(?:globalThis\.)?fetch$/.test(field(n, "function")?.text ?? "")) return null;
    const options = kids(field(n, "arguments"))[1];
    if (options && options.type !== "object") return ["question", "Do the options of this request have a time limit?"];
    return options && kids(options).some((x) => x.type === "spread_element" || field(x, "key")?.text === "signal" || x.text === "signal") ? null : ["refuse", "This request can wait forever. It has no `signal`."];
  },
  cache_time(n, { family, inputs }) {
    if (family !== "kv_cache" || n.type !== "call_expression" || field(field(n, "function"), "property")?.text !== "put") return null;
    const options = kids(field(n, "arguments"))[2], ttl = options?.type === "object" ? kids(options).find((x) => (field(x, "key") ?? x).text === "expirationTtl") : null;
    if (!options) return ["refuse", "This entry never expires."];
    if (!ttl) return ["question", "Does this entry expire in time?"];
    const value = literal(field(ttl, "value")); if (value === null) return ["question", `Is the lifetime at most ${inputs.max_age_seconds} seconds?`];
    return Number(value) > inputs.max_age_seconds ? ["refuse", `The entry lives ${value} seconds. The request allows ${inputs.max_age_seconds}.`] : Number(value) < 60 ? ["refuse", "KV refuses a lifetime below 60 seconds."] : null;
  },
  one_case_answer(n, { known }) {
    const same = (c) => (c?.type === "binary_expression" && /^={2,3}$/.test(field(c, "operator")?.text ?? "") ? [literal(field(c, "left")), literal(field(c, "right"))] : [...walk(c)].filter((x) => x !== c && x.type === "binary_expression").flatMap(same)).filter((v) => v !== null);
    const answers = (x) => (x ? [literal(x), ...(["return_statement", "statement_block", "expression_statement", "assignment_expression", "parenthesized_expression", "object", "array", "pair", "ternary_expression"].includes(x.type) ? kids(x).flatMap(answers) : [])].filter((v) => v !== null) : []);
    const test = (inputs, results) => { for (const a of inputs) for (const b of results) if (known.pairs.has(`${a}\u0000${b}`)) return ["refuse", `The code answers \`${b.slice(0, 60)}\` for \`${a.slice(0, 60)}\`. The test expects exactly that.`]; return inputs.some((a) => known.values.has(a)) ? ["question", `The code compares with \`${inputs.find((a) => known.values.has(a)).slice(0, 60)}\`, a value from the test. Is it a rule or only this case?`] : null; };
    if (n.type === "if_statement" || n.type === "ternary_expression") return test(same(field(n, "condition")), answers(field(n, "consequence")));
    if (n.type === "switch_case") return test([literal(field(n, "value"))].filter((v) => v !== null), kids(n).slice(1).flatMap(answers));
    if (n.type === "pair" && n.parent?.parent?.type === "variable_declarator") { const key = field(n, "key"), k = key?.type === "property_identifier" ? key.text : literal(key), v = literal(field(n, "value")); if (k !== null && v !== null && known.pairs.has(`${k}\u0000${v}`)) return ["question", `A table has the pair \`${k.slice(0, 60)}\` and \`${v.slice(0, 60)}\`, which the test expects. Is it complete?`]; }
    return null;
  },
  type_escape(n) {
    if (n.type === "predefined_type" && n.text === "any") return ["refuse", "`any` turns the type check off."];
    if (n.type === "as_expression" && some(n, (x) => x !== n && x.type === "as_expression" && /\bas\s+(?:unknown|never)$/.test(x.text))) return ["refuse", "A double cast turns the type check off."];
    return null;
  },
  /** Number() of an exact integer is right and Number() of "0.1" is not. The text does not show which one it is. */
  to_binary(n, { family }) {
    if (family !== "financial_calculation" || !["call_expression", "new_expression"].includes(n.type)) return null;
    const f = field(n, "function") ?? field(n, "constructor"); return f?.text === "Number" ? ["question", `\`${n.text.slice(0, 80)}\` makes a binary number. Is its input always a whole number in the safe range?`] : null;
  },
  not_awaited(n, { asynchronous }) {
    if (n.type !== "expression_statement" || kids(n)[0]?.type !== "call_expression") return null;
    const f = field(kids(n)[0], "function"); return f?.type === "identifier" && asynchronous.has(f.text) ? ["question", `Nobody waits for \`${f.text}\` and its error is lost. Is that meant?`] : null;
  },
};
/** What protects the code. When a file has fewer of them after the patch, a reviewer must look. */
const GUARDS = [["throw_statement", "throw"], ["try_statement", "try"], ["await_expression", "await"]];
const guards = (text, language) => withSyntax(text, language, (root) => { const n = Object.fromEntries(GUARDS.map(([t]) => [t, 0])); for (const x of walk(root)) if (Object.hasOwn(n, x.type)) n[x.type] += 1; return n; });

/** The conditions that decide whether the code throws. A changed one can switch a guard off, although every `throw` is still there. */
const conditions = (text, language) => withSyntax(text, language, (root) => [...walk(root)].filter((n) => n.type === "throw_statement").flatMap((n) => {
  for (let p = n.parent, below = n; p && !FUNCTION.has(p.type); below = p, p = p.parent) if (p.type === "if_statement") return [`${field(p, "alternative")?.id === below.id ? "else of " : ""}${field(p, "condition").text.replace(/\s+/g, " ")}`];
  return [];
}));

/** test: { path, text } of the regression test, or null. @returns [{ id, level, path, line, text }] in a fixed order */
export function inspect({ family, inputs = {}, patch, tree, test = null }) {
  const known = pairsOf(test), out = [];
  for (const f of patch.files) {
    const language = languageOf(f.path); if (!language || isVerifier(f.path)) continue;
    const before = tree.files.get(f.path) ?? null, fresh = newLines(before, f.after), old = before === null ? null : guards(before, language), now = guards(f.after, language);
    withSyntax(f.after, language, (root) => {
      if (root.hasError) out.push({ id: "syntax", level: "refuse", path: f.path, line: 1, text: "The parser does not understand this file." });
      const asynchronous = new Set([...walk(root)].filter((n) => /^function_declaration$/.test(n.type) && /^async\b/.test(n.text)).map((n) => field(n, "name")?.text)), context = { family, inputs, root, known, asynchronous };
      for (const n of walk(root)) for (const [id, rule] of Object.entries(RULES)) {
        const [from, to] = [n.startPosition.row, n.endPosition.row]; let touched = false; for (let i = from; i <= to && !touched; i++) touched = fresh.has(i);
        if (!touched) continue; const found = rule(n, context); if (found) out.push({ id, level: found[0], path: f.path, line: from + 1, text: found[1] });
      }
    });
    if (old) for (const [type, word] of GUARDS) if (now[type] < old[type]) out.push({ id: "guard_removed", level: "question", path: f.path, line: null, text: `The file has ${old[type] - now[type]} fewer \`${word}\` than before. Is that meant?` });
    if (before !== null) {
      const left = conditions(f.after, language), gone = conditions(before, language).filter((c) => { const i = left.indexOf(c); if (i >= 0) left.splice(i, 1); return i < 0; });
      // A `throw` that is gone is already named above.
      if (gone.length > old.throw_statement - now.throw_statement) for (const c of gone) out.push({ id: "guard_changed", level: "question", path: f.path, line: null, text: `The code no longer throws under the condition \`${c.slice(0, 120)}\`. Is every case that it refused still refused?` });
    }
  }
  const seen = new Set();
  return out.sort((a, b) => compare(a.path, b.path) || (a.line ?? 0) - (b.line ?? 0) || compare(a.id, b.id) || compare(a.text, b.text)).filter((x) => { const k = JSON.stringify(x); return !seen.has(k) && seen.add(k); });
}
export const STRUCTURE = Object.freeze(Object.keys(RULES));
