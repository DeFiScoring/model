//! Replays a calculation that has no score, such as a clearing payment or a
//! health factor, against a separate one.
//!
//! The validation of scoring models needs a score, a grade and a state for each
//! entity. Nothing here makes one up to fit. A metric or a result that looks
//! like a verdict is refused.
use crate::Result;
use dsi_contracts::time::utc_millis;
use dsi_replay::canonical::{compare, digest};
use dsi_replay::rational::Rat;
use serde_json::{Map, Value, json};

/// Schema of a manifest.
pub const SCHEMA: &str = "dsi.calculation-replay/1";
const KEYS: [&str; 9] = ["schema", "id", "method", "evidence_class", "as_of", "evidence", "inputs_digest", "metrics", "assumptions"];
/// An estimate or a simulation also needs an uncertainty and a seed. There are no fields for those, so they are refused.
const CLASS: &str = "deterministic_calculation";
/// Words that would make a calculation look like a verdict.
const VERDICTS: [&str; 10] = ["score", "scores", "grade", "grades", "rating", "ratings", "pd", "pds", "recommendation", "recommendations"];

/// One way to calculate. It cannot hold state of its own, because it is a plain function.
#[derive(Clone, Copy, Debug)]
pub struct Method {
    /// Name of the method. The run and its reference have different names.
    pub name: &'static str,
    /// Gives `{"state": "calculated", "values"}` or `{"state": "abstained", "reason"}`.
    pub run: fn(&Value) -> Result<Value>,
}

fn is_digest(v: &Value) -> bool {
    v.as_str().is_some_and(|s| s.len() == 64 && s.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f')))
}
fn named(v: &Value) -> bool {
    v.as_str().is_some_and(|s| !s.is_empty())
}
fn has_only<'a>(o: &Map<String, Value>, mut keys: impl ExactSizeIterator<Item = &'a str>) -> bool {
    o.len() == keys.len() && keys.all(|k| o.contains_key(k))
}
/// `healthFactor` as `health_factor`, and `HTTPCode` as `http_code`.
fn snake(name: &str) -> String {
    let c: Vec<char> = name.chars().collect();
    let mut out = String::new();
    for (i, x) in c.iter().enumerate() {
        let before = i.checked_sub(1).and_then(|i| c.get(i));
        let after_small = before.is_some_and(|b| b.is_ascii_lowercase() || b.is_ascii_digit());
        let starts_word = before.is_some_and(char::is_ascii_uppercase) && c.get(i + 1).is_some_and(char::is_ascii_lowercase);
        if x.is_ascii_uppercase() && (after_small || starts_word) {
            out.push('_');
        }
        out.push(*x);
    }
    out
}
/// Whether a name says score, grade, rating or the like. Capitals inside a word do not hide it.
fn is_verdict(name: &str) -> bool {
    [snake(name), name.to_owned()].iter().any(|n| {
        let n = n.to_lowercase();
        let words: Vec<&str> = n.split(|c: char| !c.is_ascii_lowercase()).filter(|w| !w.is_empty()).collect();
        words.iter().any(|w| VERDICTS.contains(w)) || words.join("_").contains("probability_of_default")
    })
}
/// A whole number, a decimal or a fraction, as text. A JSON number is refused, because its value depends on rounding.
fn exact(v: &Value) -> Option<Rat> {
    v.as_str().filter(|s| !s.contains("/0")).and_then(|s| Rat::parse(s).ok())
}
/// What a manifest lacks, in order. An empty list means that it can be used.
#[must_use]
pub fn manifest_problems(manifest: &Value) -> Vec<String> {
    let Some(m) = manifest.as_object().filter(|m| has_only(m, KEYS.into_iter()) && manifest["schema"] == SCHEMA) else {
        return vec!["manifest_shape".into()];
    };
    let list = |k: &str| m.get(k).and_then(Value::as_array).filter(|l| !l.is_empty());
    let empty = Map::new();
    let metrics = m.get("metrics").and_then(Value::as_object).unwrap_or(&empty);
    let checks = [
        (named(&manifest["id"]) && named(&manifest["method"]), "method_not_named"),
        (manifest["evidence_class"] == CLASS, "evidence_class"),
        (manifest["as_of"].as_str().and_then(utc_millis).is_some(), "as_of"),
        (list("evidence").is_some_and(|l| l.iter().all(is_digest)), "evidence_not_pinned"),
        (is_digest(&manifest["inputs_digest"]), "inputs_not_pinned"),
        (list("assumptions").is_some_and(|l| l.iter().all(named)), "assumptions_undeclared"),
        (!metrics.is_empty(), "no_metrics"),
    ];
    let mut out: Vec<String> = checks.into_iter().filter(|(ok, _)| !ok).map(|(_, why)| why.to_owned()).collect();
    out.extend(metrics.keys().filter(|k| is_verdict(k)).map(|k| format!("verdict_not_allowed:{k}")));
    out.extend(metrics.iter().filter(|(_, x)| !x.get("unit").is_some_and(named)).map(|(k, _)| format!("unit_undeclared:{k}")));
    out.sort_by(|a, b| compare(a, b));
    out
}

enum Outcome {
    Calculated(Vec<Rat>),
    Abstained(String),
}
/// A result has no other field, so nothing can carry a verdict.
fn outcome(r: &Value, metrics: &[&str]) -> std::result::Result<Outcome, &'static str> {
    let empty = Map::new();
    let o = r.as_object().unwrap_or(&empty);
    match r["state"].as_str() {
        Some("abstained") => {
            let mut word = r["reason"].as_str().unwrap_or_default().chars();
            let fine = word.next().is_some_and(|c| c.is_ascii_lowercase()) && word.all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '_');
            let reason = r["reason"].as_str().filter(|s| fine && s.len() <= 80).ok_or("abstention_without_reason")?;
            if has_only(o, ["state", "reason"].into_iter()) { Ok(Outcome::Abstained(reason.to_owned())) } else { Err("result_shape") }
        }
        Some("calculated") => {
            if !has_only(o, ["state", "values"].into_iter()) {
                return Err("result_shape");
            }
            let values = r["values"].as_object().filter(|v| has_only(v, metrics.iter().copied())).ok_or("metrics_differ_from_manifest")?;
            metrics.iter().map(|k| values.get(*k).and_then(exact)).collect::<Option<_>>().map(Outcome::Calculated).ok_or("value_not_exact")
        }
        _ => Err("state"),
    }
}
/// Where a result differs from its reference.
fn differences<'a>(a: &Outcome, e: &Outcome, metrics: &[&'a str]) -> Vec<&'a str> {
    match (a, e) {
        (Outcome::Calculated(a), Outcome::Calculated(e)) => metrics.iter().zip(a.iter().zip(e)).filter(|(_, (a, e))| a != e).map(|(k, _)| *k).collect(),
        (Outcome::Abstained(a), Outcome::Abstained(e)) if a == e => vec![],
        (Outcome::Abstained(_), Outcome::Abstained(_)) => vec!["reason"],
        _ => vec!["state"],
    }
}
fn report(manifest: &Value, mut blocked: Vec<String>, rest: Option<(usize, usize, Value)>) -> Result<Value> {
    blocked.sort_by(|a, b| compare(a, b));
    let mut out = json!({
        "schema": "dsi.calculation-report/1", "manifest_digest": digest(manifest)?, "status": if blocked.is_empty() { "reproduced" } else { "blocked" },
        "blocked": blocked, "claims": { "score": "none", "qualification": "none" },
    });
    if let Some((cases, abstained, results)) = rest {
        out["cases"] = cases.into();
        out["abstained"] = abstained.into();
        out["results"] = results;
    }
    out["digest"] = digest(&out)?.into();
    Ok(out)
}
/// Runs a calculation twice on each case and compares it with a separate one. An abstention has to match too.
/// Agreement on when nothing can be said is part of the result. A reviewer decides whether the two are independent work.
///
/// # Errors
/// When the manifest or an input has no canonical form. Everything else is in the report, as a reason under `blocked`.
pub fn replay(manifest: &Value, inputs: &Value, run: Method, reference: Method) -> Result<Value> {
    let bad = manifest_problems(manifest);
    if !bad.is_empty() {
        return report(manifest, bad, None);
    }
    let refuse = |why: &str| report(manifest, vec![why.to_owned()], None);
    if manifest["inputs_digest"] != digest(inputs)? {
        return refuse("inputs_changed");
    }
    if run.name == reference.name || std::ptr::fn_addr_eq(run.run, reference.run) {
        return refuse("reference_not_separate");
    }
    let Some(inputs) = inputs.as_object().filter(|i| !i.is_empty()) else {
        return refuse("no_cases");
    };
    let mut metrics: Vec<&str> = manifest["metrics"].as_object().into_iter().flat_map(Map::keys).map(String::as_str).collect();
    metrics.sort_by(|a, b| compare(a, b));
    let (mut blocked, mut results, mut abstained) = (vec![], Map::new(), 0);
    for (case, input) in inputs {
        // A failure can hold data, so only the case is named.
        let (Ok(first), Ok(again)) = ((run.run)(input), (run.run)(input)) else {
            blocked.push(format!("run_failed:{case}"));
            continue;
        };
        let Ok(expected) = (reference.run)(input) else {
            blocked.push(format!("reference_failed:{case}"));
            continue;
        };
        let (a, e) = match (outcome(&first, &metrics), outcome(&expected, &metrics)) {
            (Ok(a), Ok(e)) => (a, e),
            (a, _) => {
                blocked.push(format!("result_invalid:{case}:{}", a.err().unwrap_or("reference_invalid")));
                continue;
            }
        };
        if again != first {
            blocked.push(format!("not_deterministic:{case}"));
        }
        blocked.extend(differences(&a, &e, &metrics).into_iter().map(|k| format!("mismatch:{case}:{k}")));
        abstained += usize::from(matches!(a, Outcome::Abstained(_)));
        results.insert(case.clone(), first);
    }
    report(manifest, blocked, Some((inputs.len(), abstained, results.into())))
}
