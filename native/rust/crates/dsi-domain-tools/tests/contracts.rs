//! What the published Aave contracts answered, compared through the tool.
//!
//! `migration/domain/finance/contract/aave.py` compiled the packages of v3.3 to v3.6 and asked them. Nothing of this crate was
//! involved, and no contract source is in this repository. `DSI_AAVE_CASES` names a file with other cases of the same form.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)]
mod common;
use common::run;
use serde_json::{Value, json};
use std::collections::BTreeMap;

const FROZEN: &str = include_str!("../../../../../migration/domain/finance/vectors/aave-contracts.v1.jsonl");

#[test]
fn the_contracts_and_the_tool_say_the_same_to_the_last_unit() {
    let other = std::env::var("DSI_AAVE_CASES").ok().map(|p| std::fs::read_to_string(p).unwrap());
    let mut seen: BTreeMap<String, usize> = BTreeMap::new();
    let mut wrong = vec![];
    for line in other.as_deref().unwrap_or(FROZEN).lines() {
        let v: Value = serde_json::from_str(line).unwrap();
        let (family, q, want) = (v["family"].as_str().unwrap(), &v["question"], &v["answer"]);
        let (method, fields): (&str, &[&str]) = match family {
            "seizure" => ("lending.aave.seizure", &["outcome", "repaid", "to_liquidator", "protocol_fee"]),
            "rates" => ("lending.aave.rates", &["supply_rate", "borrow_rate"]),
            "interest" => ("lending.aave.interest", &["linear", "compound"]),
            other => panic!("unknown family {other}"),
        };
        let got = match run(method, q.clone()) {
            Err(code) if family == "rates" && code == "rate_parameters" => json!({ "refused": true }),
            Err(code) => json!(code),
            Ok(a) => fields.iter().filter(|k| !a.result[**k].is_null()).map(|k| ((*k).to_owned(), a.result[*k].clone())).collect(),
        };
        let kind = if family == "seizure" {
            want["outcome"].as_str().unwrap()
        } else if want["refused"] == true {
            "refused"
        } else {
            "number"
        };
        *seen.entry(format!("{} {family} {kind}", q["release"].as_str().unwrap())).or_default() += 1;
        if &got != want {
            wrong.push(format!("{line}\n  tool: {got}"));
        }
    }
    assert!(wrong.is_empty(), "{} differ, for example\n{}", wrong.len(), wrong.iter().take(3).cloned().collect::<Vec<_>>().join("\n"));
    if other.is_none() {
        // Every release has cases of every kind, so an empty file is no agreement.
        assert_eq!(seen.len(), 4 * 6, "{seen:?}");
    }
    println!("{seen:?}");
}
