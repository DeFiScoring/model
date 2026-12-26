//! Finds secrets and removes them.
//!
//! Redaction lowers the harm of a leak. It is not a boundary: an encoding that
//! this module does not know passes through, and so does a secret behind three
//! encodings or behind a name with more than 256 letters after "secret". The
//! boundary is that sandboxes and agent sessions never receive a credential.
use base64::engine::general_purpose::STANDARD_NO_PAD;
use base64::Engine;
use regex::Regex;
use serde_json::Value;
use std::borrow::Cow;
use std::sync::OnceLock;

pub const CLASSES: [&str; 4] = ["ci-public", "ci-internal", "restricted", "customer-data"];
const RESTRICTED: usize = 2;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Finding {
    pub detector: &'static str,
    pub class: &'static str,
}
#[derive(Clone, Debug)]
pub struct Redacted {
    pub text: String,
    pub class: &'static str,
    pub findings: Vec<Finding>,
}

/// What `\s` means in the legacy patterns.
const WS: &str = r"\t\n\x0b\x0c\r \u{a0}\u{1680}\u{2000}-\u{200a}\u{2028}\u{2029}\u{202f}\u{205f}\u{3000}\u{feff}";

struct Detector {
    id: &'static str,
    class: usize,
    re: Regex,
    /// A character directly before the match that rules it out.
    not_after: Option<fn(char) -> bool>,
    /// A character directly behind the match that rules it out.
    not_before: Option<fn(char) -> bool>,
    /// A match that is no finding, from its whole text.
    allow: Option<fn(&str) -> bool>,
    /// The length of the value that follows the pattern, or None if there is none. Kept out of the pattern, because
    /// a long value that does not count would be read again from every later start.
    value: Option<fn(&str) -> Option<usize>>,
}
fn alnum(c: char) -> bool {
    c.is_ascii_alphanumeric()
}
fn mail_char(c: char) -> bool {
    alnum(c) || matches!(c, '.' | '_' | '%' | '+' | '-')
}
/// Addresses of the reserved example domains.
fn example_address(m: &str) -> bool {
    let host = m.rsplit('@').next().unwrap_or_default().to_ascii_lowercase();
    ["example.com", "example.org", "example.net", "example", "invalid", "test", "localhost"]
        .iter()
        .any(|d| host.strip_suffix(d).is_some_and(|rest| rest.is_empty() || rest.ends_with('.')))
}

fn compiled(pattern: &str) -> Regex {
    Regex::new(&pattern.replace("{WS}", WS)).expect("a fixed pattern")
}

fn detectors() -> &'static [Detector] {
    static LIST: OnceLock<Vec<Detector>> = OnceLock::new();
    LIST.get_or_init(|| {
        type Side = Option<fn(char) -> bool>;
        let d = |id, class, pattern: &str, not_after: Side, not_before: Side| Detector { id, class, re: compiled(pattern), not_after, not_before, allow: None, value: None };
        let word: Side = Some(alnum);
        vec![
            d("private_key", 2, r"(?s)-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\z)", None, None),
            d("github_token", 2, r"gh[pousr]_[A-Za-z0-9]{30,255}|github_pat_[A-Za-z0-9_]{20,255}", word, None),
            d("aws_access_key_id", 2, r"(?:AKIA|ASIA)[A-Z0-9]{16}", word, word),
            d("slack_token", 2, r"xox[abeoprs]-[A-Za-z0-9-]{10,}", word, None),
            d("stripe_key", 2, r"(?:sk|rk|pk)_(?:live|test)_[A-Za-z0-9]{16,}", word, None),
            d("google_api_key", 2, r"AIza[0-9A-Za-z_-]{35}", word, None),
            d("npm_token", 2, r"npm_[A-Za-z0-9]{36}", word, None),
            d("anthropic_key", 2, r"sk-ant-[A-Za-z0-9_-]{16,}", word, None),
            d("jwt", 2, r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}", word, None),
            d("url_credentials", 2, r#"(?i)([a-z][a-z0-9+.-]{1,15}://)[^{WS}/@:"']+:[^{WS}/@"']+@"#, None, None),
            d(
                "authorization_header",
                2,
                r#"(?i)(authorization["']?[{WS}]*[:=][{WS}]*["']?(?:bearer|basic|token)?[{WS}]*|(?-u:\b)bearer[{WS}]+)[A-Za-z0-9._~+/=-]{12,}"#,
                None,
                None,
            ),
            Detector {
                value: Some(assigned_value),
                ..d(
                    "secret_assignment",
                    2,
                    r#"(?i)((?:secret|token|passw(?:or)?d|passphrase|pwd|api[_-]?key|access[_-]?key|private[_-]?key|credential|mnemonic)[A-Za-z0-9_.-]{0,256}["']?[{WS}]*[:=][{WS}]*["']?)"#,
                    None,
                    None,
                )
            },
            d("evm_private_key", 2, r"0x[0-9a-fA-F]{64}", word, word),
            Detector { allow: Some(example_address), ..d("email", 3, r"[A-Za-z0-9._%+-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}", Some(mail_char), None) },
            d("wallet_address", 1, r"0x[0-9a-fA-F]{40}", word, word),
        ]
    })
}

fn legacy_space(c: char) -> bool {
    matches!(c, '\t'..='\r' | ' ' | '\u{a0}' | '\u{1680}' | '\u{2000}'..='\u{200a}' | '\u{2028}' | '\u{2029}' | '\u{202f}' | '\u{205f}' | '\u{3000}' | '\u{feff}')
}
/// Six UTF-16 units make a value. What is redacted already is no new finding.
fn assigned_value(rest: &str) -> Option<usize> {
    let stop = |c: char| legacy_space(c) || matches!(c, '"' | '\'' | ',' | ';');
    let units: usize = rest.chars().take_while(|c| !stop(*c)).take(6).map(char::len_utf16).sum();
    (units >= 6 && !rest.starts_with("[REDACTED:")).then(|| rest.find(stop).unwrap_or(rest.len()))
}

fn mark(id: &str) -> String {
    format!("[REDACTED:{id}]")
}

fn next_char(text: &str, at: usize) -> usize {
    at + text[at..].chars().next().map_or(1, char::len_utf8)
}

fn apply(d: &Detector, text: &str, found: &mut dyn FnMut(&Detector)) -> Option<String> {
    let mut out = String::new();
    let (mut copied, mut at, mut any) = (0, 0, false);
    while at <= text.len() {
        let Some(c) = d.re.captures_at(text, at) else { break };
        let m = c.get(0).expect("group 0");
        let before = text[..m.start()].chars().next_back();
        let behind = text[m.end()..].chars().next();
        if d.not_after.is_some_and(|f| before.is_some_and(f)) {
            // Nothing in the same run can start a match either.
            let f = d.not_after.expect("asked above");
            let run = text[m.start()..].find(|ch| !f(ch)).map_or(text.len(), |n| m.start() + n);
            at = run.max(next_char(text, m.start()));
            continue;
        }
        if d.not_before.is_some_and(|f| behind.is_some_and(f)) {
            at = next_char(text, m.start());
            continue;
        }
        if d.allow.is_some_and(|f| f(m.as_str())) {
            at = m.end();
            continue;
        }
        let mut end = m.end();
        if let Some(value) = d.value {
            let Some(n) = value(&text[end..]) else {
                at = next_char(text, m.start());
                continue;
            };
            end += n;
        }
        found(d);
        any = true;
        out.push_str(&text[copied..m.start()]);
        out.push_str(c.get(1).map_or("", |g| g.as_str()));
        out.push_str(&mark(d.id));
        copied = end;
        at = end;
    }
    any.then(|| {
        out.push_str(&text[copied..]);
        out
    })
}

fn pass(text: &str, found: &mut dyn FnMut(&Detector)) -> String {
    let mut text = Cow::Borrowed(text);
    for d in detectors() {
        if let Some(new) = apply(d, &text, found) {
            text = Cow::Owned(new);
        }
    }
    text.into_owned()
}

fn has_secret(text: &str) -> bool {
    let mut yes = false;
    pass(text, &mut |d| yes |= d.class == RESTRICTED);
    yes
}

fn latin1(bytes: &[u8]) -> String {
    bytes.iter().map(|b| char::from(*b)).collect()
}
fn from_base64(m: &str) -> Vec<String> {
    let mut s: String = m.trim_end_matches('=').replace('-', "+").replace('_', "/");
    // A single letter at the end holds no whole byte. Bits that are left over do not matter.
    if s.len() % 4 == 1 {
        s.pop();
    }
    let engine = base64::engine::GeneralPurpose::new(
        &base64::alphabet::STANDARD,
        base64::engine::general_purpose::NO_PAD.with_decode_allow_trailing_bits(true),
    );
    vec![latin1(&engine.decode(&s).or_else(|_| STANDARD_NO_PAD.decode(&s)).unwrap_or_default())]
}
fn from_hex(m: &str) -> Vec<String> {
    static NOISE: OnceLock<Regex> = OnceLock::new();
    let h = NOISE.get_or_init(|| compiled(r"(?i)0x|\\x|[^0-9A-Fa-f]")).replace_all(m, "");
    let digits: Vec<u8> = h.chars().filter_map(|c| c.to_digit(16)).map(|d| d as u8).collect();
    // Hex can begin at an odd place.
    [0, 1]
        .iter()
        .map(|i| {
            latin1(
                &digits[(*i).min(digits.len())..]
                    .chunks_exact(2)
                    .map(|p| p[0] << 4 | p[1])
                    .collect::<Vec<_>>(),
            )
        })
        .collect()
}
/// One layer of percent signs, escapes of JavaScript and HTML, and characters that nobody sees.
fn unescape(m: &str) -> String {
    static ESCAPES: OnceLock<Regex> = OnceLock::new();
    let re = ESCAPES
        .get_or_init(|| compiled(r"(?i)%([0-9a-f]{2})|\\x([0-9a-f]{2})|\\u([0-9a-f]{4})|\\u\{([0-9a-f]{1,6})\}|&#x([0-9a-f]{1,6});|&#([0-9]{1,7});"));
    let plain = re.replace_all(m, |c: &regex::Captures| {
        let code = match c.get(6) {
            Some(g) => g.as_str().parse::<u32>().ok(),
            None => (1..=5).find_map(|i| c.get(i)).and_then(|g| u32::from_str_radix(g.as_str(), 16).ok()),
        };
        // Half of a surrogate pair is no character here. It still separates its neighbours.
        code.filter(|n| *n <= 0x10_ffff)
            .map(|n| char::from_u32(n).unwrap_or('\u{fffd}').to_string())
            .unwrap_or_default()
    });
    plain.replace(
        |c: char| matches!(c, '\u{ad}' | '\u{200b}'..='\u{200f}' | '\u{2060}'..='\u{2064}' | '\u{feff}'),
        "",
    )
}

type Decode = fn(&str) -> Vec<String>;
/// How to find a run that can hide a secret, and what it can mean.
fn encoded() -> &'static [(Regex, Decode)] {
    static LIST: OnceLock<Vec<(Regex, Decode)>> = OnceLock::new();
    LIST.get_or_init(|| {
        vec![
            (compiled(r"[A-Za-z0-9+/_-]{24,}={0,2}"), from_base64 as Decode),
            (compiled(r"[0-9A-Fa-f]{24,}"), from_hex),
            (
                compiled(r"(?i)(?:(?:0x|\\x)?[0-9a-f]{2}[{WS}:,-]{1,2}){11,}(?:0x|\\x)?[0-9a-f]{2}"),
                from_hex,
            ),
            (compiled(&format!(r#"(?:[^{}"'<>]|\u{{feff}})+"#, WS)), |m| {
                let one = unescape(m);
                let two = unescape(&one);
                vec![one, two]
            }),
        ]
    })
}
/// Whether a decoded text holds a secret, also inside another encoding.
fn holds(text: &str, layers: u8) -> bool {
    has_secret(text)
        || (layers > 0
            && encoded()
                .iter()
                .any(|(run, decode)| run.find_iter(text).any(|m| hides(m.as_str(), *decode, layers - 1))))
}
fn hides(m: &str, decode: Decode, layers: u8) -> bool {
    decode(m).iter().any(|x| x != m && holds(x, layers))
}

fn replace_if(re: &Regex, text: &str, id: &'static str, findings: &mut Vec<Finding>, test: impl Fn(&str) -> bool) -> String {
    re.replace_all(text, |c: &regex::Captures| {
        let m = &c[0];
        if !test(m) {
            return m.to_owned();
        }
        findings.push(Finding {
            detector: id,
            class: CLASSES[RESTRICTED],
        });
        mark(id)
    })
    .into_owned()
}

/// Findings never carry the value.
pub fn redact(input: &str) -> Redacted {
    static SPLIT: OnceLock<Regex> = OnceLock::new();
    static SPACE: OnceLock<Regex> = OnceLock::new();
    let mut findings = Vec::new();
    let mut text = pass(input, &mut |d| {
        findings.push(Finding {
            detector: d.id,
            class: CLASSES[d.class],
        })
    });
    for (run, decode) in encoded() {
        text = replace_if(run, &text, "encoded_secret", &mut findings, |m| hides(m, *decode, 1));
    }
    // A token that a line break splits: only formats with a prefix, which ordinary words cannot form when joined.
    let split = SPLIT.get_or_init(|| {
        let blank = WS.replace(r"\n", "");
        compiled(&format!(
            r"(?:gh[pousr]_|github_pat_|npm_|sk-ant-|AKIA|ASIA)[A-Za-z0-9_-]{{0,300}}(?:[{blank}]*\n[{WS}]*[A-Za-z0-9_-]{{1,300}}){{1,4}}"
        ))
    });
    let space = SPACE.get_or_init(|| compiled("[{WS}]+"));
    text = replace_if(split, &text, "split_secret", &mut findings, |m| has_secret(&space.replace_all(m, "")));
    let class = findings
        .iter()
        .map(|f| f.class)
        .max_by_key(|c| CLASSES.iter().position(|x| x == c))
        .unwrap_or(CLASSES[0]);
    Redacted { text, class, findings }
}

/// Redacts every text of a JSON value, keys included.
pub fn redact_value(v: &Value) -> Value {
    fn go(v: &Value, depth: usize) -> Value {
        if depth > 32 {
            return mark("too_deep").into();
        }
        match v {
            Value::String(s) => redact(s).text.into(),
            Value::Array(l) => l.iter().map(|x| go(x, depth + 1)).collect(),
            Value::Object(m) => Value::Object(m.iter().map(|(k, x)| (redact(k).text, go(x, depth + 1))).collect()),
            x => x.clone(),
        }
    }
    go(v, 0)
}
