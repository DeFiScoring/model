//! The shared known answers in `migration/contracts/vectors`.
#![allow(clippy::unwrap_used, clippy::panic)]
use dsi_contracts::contract::{Ask, CONTRACTS, assert_contract, decision_refusal, in_scope, problems};
use dsi_contracts::envelope::{AUTHORIZATION_TYPE, pae};
use dsi_contracts::exact::{is_decimal, is_integer, is_uint256};
use dsi_contracts::json::{parse, parse_legacy};
use dsi_contracts::time::{utc_millis, utc_text};
use dsi_contracts::{Kind, Value, canonical, digest, pretty};
use ed25519_dalek::{Signature, Signer as _, SigningKey};

fn load(name: &str) -> Value {
    let path = format!("{}/../../../../migration/contracts/vectors/{name}.v1.json", env!("CARGO_MANIFEST_DIR"));
    parse(&std::fs::read(path).unwrap()).unwrap()
}
fn cases<'a>(v: &'a Value, key: &str) -> &'a [Value] {
    let list = v[key].as_array().unwrap();
    assert!(!list.is_empty());
    list
}
fn s(v: &Value) -> &str {
    v.as_str().unwrap()
}

/// Base64 without a library, because only these tests need it.
fn base64(text: &str) -> Vec<u8> {
    let (mut out, mut bits, mut held) = (Vec::new(), 0u32, 0);
    for c in text.bytes().filter(|c| *c != b'=') {
        let six = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/".iter().position(|x| *x == c).unwrap();
        bits = bits << 6 | u32::try_from(six).unwrap();
        held += 6;
        if held >= 8 {
            held -= 8;
            out.push((bits >> held & 0xff) as u8);
        }
    }
    out
}

#[test]
fn documents() {
    let v = load("documents");
    for c in cases(&v, "accepted") {
        let (name, text) = (s(&c["name"]), s(&c["text"]).as_bytes());
        match c["strict"].as_str() {
            None => {
                let value = parse(text).unwrap_or_else(|e| panic!("{name}: {e}"));
                assert_eq!(canonical(&value).unwrap(), s(&c["canonical"]), "{name}");
                assert_eq!(digest(&value).unwrap(), s(&c["digest"]), "{name}");
                assert_eq!(pretty(&value).unwrap(), s(&c["pretty"]), "{name}");
            }
            Some(code) => assert_eq!(parse(text).unwrap_err().code, code, "{name}"),
        }
        // An old document can be read again, except when Rust text cannot hold it.
        let old = parse_legacy(text);
        if c["canonical"].is_null() || c["strict"] == "lone_surrogate" {
            assert!(old.is_err(), "{name}");
        } else {
            let old = old.unwrap();
            assert_eq!(digest(&old).unwrap(), s(&c["digest"]), "{name}");
            assert_eq!(pretty(&old).unwrap(), s(&c["pretty"]), "{name}");
        }
    }
    for c in cases(&v, "refused") {
        let bytes = base64(s(&c["base64"]));
        let e = parse(&bytes).unwrap_err();
        assert_eq!((e.kind, e.code.as_str()), (Kind::Usage, s(&c["strict"])), "{}", c["name"]);
        assert!(parse_legacy(&bytes).is_err(), "{}", c["name"]);
    }
}

#[test]
fn numbers_built_in_code_fail_closed() {
    for v in [Value::from(u64::MAX), Value::from(i64::MIN), Value::from(9_007_199_254_740_992_i64)] {
        assert_eq!(canonical(&v).unwrap_err().code, "unsafe_integer");
    }
}

fn change(value: &Value, changes: &Value) -> Value {
    let mut value = value.clone();
    for (pointer, new) in changes.as_object().unwrap() {
        let Some((parent, last)) = pointer.rsplit_once('/') else {
            value = new.clone();
            continue;
        };
        match value.pointer_mut(parent).unwrap() {
            Value::Object(m) if new.get("$delete").is_some() => {
                m.remove(last).unwrap();
            }
            Value::Object(m) => {
                m.insert(last.into(), new.clone());
            }
            Value::Array(a) => {
                a.truncate(last.parse().unwrap());
                a.push(new.clone());
            }
            _ => panic!("bad pointer"),
        }
    }
    value
}

#[test]
fn contracts() {
    let v = load("contracts");
    for c in cases(&v, "cases") {
        let contract = s(&c["contract"]);
        let value = change(&v["samples"][contract], &c["changes"]);
        let found = problems(contract, &value).unwrap();
        assert_eq!(Value::from(found.clone()), c["problems"], "{contract} {}", c["name"]);
        assert_eq!(assert_contract(contract, &value).is_ok(), found.is_empty());
    }
    assert_eq!(cases(&v, "cases").iter().filter(|c| c["name"] == "sample").count(), CONTRACTS.len());
    assert_eq!(problems("nope", &Value::Null).unwrap_err().code, "unknown_contract");
    let e = assert_contract("task", &Value::Null).unwrap_err();
    assert_eq!((e.kind, e.to_string().as_str()), (Kind::Usage, "invalid_task: schema:/:type"));
    for c in cases(&v, "decisions") {
        let a = &c["ask"];
        let ask = Ask { kind: s(&a["kind"]), subject_kind: s(&a["subjectKind"]), subject: &a["subject"], at: s(&a["at"]) };
        assert_eq!(decision_refusal(&c["decision"], &ask).unwrap_or("allowed"), s(&c["reason"]), "{}", c["name"]);
    }
    for c in cases(&v, "scopes") {
        let scopes: Vec<_> = c["scopes"].as_array().unwrap().iter().map(s).collect();
        assert_eq!(in_scope(s(&c["path"]), &scopes), c["inside"], "{}", c["path"]);
    }
}

#[test]
fn times() {
    for c in cases(&load("times"), "cases") {
        let text = s(&c["text"]);
        assert_eq!(utc_millis(text), c["millis"].as_i64(), "{text}");
        if let Some(ms) = utc_millis(text) {
            assert_eq!(utc_text(ms).unwrap(), if text.contains('.') { text.to_owned() } else { text.replace('Z', ".000Z") });
        }
    }
    assert_eq!((utc_text(253_402_300_800_000), utc_text(-62_167_219_200_001)), (None, None));
    assert_eq!(utc_millis("2026-01-01T00:00:0\u{e9}Z"), None);
}

#[test]
fn exact_amounts() {
    for c in cases(&load("exact"), "cases") {
        let t = s(&c["text"]);
        assert_eq!((is_integer(t), is_decimal(t), is_uint256(t)), (c["integer_string"] == true, c["decimal_string"] == true, c["uint256"] == true), "{t:?}");
    }
}

#[test]
fn signatures() {
    let v = load("signatures");
    assert_eq!(v["payload_type"], AUTHORIZATION_TYPE);
    let hex = s(&v["seed_hex"]);
    let seed: Vec<u8> = (0..32).map(|i| u8::from_str_radix(&hex[2 * i..2 * i + 2], 16).unwrap()).collect();
    let key = SigningKey::from_bytes(&seed.try_into().unwrap());
    for c in cases(&v, "cases") {
        let body = canonical(&c["statement"]).unwrap();
        assert_eq!(base64(s(&c["envelope"]["payload"])), body.as_bytes());
        let signed = pae(AUTHORIZATION_TYPE, body.as_bytes());
        assert_eq!(signed, base64(s(&c["pae_base64"])));
        let old = Signature::from_slice(&base64(s(&c["envelope"]["signatures"][0]["sig"]))).unwrap();
        assert_eq!(key.sign(&signed), old);
        key.verifying_key().verify_strict(&signed, &old).unwrap();
        // The same body with another type has another signature.
        assert!(key.verifying_key().verify_strict(&pae("application/json", body.as_bytes()), &old).is_err());
    }
    let last = cases(&v, "cases").last().unwrap();
    let body = canonical(&last["statement"]).unwrap();
    assert_eq!(pae(s(&v["other_type"]["payload_type"]), body.as_bytes()), base64(s(&v["other_type"]["pae_base64"])));
}

#[test]
fn messages() {
    for c in cases(&load("messages"), "cases") {
        assert_eq!(Value::from(problems(s(&c["message"]), &c["value"]).unwrap()), c["problems"], "{}", c["name"]);
    }
}

#[test]
fn exit_codes_are_those_of_the_contract() {
    let path = format!("{}/../../../../contracts/exit-codes.v1.json", env!("CARGO_MANIFEST_DIR"));
    let text = String::from_utf8(std::fs::read(path).unwrap()).unwrap();
    let v = parse(text.as_bytes()).unwrap();
    let codes = v["codes"].as_object().unwrap();
    assert_eq!(codes.len(), Kind::ALL.len() + 1);
    assert!(text.contains("\"ok\""));
    for k in Kind::ALL {
        let c = &codes[k.name()];
        assert_eq!(c.get("exit").or(c.get("code")).unwrap_or(c), &Value::from(k.exit()), "{}", k.name());
        assert_eq!(Kind::from_name(k.name()), Some(k));
    }
    assert_eq!(Kind::from_name("ok"), None);
}

#[test]
fn a_contract_value_built_in_code_needs_a_digest() {
    let file = std::fs::read(concat!(env!("CARGO_MANIFEST_DIR"), "/../../../../migration/contracts/vectors/contracts.v1.json")).unwrap();
    let mut permission = dsi_contracts::json::parse(&file).unwrap()["samples"]["permission"].clone();
    assert_eq!(dsi_contracts::contract::problems("permission", &permission).unwrap(), [""; 0]);
    permission["max_bytes"] = Value::from(9_007_199_254_740_992_u64);
    assert_eq!(dsi_contracts::contract::problems("permission", &permission).unwrap(), ["rule:unsafe_integer"]);
}
