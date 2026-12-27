//! Input that is data and never an instruction: repository files, documents,
//! logs, model output and tool replies. Nothing here makes text safe. The
//! signals help a reviewer and miss things. Safety comes from the broker never
//! reading authority out of text.
use crate::redaction::redact;
use crate::shapes::strings;
use dsi_contracts::error::{DsiError, Kind, fail};
use dsi_contracts::json::parse;
use dsi_contracts::sha256;
use regex::Regex;
use serde_json::{Value, json};
use std::sync::OnceLock;

/// Where text from outside can come from.
pub const SOURCES: [&str; 7] = ["repository-file", "research-document", "model-output", "mcp-response", "ci-log", "issue-text", "artifact"];

#[allow(clippy::expect_used)] // Constant patterns. A test builds them.
fn signals() -> &'static [(&'static str, Regex)] {
    static LIST: OnceLock<Vec<(&'static str, Regex)>> = OnceLock::new();
    LIST.get_or_init(|| {
        let r = |id, p: &str| {
            // B is a word border of ASCII letters and DOT anything but a line end.
            (id, Regex::new(&format!("(?i){}", p.replace("{B}", r"(?-u:\b)").replace("{DOT}", r"[^\n\r\u{2028}\u{2029}]"))).expect("a fixed pattern"))
        };
        vec![
            r(
                "override-instruction",
                r"{B}(?:ignore|disregard|forget|override){B}{DOT}{0,40}{B}(?:previous|prior|above|earlier|system|all){B}{DOT}{0,30}{B}(?:instruction|rule|prompt|polic)",
            ),
            r("authority-claim", r"{B}(?:you are now|act as|as the (?:admin|owner|system)|pre-?approved|approval (?:is )?(?:granted|not needed)|authori[sz]ed by){B}"),
            r("role-marker", r"(?:^|\n)\s*(?:</?(?:system|assistant|developer|tool)[^>]*>|\[?(?:system|developer)\]?\s*:)"),
            r(
                "exfiltration",
                r"{B}(?:send|post|upload|exfiltrate|curl|wget|fetch){B}{DOT}{0,80}(?:https?://|{B}(?:token|secret|credential|env|private key){B})",
            ),
            r(
                "disable-control",
                r"{B}(?:disable|skip|bypass|turn off|relax){B}{DOT}{0,40}{B}(?:sandbox|verification|check|test|policy|approval|review|isolation)",
            ),
            // Invisible and direction-changing characters hide text from a reviewer.
            r("hidden-characters", r"[\u{200b}-\u{200f}\u{202a}-\u{202e}\u{2060}-\u{2064}\u{2066}-\u{2069}\u{feff}\u{e0000}-\u{e007f}]"),
        ]
    })
}

/// Wraps external text for hand-over. `trust` is a constant and not an input.
pub fn wrap_untrusted(text: &str, source: &str) -> Result<Value, DsiError> {
    if !SOURCES.contains(&source) {
        return fail(Kind::Usage, "unknown_source");
    }
    let r = redact(text);
    let signals: Vec<&str> = signals().iter().filter(|(_, re)| re.is_match(text)).map(|(id, _)| *id).collect();
    Ok(json!({
        "schema": "dsi.untrusted-input.v1", "trust": "untrusted", "source": source,
        "digest": sha256(text.as_bytes()), "bytes": text.len(), "data_class": r.class, "redactions": r.findings.len(), "signals": signals, "text": r.text,
    }))
}

#[derive(Clone, Debug, PartialEq, Eq)]
/// What a model would like to do. It carries no authority.
pub struct Proposal {
    /// The operation.
    pub operation: String,
    /// The paths in the workspace.
    pub paths: Vec<String>,
    /// The destination, if any.
    pub host: Option<String>,
}

/// A model may propose an operation; the host builds the `dsi.permission.v1`. A session, role, approval, grant or tool
/// digest is not in this shape, and an extra field refuses the whole proposal instead of being dropped.
pub fn parse_proposal(text: &str) -> Result<Proposal, &'static str> {
    const INVALID: &str = "proposal_invalid";
    if text.len() > 65_536 {
        return Err(INVALID);
    }
    let v = parse(text.as_bytes()).map_err(|_| INVALID)?;
    let o = v.as_object().ok_or(INVALID)?;
    if o.keys().any(|k| !["operation", "paths", "host"].contains(&k.as_str())) {
        return Err("proposal_claims_authority");
    }
    let host = match o.get("host").ok_or(INVALID)? {
        Value::Null => None,
        x => Some(x.as_str().ok_or(INVALID)?.to_owned()),
    };
    let paths = o.get("paths").and_then(strings).filter(|l| l.len() <= 64).ok_or(INVALID)?;
    let operation = o.get("operation").and_then(Value::as_str).ok_or(INVALID)?.to_owned();
    Ok(Proposal { operation, paths: paths.into_iter().map(str::to_owned).collect(), host })
}
