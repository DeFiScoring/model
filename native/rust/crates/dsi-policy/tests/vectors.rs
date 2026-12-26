//! Known answers of the legacy JavaScript, at the revision that
//! `migration/security/authority/README.md` names. Every case has to give the
//! same bytes, digest, verdict or code here.
use base64::engine::general_purpose::STANDARD;
use base64::Engine;
use dsi_policy::approval::{approval_problem, sign_decision, At, Expected};
use dsi_policy::canonical::{canonical, digest, pretty, sha256_hex};
use dsi_policy::decision::{check_decision, statement_for, Context, Reject, Request};
use dsi_policy::envelope::{seal, AUTHORIZATION};
use dsi_policy::policy::Policy;
use dsi_policy::principals::Principals;
use dsi_policy::signing::{public_key_from, public_key_from_any, public_key_text, SigningKey};
use dsi_policy::trust::Trust;
use dsi_policy::{contracts, paths, policy, redaction, shapes, time, trust, untrusted};
use serde_json::{json, Value};
use std::convert::Infallible;

fn load(name: &str) -> Value {
    let file = format!("{}/tests/data/{name}.v1.json", env!("CARGO_MANIFEST_DIR"));
    serde_json::from_str(&std::fs::read_to_string(file).unwrap()).unwrap()
}
fn list<'a>(v: &'a Value, k: &str) -> &'a [Value] {
    let l = v[k].as_array().unwrap();
    assert!(!l.is_empty(), "{k} has cases");
    l
}
fn text(v: &Value) -> &str {
    v.as_str().unwrap()
}
/// `del`, `add`, `dup` and `set` at a path, as the generator did it.
fn edit(v: &Value, step: &Value) -> Value {
    let (how, at, new) = (text(&step[0]), step[1].as_array().unwrap(), &step[2]);
    let mut out = v.clone();
    let mut o = &mut out;
    let (last, way) = at.split_last().unwrap();
    for k in way {
        o = match k.as_u64() {
            Some(i) => &mut o[i as usize],
            None => &mut o[text(k)],
        };
    }
    let index = last.as_u64().map(|i| i as usize);
    match (how, index) {
        ("del", Some(i)) => {
            o.as_array_mut().unwrap().remove(i);
        }
        ("del", None) => {
            o.as_object_mut().unwrap().shift_remove(text(last));
        }
        ("dup", Some(i)) => {
            let again = o[i].clone();
            o.as_array_mut().unwrap().push(again);
        }
        ("add", _) if index.map_or_else(|| o[text(last)].is_object(), |i| o[i].is_object()) => {
            let slot = match index {
                Some(i) => &mut o[i],
                None => &mut o[text(last)],
            };
            slot["extra"] = new.clone();
        }
        (_, Some(i)) if i == o.as_array().unwrap().len() => o.as_array_mut().unwrap().push(new.clone()),
        (_, Some(i)) => o[i] = new.clone(),
        (_, None) => o[text(last)] = new.clone(),
    }
    out
}
fn edited(base: &Value, case: &Value) -> Value {
    case["edits"].as_array().unwrap().iter().fold(base.clone(), |v, e| edit(&v, e))
}

#[test]
fn canonical_bytes_and_digests() {
    for c in list(&load("canonical"), "cases") {
        let v: Value = serde_json::from_str(text(&c["text"])).unwrap();
        assert_eq!(canonical(&v).unwrap(), text(&c["canonical"]), "{}", c["text"]);
        assert_eq!(digest(&v).unwrap(), text(&c["digest"]));
        assert_eq!(pretty(&v).unwrap(), text(&c["pretty"]));
    }
    // The legacy parser rounds these without a word. Here they are no value at all.
    for inexact in ["9007199254740993", "-9007199254740993", "18446744073709551615"] {
        assert!(canonical(&serde_json::from_str(inexact).unwrap()).is_err(), "{inexact}");
    }
}

#[test]
fn times_names_and_paths() {
    let v = load("strings");
    for c in list(&v, "times") {
        let ms = time::utc_millis(text(&c[0]));
        assert_eq!(json!(ms), c[1], "{}", c[0]);
        assert_eq!(json!(ms.and_then(time::utc_text)), c[2]);
    }
    for c in list(&v, "ids") {
        assert_eq!(json!(shapes::is_id(text(&c[0]))), c[1], "{}", c[0]);
    }
    for c in list(&v, "paths") {
        assert_eq!(json!(paths::check_relative_path(text(&c[0]))), c[1], "{}", c[0]);
    }
}

#[test]
fn every_calendar_day_survives_the_way_there_and_back() {
    let mut ms = time::utc_millis("0000-01-01T12:34:56.789Z").unwrap();
    let end = time::utc_millis("9999-12-31T23:59:59.999Z").unwrap();
    while ms <= end {
        assert_eq!(time::utc_millis(&time::utc_text(ms).unwrap()), Some(ms));
        ms += 86_400_000;
    }
}

#[test]
fn contract_verdicts() {
    let v = load("contracts");
    let mut n = [0, 0];
    for (name, check) in [
        ("permission", contracts::permission as fn(&Value) -> bool),
        ("decision", contracts::decision),
        ("receipt", contracts::receipt),
    ] {
        let c = &v["contracts"][name];
        for case in list(c, "cases") {
            let valid = check(&edited(&c["base"], case));
            assert_eq!(json!(valid), case["valid"], "{name} {}", case["edits"]);
            n[usize::from(valid)] += 1;
        }
    }
    assert!(n[0] > 1000 && n[1] > 50, "{n:?}");
}

#[test]
fn a_changed_schema_needs_a_new_look_at_the_adapter() {
    let v = load("contracts");
    for (name, sha) in v["schemas"].as_object().unwrap() {
        let file = format!("{}/../../../../contracts/schemas/{name}.v1.schema.json", env!("CARGO_MANIFEST_DIR"));
        assert_eq!(sha256_hex(std::fs::read(file).unwrap()), text(sha), "{name}");
    }
}

fn key(v: &Value, who: &str) -> SigningKey {
    let hex = text(&v["keys"][who]["seed"]);
    let raw: Vec<u8> = (0..32).map(|i| u8::from_str_radix(&hex[2 * i..2 * i + 2], 16).unwrap()).collect();
    SigningKey::from_bytes(&raw.try_into().unwrap())
}

#[test]
fn signature_bytes_and_keys() {
    let v = load("signatures");
    for who in ["people", "model", "tool", "security", "stranger"] {
        let public = key(&v, who).verifying_key();
        assert_eq!(public_key_text(&public), text(&v["keys"][who]["x"]));
        assert_eq!(public_key_from_any(text(&v["keys"][who]["pem"])), Some(public));
    }
    for c in list(&v, "public_keys") {
        assert_eq!(json!(public_key_from(text(&c[0])).is_some()), c[1], "{}", c[0]);
    }
    let signed = sign_decision(v["decision"].clone(), v["epoch"].as_i64().unwrap(), &key(&v, "people")).unwrap();
    assert_eq!(signed, v["signed_decision"]);
    assert_eq!(digest(&signed).unwrap(), text(&v["approval_digest"]));
    assert_eq!(
        seal(AUTHORIZATION, &v["statement"], "key-people", &key(&v, "people")).unwrap(),
        v["envelope"]
    );
}

#[test]
fn approval_verdicts() {
    let v = load("signatures");
    let principals = Principals::from_value(&v["principals"]).unwrap();
    for c in list(&v, "approvals") {
        let e = &c["expected"];
        let expected = Expected {
            actor: e["actor"].as_str(),
            operation: text(&e["operation"]),
            subject_kind: text(&e["subject_kind"]),
            binding: text(&e["binding"]),
        };
        let at = At {
            epoch: c["at"]["epoch"].as_i64().unwrap(),
            now: c["at"]["now"].as_i64().unwrap(),
            max_age_ms: c["at"]["max_age_ms"].as_i64().unwrap(),
            policy_digest: text(&c["at"]["policy_digest"]),
        };
        assert_eq!(
            json!(approval_problem(&c["approval"], &principals, expected, at)),
            c["code"],
            "{}",
            c["note"]
        );
    }
}

#[test]
fn decision_verdicts() {
    let v = load("signatures");
    let trust = Trust::from_value(&v["trust_policy"]).unwrap();
    assert_eq!(trust.digest, text(&v["trust_digest"]));
    for c in list(&v, "decisions") {
        let revoked = |kind: &str, id: &str| Ok::<_, Infallible>(c["revoked"].as_array().unwrap().iter().any(|r| r[0] == kind && r[1] == id));
        let context = Context {
            trust: &trust,
            authority_epoch: c["authority_epoch"].as_i64().unwrap(),
            now: c["now"].as_i64().unwrap(),
            revoked: &revoked,
        };
        let (code, worth) = match Request::from_value(&c["request"]) {
            None => (Some("request_malformed"), None),
            Some(r) => match check_decision(&c["envelope"], &r, &context) {
                Ok(a) => (None, Some(a.assurance)),
                Err(Reject::Code(code)) => (Some(code), None),
                Err(Reject::Unreadable(x)) => match x {},
            },
        };
        assert_eq!((json!(code), json!(worth)), (c["code"].clone(), c["assurance"].clone()), "{}", c["note"]);
    }
    let r = Request::from_value(&v["decisions"][0]["request"]).unwrap();
    assert_eq!(r.operation_key(), text(&v["operation_key"]));
    assert_eq!(r.to_value(), v["decisions"][0]["request"]);
    let mut decision = v["statement"]["decision"].clone();
    decision["subject"] = json!(null);
    assert_eq!(statement_for(&r, "issuer-people", &[r.issue], &trust, 1, &decision), v["statement"]);
}

#[test]
fn policy_problems() {
    let v = load("policies");
    let shipped: Value = serde_json::from_str(include_str!("../data/policy.v1.json")).unwrap();
    assert_eq!(Policy::shipped().digest, text(&v["policy_digest"]));
    for c in list(&v, "capability") {
        assert_eq!(json!(policy::problems(&edited(&shipped, c))), c["problems"], "{}", c["edits"]);
    }
    for c in list(&v["trust"], "cases") {
        assert_eq!(json!(trust::problems(&edited(&v["trust"]["base"], c))), c["problems"], "{}", c["edits"]);
    }
}

/// Puts a text together from its parts. The file never holds a value that looks like a secret.
fn assemble(p: &Value) -> String {
    let Some(l) = p.as_array() else { return text(p).to_owned() };
    let all = |l: &[Value]| l.iter().map(assemble).collect::<String>();
    let hex = |s: String| s.bytes().map(|b| format!("{b:02x}")).collect::<String>();
    match text(&l[0]) {
        "cat" => all(&l[1..]),
        "rep" => text(&l[1]).repeat(l[2].as_u64().unwrap() as usize),
        "b64" => STANDARD.encode(all(&l[1..])),
        "hex" => hex(all(&l[1..])),
        "cut" => {
            let s = all(&l[3..]);
            s[l[1].as_u64().unwrap() as usize..l[2].as_u64().map_or(s.len(), |n| n as usize)].to_owned()
        }
        "pairs" => {
            let s = all(&l[3..]);
            let pairs: Vec<_> = (0..s.len()).step_by(2).map(|i| format!("{}{}", text(&l[1]), &s[i..i + 2])).collect();
            pairs.join(text(&l[2]))
        }
        other => panic!("{other}"),
    }
}

#[test]
fn redaction_of_the_same_texts() {
    for c in list(&load("redaction"), "cases") {
        let input: String = c["in"].as_array().unwrap().iter().map(assemble).collect();
        let r = redaction::redact(&input);
        assert_eq!(
            json!(r.findings.iter().map(|f| f.detector).collect::<Vec<_>>()),
            c["found"],
            "{}",
            c["in"]
        );
        assert_eq!(
            (json!(sha256_hex(&r.text)), json!(r.class)),
            (c["out"].clone(), c["class"].clone()),
            "{} gave {:?}",
            c["in"],
            r.text
        );
    }
}

#[test]
fn signals_and_proposals() {
    let v = load("untrusted");
    for c in list(&v, "texts") {
        let w = untrusted::wrap_untrusted(text(&c["text"]), "ci-log").unwrap();
        for k in ["signals", "digest", "bytes", "data_class"] {
            assert_eq!(w[k], c[k], "{k} of {}", c["text"]);
        }
    }
    for c in list(&v, "proposals") {
        assert_eq!(json!(untrusted::parse_proposal(text(&c["text"])).err()), c["code"], "{}", c["text"]);
    }
}
