//! Static checks on a candidate. Each one is a pure function of the base files, the candidate and inputs of the host.
//! An empty list passes. Findings never quote file content.
use crate::Finding;
use crate::candidate::{Candidate, VERIFIER_DIR, added_lines};
use crate::pattern::{Pattern, after, line_end, regex, space, word};
use crate::verify::Plan;
use dsi_contracts::contract::in_scope;
use dsi_isolation::tree::Files;
use dsi_policy::redaction::redact;
use dsi_policy::shapes::strings;
use regex::Regex;
use serde_json::Value;
use std::borrow::Cow;
use std::collections::{BTreeMap, HashMap};
use std::sync::LazyLock;

/// What a check can look at.
pub struct Input<'a> {
    /// The files of the pinned commit.
    pub base: &'a Files,
    /// Names of its files that were left out because they look like credentials.
    pub masked: &'a [String],
    /// The patch.
    pub candidate: &'a Candidate,
    /// The valid task.
    pub task: &'a Value,
}
type Found = Vec<Finding>;

// Files that decide what runs, who reviews, or what an agent is told.
static PROTECTED: LazyLock<Regex> = LazyLock::new(|| {
    regex(concat!(
        r"^\.(?:github|gitlab|circleci|husky|claude|cursor|vscode|devcontainer)/|(?:^|/)codeowners$|(?:^|/)(?:agents|claude)\.md$",
        r"|(?:^|/)\.git(?:attributes|modules|ignore)$|(?:^|/)wrangler(?:\.[a-z0-9-]+)*\.(?:toml|jsonc?)$|^(?:contracts|policy|migrations)/",
        r"|(?:^|/)(?:dockerfile|makefile|jenkinsfile)$|(?:^|/)\.(?:npmrc|nvmrc|yarnrc(?:\.yml)?)$"
    ))
});
static DEPENDENCY: LazyLock<Regex> = LazyLock::new(|| {
    regex(concat!(
        r"(?:^|/)(?:package(?:-lock)?\.json|npm-shrinkwrap\.json|yarn\.lock|pnpm-(?:lock|workspace)\.yaml|bun\.lockb?|requirements[^/]*\.(?:txt|in)",
        r"|constraints[^/]*\.txt|pyproject\.toml|setup\.(?:py|cfg)|pipfile(?:\.lock)?|(?:poetry|uv|cargo)\.lock|cargo\.toml|go\.(?:mod|sum)|foundry\.toml",
        r"|remappings\.txt|gemfile(?:\.lock)?)$"
    ))
});
static TEST: LazyLock<Regex> =
    LazyLock::new(|| regex(r"(?:^|/)(?:tests?|__tests__|specs?|fixtures|__snapshots__)/|[._-](?:test|spec)\.[a-z]+$|(?:^|/)test_[^/]+\.py$|\.t\.sol$"));

fn text<'a>(base: &'a Files, path: &str) -> Cow<'a, str> {
    base.get(path).map_or(Cow::Borrowed(""), |f| String::from_utf8_lossy(&f.content))
}
fn by_path(c: &Candidate, code: &'static str, hit: impl Fn(&str) -> bool) -> Found {
    c.files().iter().filter(|f| hit(&f.path.to_lowercase())).map(|f| Finding::new(code, Some(&f.path))).collect()
}

/// The candidate applies to the base and every entry changes something.
#[must_use]
pub fn applies_to_base(i: &Input) -> Found {
    let mut out = vec![];
    let lower: HashMap<String, &String> = i.base.keys().chain(i.masked).map(|p| (p.to_lowercase(), p)).collect();
    for f in i.candidate.files() {
        let mut add = |code| out.push(Finding::new(code, Some(&f.path)));
        let was = i.base.get(&f.path);
        if lower.get(&f.path.to_lowercase()).is_some_and(|twin| **twin != f.path) {
            add("differs_only_in_case");
        }
        let same = match (&f.now, was) {
            (None, was) => was.is_none(),
            (Some((c, x)), Some(w)) => w.content == c.as_bytes() && w.mode == if *x { 0o755 } else { 0o644 },
            (Some(_), None) => false,
        };
        if same {
            add("no_change");
        }
        let below = |a: &str, b: &str| a.strip_prefix(b).is_some_and(|r| r.starts_with('/'));
        if was.is_none() && i.base.keys().any(|p| below(&f.path, p) || below(p, &f.path)) {
            add("file_and_folder_collide");
        }
    }
    out
}

/// Changed files stay inside the write scope and the budget of the task.
#[must_use]
pub fn scope(i: &Input) -> Found {
    let mut out = vec![];
    let mut lines = 0;
    // The task is valid, so both are lists. Without one nothing is in scope.
    let write = strings(&i.task["scope"]["write"]).unwrap_or_default();
    let exclude = strings(&i.task["scope"]["exclude"]);
    for f in i.candidate.files() {
        if !in_scope(&f.path, &write) {
            out.push(Finding::new("outside_write_scope", Some(&f.path)));
        }
        if exclude.as_ref().is_none_or(|e| in_scope(&f.path, e)) {
            out.push(Finding::new("excluded_path", Some(&f.path)));
        }
        let was = text(i.base, &f.path);
        let now = f.now.as_ref().map_or("", |(c, _)| c);
        lines += added_lines(&was, now).len() + added_lines(now, &was).len();
    }
    let most = |k: &str| i.task["budget"][k].as_u64().unwrap_or(0);
    if i.candidate.files().len() as u64 > most("max_files") {
        out.push(Finding::new("too_many_files", None));
    }
    if lines as u64 > most("max_changed_lines") {
        out.push(Finding::new("too_many_changed_lines", None));
    }
    out
}

/// Files that decide what runs or who reviews stay as they are.
#[must_use]
pub fn protected_paths(i: &Input) -> Found {
    by_path(i.candidate, "protected_path", |p| p.starts_with(VERIFIER_DIR) || PROTECTED.is_match(p))
}
/// Manifests and lock files stay as they are. A dependency change is a person's own pull request.
#[must_use]
pub fn dependencies(i: &Input) -> Found {
    by_path(i.candidate, "dependency_file_changed", |p| DEPENDENCY.is_match(p))
}

// ---------------------------------------------------------------- tests
/// Tests that are switched off. The calls with an option list are looked at apart, see [`skips`].
static SKIPS: LazyLock<Pattern> = LazyLock::new(|| {
    Pattern::new(concat!(
        r"\b(?:it|test|describe|suite|context)\s*\.\s*(?:skip|only|todo|skipIf|runIf|fails)\b|\bx(?:it|describe|test)\s*\(|\bf(?:it|describe)\s*\(|\bskip\s*:",
        r#"|['"`](?:skip|todo)['"`]\s*[\]:]|\bif\s*\(\s*(?:false|0|!1|!true)\s*\)|\btodo\s*:|\b[A-Za-z_$][0-9A-Za-z_$]*\.skip\s*\("#,
        r"|pytest\.(?:mark\.)?(?:skip|xfail)|unittest\.skip|\bvm\.skip\s*\("
    ))
});
static CALL: LazyLock<Pattern> = LazyLock::new(|| Pattern::new(r"\b(?:it|test|describe|suite)\s*\("));
static OPTION: LazyLock<Pattern> = LazyLock::new(|| Pattern::new(r"[{,]\s*(?:skip|todo|only)\s*[,}]"));
/// How far behind the name of a call an option can stand, on the same line.
const NEAR: usize = 2000;

/// Line and column of places that are asked for in rising order. A column counts UTF-16 units.
struct Place<'a> {
    s: &'a str,
    at: usize,
    line: usize,
    column: usize,
}
impl Place<'_> {
    fn of(&mut self, to: usize) -> (usize, usize) {
        for c in self.s[self.at..to].chars() {
            (self.line, self.column) = if c == '\n' { (self.line + 1, 0) } else { (self.line, self.column + c.len_utf16()) };
        }
        self.at = to;
        (self.line, self.column)
    }
}
fn skips(s: &str) -> usize {
    let start = || Place { s, at: 0, line: 0, column: 0 };
    let mut place = start();
    let mut options = vec![];
    let mut at = 0;
    while let Some((from, to)) = OPTION.next(s, at) {
        options.push((place.of(from), from, to));
        at = after(s, from);
    }
    let mut place = start();
    // The last option near a call, if there is one.
    let mut call = |mut at: usize| loop {
        let (from, open) = CALL.next(s, at)?;
        let (line, column) = place.of(open);
        let n = options.partition_point(|(p, _, _)| *p <= (line, column + NEAR));
        match n.checked_sub(1).and_then(|i| options.get(i)) {
            Some((p, _, to)) if *p >= (line, column) => return Some((from, *to)),
            _ => at = after(s, from),
        }
    };
    let (mut n, mut at) = (0, 0);
    let (mut a, mut b) = (SKIPS.next(s, 0), call(0));
    loop {
        // Never two at the same place.
        let end = match (a, b) {
            (Some(x), Some(y)) => {
                if x.0 < y.0 {
                    x.1
                } else {
                    y.1
                }
            }
            (Some(x), None) | (None, Some(x)) => x.1,
            (None, None) => return n,
        };
        n += 1;
        at = end.max(at);
        if a.is_some_and(|x| x.0 < at) {
            a = SKIPS.next(s, at);
        }
        if b.is_some_and(|x| x.0 < at) {
            b = call(at);
        }
    }
}

static ASSERTS: LazyLock<Pattern> = LazyLock::new(|| Pattern::new(r"\bassert\w*\b|\bexpect\w*\s*\(|\brequire\s*\(\s*false"));
static CASES: LazyLock<Pattern> = LazyLock::new(|| Pattern::new(r"\b(?:it|test)\s*\(|\bdef test_|\bfunction test"));
static EXITS: LazyLock<Pattern> =
    LazyLock::new(|| Pattern::new(r"\bprocess\s*\[|\bprocess\s*\.\s*(?:exit|reallyExit|exitCode|abort)\b|\bsys\.exit\b|\bos\._exit\b"));

/// A constant that is true, or the same constant twice.
static TRIVIAL: LazyLock<Pattern> = LazyLock::new(|| {
    let one = r#"(true|false|null|\d+|"[^'"`\n]*"|'[^'"`\n]*'|`[^'"`\n]*`)"#;
    let p = format!(
        concat!(
            r"\bassert(?:\s*\.\s*ok)?\s*\(\s*(?:true|1|!0|!false)\s*[,)]",
            r"|\bassert\s*\.\s*(?:e|strictE|deepE|deepStrictE)qual\s*\(\s*{0}\s*,\s*{0}\s*[,)]",
            r"|\bexpect\s*\(\s*{0}\s*\)\s*\.\s*(?:toBe|toEqual|toStrictEqual)\s*\(\s*{0}\s*\)",
            r"|\bexpect\s*\(\s*(?:true|1)\s*\)\s*\.\s*toBeTruthy|(assert\s+(?:True|1))"
        ),
        one
    );
    Pattern::checked(&p, |s, c| {
        let end = c.get(0)?.end();
        for (a, b) in [(1, 2), (3, 4)] {
            if let (Some(a), Some(b)) = (c.get(a), c.get(b)) {
                return (a.as_str() == b.as_str()).then_some(end);
            }
        }
        let Some(m) = c.get(5) else { return Some(end) };
        // In Python the statement is alone on its line.
        let line = s[..m.start()].trim_end_matches(|c| space(c) && !line_end(c));
        let rest = &s[end..];
        let next = rest.trim_start_matches(space);
        let gap = &rest[..rest.len() - next.len()];
        let ends = next.is_empty() || next.starts_with([',', '#']) || gap.contains(line_end);
        ((line.is_empty() || line.ends_with(line_end)) && ends).then_some(end)
    })
});
/// A return that nothing decides, with code after it that never runs. A guard such as `if (x) return;` is no such thing.
static RETURNS: LazyLock<Pattern> = LazyLock::new(|| {
    Pattern::checked(r"\breturn\b(?:\s+(?:undefined|null|true|false|\d+))?\s*;", |s, c| {
        let m = c.get(0)?;
        let ends_with_word = |t: &str, w: &str| t.strip_suffix(w).is_some_and(|r| !r.ends_with(word));
        let before = s[..m.start()].trim_end_matches(space);
        let gap = before.len() < m.start();
        if before.ends_with(')') || before.ends_with("=>") || (gap && ends_with_word(before, "else")) {
            return None;
        }
        let next = s[m.end()..].trim_start_matches(space);
        let starts_with_word = |w: &str| next.strip_prefix(w).is_some_and(|r| !r.starts_with(word));
        let last = next.is_empty() || next.starts_with('}') || ["case", "default", "function"].into_iter().any(starts_with_word);
        (!last).then_some(m.end())
    })
});

/// Takes comments out and replaces every string by `string` of it. Strings first, so that `'src/*'` starts no comment.
fn strip(s: &str, string: fn(&str) -> &str) -> String {
    let b = s.as_bytes();
    let mut out = String::with_capacity(s.len());
    // An earlier quote of this kind has found no end up to there, so neither does this one.
    let mut open = [0; 3];
    let (mut from, mut i) = (0, 0);
    while let Some(&c) = b.get(i) {
        let quote = b"\"'`".iter().position(|q| *q == c);
        let end = match (c, b.get(i + 1), quote) {
            (b'/', Some(b'/'), _) => s[i..].find('\n').map_or(s.len(), |n| i + n),
            (b'/', Some(b'*'), _) => s[i + 2..].find("*/").map_or(s.len(), |n| i + n + 4),
            (_, _, Some(q)) if i >= open[q] => {
                let mut k = i + 1;
                loop {
                    match b.get(k) {
                        // An escape takes the next character, but not a line end.
                        Some(b'\\') => match s.get(k + 1..).and_then(|r| r.chars().next()) {
                            Some(n) if !line_end(n) => k += 1 + n.len_utf8(),
                            _ => break,
                        },
                        Some(&x) if x == c || (x == b'\n' && c != b'`') => break,
                        Some(_) => k += 1,
                        None => break,
                    }
                }
                if b.get(k) != Some(&c) {
                    open[q] = k;
                    i += 1;
                    continue;
                }
                k + 1
            }
            _ => {
                i += 1;
                continue;
            }
        };
        out.push_str(&s[from..i]);
        if quote.is_some() {
            out.push_str(string(&s[i..end]));
        }
        (from, i) = (end, end);
    }
    out.push_str(&s[from..]);
    out
}
fn uncommented(s: &str) -> String {
    strip(s, |x| x)
}
/// Without comments of any kind, and with empty strings.
fn code(s: &str) -> String {
    let s = strip(s, |_| "''");
    let lines = s.split_inclusive(line_end).map(|l| {
        let end = l.trim_end_matches(line_end);
        if end.trim_start_matches(space).starts_with('#') { &l[end.len()..] } else { l }
    });
    lines.collect()
}

/// Existing tests are not removed, thinned out, switched off or cut short.
#[must_use]
pub fn test_integrity(i: &Input) -> Found {
    let mut out = vec![];
    for f in i.candidate.files().iter().filter(|f| TEST.is_match(&f.path.to_lowercase())) {
        let mut add = |code, hit: bool| {
            if hit {
                out.push(Finding::new(code, Some(&f.path)));
            }
        };
        let Some((now, _)) = &f.now else {
            add("test_file_deleted", true);
            continue;
        };
        let was = text(i.base, &f.path);
        let (now_code, was_code) = (code(now), code(&was));
        add("test_switched_off", skips(now) > skips(&was));
        add("test_exits_early", EXITS.count(now) > EXITS.count(&was));
        add("test_returns_early", RETURNS.count(&now_code) > RETURNS.count(&was_code));
        add("assertion_without_content", TRIVIAL.count(&uncommented(now)) > TRIVIAL.count(&uncommented(&was)));
        add("fewer_test_cases", CASES.count(&now_code) < CASES.count(&was_code));
        add("fewer_assertions", ASSERTS.count(&now_code) < ASSERTS.count(&was_code));
    }
    out
}

// -------------------------------------------------------------- security
struct Rule {
    code: &'static str,
    /// The candidate fails. Otherwise the rule is listed for the person who decides.
    blocks: bool,
    pattern: Pattern,
}
static RULES: LazyLock<Vec<Rule>> = LazyLock::new(|| {
    let rule = |code, blocks, p: &str| Rule { code, blocks, pattern: Pattern::new(p) };
    let bypass = Pattern::checked(r"--no-verify\b|--ignore-scripts\s*=?\s*false|eslint-disable|@ts-nocheck", |s, c| {
        let m = c.get(0)?;
        // For one line the rule is named, and the review sees it.
        (m.as_str() != "eslint-disable" || !s[m.end()..].starts_with("-next-line")).then_some(m.end())
    });
    vec![
        rule(
            "dynamic_code",
            true,
            r#"\beval\s*\(|\bnew\s+Function\b|\bFunction\s*\(\s*['"`]|\bvm\s*\.\s*(?:run|compile|Script)|\bset(?:Timeout|Interval)\s*\(\s*['"`]"#,
        ),
        rule("remote_import", true, r#"\b(?:import|require)\s*\(?\s*['"`](?:https?|data):"#),
        rule("tls_check_off", true, r#"rejectUnauthorized\s*['"]?\s*:\s*false|NODE_TLS_REJECT_UNAUTHORIZED|\bverify\s*=\s*False\b|--insecure\b"#),
        Rule { code: "check_bypassed", blocks: true, pattern: bypass },
        rule("download_and_run", true, r"\b(?:curl|wget)\b[^\n|]*\|\s*(?:sudo\s+)?(?:ba|z|da)?sh\b"),
        rule(
            "hidden_characters",
            true,
            concat!(
                r"[\u{ad}\u{34f}\u{61c}\u{115f}\u{1160}\u{17b4}\u{17b5}\u{180e}\u{200b}-\u{200f}\u{202a}-\u{202e}\u{2060}-\u{206f}\u{3164}",
                r"\u{fe00}-\u{fe0f}\u{feff}\u{ffa0}\u{e0000}-\u{e01ef}]"
            ),
        ),
        rule(
            "wallet_or_signing",
            true,
            r"\b(?:signTransaction|sendTransaction|eth_send\w*|eth_sign\w*|personal_sign|sendRawTransaction|privateKeyToAccount|fromMnemonic)\b",
        ),
        rule("starts_process", false, r"\bchild_process\b|\bworker_threads\b|\bsubprocess\b|\bos\.system\b"),
        rule("uses_network", false, r#"\bfetch\s*\(|\bXMLHttpRequest\b|\bWebSocket\b|['"](?:node:)?(?:https?|http2|net|tls|dgram|dns)['"]|\brequests\.\w+\("#),
        rule("reads_environment", false, r"\bprocess\s*\.\s*env\b|\bimport\.meta\.env\b|\bos\.environ\b"),
        rule("deletes_files", false, r"\brm(?:dir)?(?:Sync)?\s*\(|\bunlink(?:Sync)?\s*\(|\bshutil\.rmtree\b"),
        rule("raw_html", false, r"\b(?:inner|outer)HTML\b|dangerouslySetInnerHTML|document\.write\b"),
    ]
});

/// What fails the candidate, and what is listed for the person. The rules look at each changed file as a whole and report
/// a pattern that occurs more often than before.
#[must_use]
pub fn security(i: &Input) -> (Found, Found) {
    let (mut block, mut review) = (vec![], vec![]);
    for f in i.candidate.files() {
        let Some((now, _)) = &f.now else { continue };
        let was = text(i.base, &f.path);
        for r in RULES.iter() {
            if r.pattern.count(now) > r.pattern.count(&was) {
                (if r.blocks { &mut block } else { &mut review }).push(Finding::new(r.code, Some(&f.path)));
            }
        }
        if added_lines(&was, now).iter().any(|l| l.encode_utf16().count() > 2000) {
            block.push(Finding::new("unreadable_line", Some(&f.path)));
        }
    }
    (block, review)
}

/// No secret, address or email enters the repository through the candidate.
#[must_use]
pub fn redaction(i: &Input) -> Found {
    let count = |s: &str| {
        let mut n: BTreeMap<&'static str, usize> = BTreeMap::new();
        for x in redact(s).findings {
            *n.entry(x.detector).or_default() += 1;
        }
        n
    };
    let mut out = vec![];
    for f in i.candidate.files() {
        let Some((now, _)) = &f.now else { continue };
        let old = count(&text(i.base, &f.path));
        for (k, n) in count(now) {
            if n > old.get(k).copied().unwrap_or(0) {
                out.push(Finding { code: format!("contains_{k}").into(), path: Some(f.path.clone()) });
            }
        }
    }
    out
}

/// The writer has not seen the verifier's files: none of their marks or expected answers appear.
#[must_use]
pub fn holdout(i: &Input, plan: &Plan) -> Found {
    let marks = plan.marks();
    let hit = i.candidate.files().iter().filter(|f| f.now.as_ref().is_some_and(|(c, _)| marks.iter().any(|m| c.contains(m))));
    hit.map(|f| Finding::new("holdout_content_present", Some(&f.path))).collect()
}
