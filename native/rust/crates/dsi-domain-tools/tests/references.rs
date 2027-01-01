//! Frozen reference answers, through the tool.
//!
//! `risk-reference` was calculated by independent Python programs. The tapes, the registers and the positions of one owner are
//! answers of the replaced code.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)]
mod common;
use common::{ask, call, put, result, run};
use dsi_replay::canonical::digest;
use serde_json::{Value, json};
use std::collections::BTreeMap;

const RISK: &str = include_str!("../../../../../migration/domain/finance/vectors/risk-reference.v1.jsonl");
const LENDING: &str = include_str!("../../../../../migration/domain/finance/vectors/lending.v1.jsonl");
const TAPES: &str = include_str!("../../../../../migration/domain/chain/vectors/tapes.v1.jsonl");
const SITUATIONS: &str = include_str!("../../../../../migration/domain/monitoring/vectors/completeness.v1.jsonl");
const REGISTERS: &str = include_str!("../../../../../migration/domain/monitoring/vectors/assurance.v1.jsonl");

fn lines(s: &str) -> impl Iterator<Item = Value> + '_ {
    s.lines().map(|l| serde_json::from_str(l).unwrap())
}
/// Everything of an object but one field, and that field.
fn split(v: &Value, k: &str) -> (Value, Value) {
    let mut v = v.clone();
    let one = v.as_object_mut().unwrap().remove(k).unwrap();
    (v, one)
}

/// The reference solves the equation exactly. The published loop stops within a few units.
fn stable(j: &Value, want: &Value) {
    let decimals: Vec<u32> = j["decimals"].as_array().unwrap().iter().map(|d| u32::try_from(d.as_u64().unwrap()).unwrap()).collect();
    let rates: Vec<String> = decimals.iter().map(|d| 10u128.pow(36 - d).to_string()).collect();
    let q = json!({ "pool": { "balances": j["balances"], "rates": rates, "amp": j["amp"] }, "from": 0, "to": 1, "amount_in": j["dx"], "fee": "0", "admin_fee": "0" });
    let r = result("liquidity.stable_swap", q);
    let whole = |v: &Value| v.as_str().unwrap().parse::<i128>().unwrap();
    let unit = 10i128.pow(18 - decimals[1]);
    assert!((whole(&r["invariant_before"]) - whole(&want[0])).abs() <= 20, "{j}");
    assert!((whole(&r["amount_out"]) * unit - whole(&want[1])).abs() <= unit + 20, "{j}");
    assert!(whole(&r["invariant_after"]) + 20 >= whole(&r["invariant_before"]), "a swap takes nothing out of the pool: {j}");
}

#[test]
fn the_independent_risk_references_agree() {
    let mut seen = BTreeMap::new();
    for v in lines(RISK) {
        let (kind, j, want) = (v["kind"].as_str().unwrap(), &v["input"], &v["want"]);
        let got = match kind {
            "clearing" => result("stress.clearing", j.clone())["payments"].clone(),
            "swap" => {
                let r = result("liquidity.constant_product", json!({ "amount_in": j["x"], "reserve_in": j["a"], "reserve_out": j["b"] }));
                let exact = result("liquidity.exact_output", json!({ "amount_out": j["y"], "reserve_in": j["a"], "reserve_out": j["b"] }));
                json!([r["amount_out"], exact["amount_in"], r["slippage_ppm"]])
            }
            "peg" => {
                let side = |s: &str| {
                    let m = json!({ "decimals": j["d"], "fee_in": j["fee"], "fee_out": j["fee"], "reserve": j["x"], "side": s, "units": j["x"] });
                    result("stress.peg_module", m)["coins"].clone()
                };
                json!([side("sell"), side("buy")])
            }
            "run" => {
                let (issuer, demand) = split(j, "demand");
                let r = result("stress.redemption_run", json!({ "issuer": issuer, "demand": demand }));
                json!([r["paid"], r["sale_loss"], r["backing_of_the_rest"]])
            }
            "ltv" => {
                let (c, factor) = split(&j["c"], "factor");
                let ratio = result("exposure.loan_to_value", json!({ "collateral": [c], "debts": [j["debt"]] }));
                let room = json!({ "collateral": [{ "amount": c, "factor": factor }], "debts": [j["debt"]], "asset": j["debt"] });
                json!([ratio["ratio"], result("exposure.borrow_capacity", room)["units"]])
            }
            "factors" => {
                let r = result("exposure.factor_loss", json!({ "positions": j["pos"], "shocks": j["sh"] }));
                json!([r["total"], r["largest_factor_alone"]])
            }
            "queue" => {
                let q = json!({ "requests": j["requests"], "max_rate": j["rate"], "budget": j["budget"], "not_after": j["limit"] });
                let r = result("liquidity.withdrawal_queue", q);
                Value::from(r["finalized"].as_array().unwrap().iter().map(|f| f["paid"].clone()).chain([r["budget_left"].clone()]).collect::<Vec<_>>())
            }
            "depend" => {
                let links = j["links"].as_array().unwrap().iter().map(|l| json!({ "from": l[0], "to": l[1], "kind": "backing" })).collect::<Vec<_>>();
                let r = result("exposure.dependency", json!({ "holdings": j["holdings"], "links": links, "incomplete": [] }));
                let one = |t: &Value| json!(format!("{}={}", t["name"].as_str().unwrap(), t["value"].as_str().unwrap()));
                Value::from(r["things"].as_array().unwrap().iter().map(one).collect::<Vec<_>>())
            }
            "pool" => {
                let sum = |k: &str, more: u128| (j[k].as_str().unwrap().parse::<u128>().unwrap() + more).to_string();
                let times = |k: &str| j[k].as_str().unwrap().parse::<u128>().unwrap() * 1_000_000_000;
                let add =
                    |pool: Value, a: String, b: String| result("liquidity.pool_shares", json!({ "pool": pool, "step": { "deposit": { "a": a, "b": b } } }));
                let first = add(json!({ "a": "0", "b": "0", "supply": "0" }), sum("a", 2_000), sum("b", 2_000));
                let next = add(first["next"].clone(), sum("x", times("a")), sum("y", times("b")));
                // The last one is a square root alone, which is no question about a pool.
                json!([first["shares"], next["shares"], want[2]])
            }
            "vault" => {
                let step = |step: &str, amount: &Value| {
                    let v = json!({ "vault": { "assets": j["a"], "supply": j["s"], "offset": j["o"] }, "step": step, "amount": amount });
                    run("shares.vault", v).map(|a| a.result)
                };
                let shares = |r: Result<Value, _>| r.map_or(json!("-1"), |r| r["shares"].clone());
                // The last one is what all shares are worth.
                let all = step("redeem", &j["s"]).unwrap()["assets"].clone();
                json!([step("deposit", &j["x"]).unwrap()["shares"], step("mint", &j["x"]).unwrap()["assets"], shares(step("withdraw", &j["x"])), all])
            }
            "fees" => {
                let step = |step: &str| {
                    let v = json!({ "vault": { "assets": j["a"], "supply": j["s"], "offset": j["o"] }, "entry_fee_bps": j["entry"], "exit_fee_bps": j["exit"],
                        "cash": j["a"], "step": step, "amount": j["x"] });
                    run("shares.vault_with_fees", v).map(|a| a.result)
                };
                let or = |r: Result<Value, _>, k: &str| r.map_or(json!("-1"), |r| r[k].clone());
                json!([step("deposit").unwrap()["shares"], or(step("redeem"), "assets"), or(step("withdraw"), "shares")])
            }
            "stake" => {
                let r = result("shares.staking", json!({ "pooled_ether": j["a"], "total_shares": j["b"], "amount": j["x"] }));
                json!([r["shares_for_ether"], r["ether_for_shares"], r["ether_for_shares_up"]])
            }
            "ranged" => {
                let r = result(
                    "liquidity.range_position",
                    json!({ "range": { "liquidity": j["L"], "lower": j["lower"], "upper": j["upper"] }, "sqrt_price": j["p"] }),
                );
                json!([r["a"], r["b"]])
            }
            "stable" => {
                stable(j, want);
                *seen.entry(kind.to_owned()).or_insert(0) += 1;
                continue;
            }
            // Statistics and a protocol fee have no method here.
            "stats" | "extra" | "growth" => continue,
            other => panic!("{other}"),
        };
        assert_eq!(&got, want, "{kind} {j}");
        *seen.entry(kind.to_owned()).or_insert(0) += 1;
    }
    assert_eq!((seen.len(), seen.values().sum::<i32>()), (14, 840));
}

fn tape(network: &str, input: &Value) -> Value {
    let v = put(put(call("chain.replay", input.clone()), "chain_id", json!(network)), "evidence.0.chain_id", json!(network));
    put(put(v, "as_of", json!("2026-02-01T00:00:00Z")), "max_age_seconds", json!(u32::MAX))
}

#[test]
fn recorded_histories_end_in_the_same_state_also_after_a_checkpoint() {
    let (mut checked, mut halted, mut refused) = (0, 0, BTreeMap::<_, usize>::new());
    for v in lines(TAPES) {
        let (t, want) = (&v["tape"], &v["want"]);
        // A replay that has to refuse a message in the middle is a refusal here, and a fleet has several networks.
        if t["networks"].is_array() || want["codes"].as_array().unwrap().iter().any(|c| !c.is_null()) {
            continue;
        }
        let network = t["network"].as_str().unwrap();
        let start = json!({ "position": 100, "hash": "g100", "total_work": null });
        let one = |start: Value, checkpoint: Value, rewind: Value, messages: &[Value], through: &str| json!({ "start": start, "checkpoint": checkpoint, "max_rewind": rewind, "messages": messages, "through": through, "return_checkpoint": true });
        let messages = t["messages"].as_array().unwrap();
        for through in ["head", "finalized"] {
            let q = one(start.clone(), Value::Null, t["max_rewind"].clone(), messages, through);
            let whole = match ask(&tape(network, &q)) {
                Ok(whole) => whole,
                Err(code) => {
                    *refused.entry(code).or_default() += 1;
                    continue;
                }
            };
            let expected = &want["view"][through];
            assert_eq!(whole.result["status"], want["view"]["status"]);
            assert_eq!(whole.result["checkpoint"]["digest"], want["view"]["checkpoint"]);
            assert_eq!(whole.result["projection"]["digest"], expected["digest"]);
            if expected["served"] == true {
                let held: serde_json::Map<String, Value> = whole.result["projection"]["balances"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .map(|b| (b["account"].as_str().unwrap().to_owned(), b["balance"].clone()))
                    .collect();
                assert_eq!(Value::Object(held), expected["balances"]);
            } else {
                assert_eq!((whole.state, whole.reason), ("partial", Some("replay_halted")));
                halted += 1;
            }
            // In two halves, with a restart between them.
            let (first, second) = messages.split_at(messages.len() / 2);
            let a = ask(&tape(network, &one(start.clone(), Value::Null, t["max_rewind"].clone(), first, through))).unwrap();
            let mut resume = tape(network, &one(Value::Null, a.result["checkpoint"].clone(), Value::Null, second, through));
            let captured = resume["as_of"].clone();
            resume["evidence"][0]["digest"] = a.result["checkpoint"]["digest"].clone();
            resume["evidence"][0]["observed_at"] = captured.clone();
            resume["evidence"][0]["known_at"] = captured;
            let b = ask(&resume).unwrap();
            assert_eq!(b.result, whole.result);
            let changed = put(a.result["checkpoint"].clone(), "digest", json!("0".repeat(64)));
            assert!(ask(&tape(network, &one(Value::Null, changed, Value::Null, second, through))).is_err());
            checked += 1;
        }
    }
    assert!(checked >= 20 && halted > 0, "{checked} {halted}");
    assert!(refused.is_empty(), "{refused:?}");
}

/// How the tool has to mark each situation of #230 that has one time and no withdrawn source, written by hand.
/// Only a claim that applies with everything compared, or one that surely does not apply, is a whole answer.
const MARKS: [(&str, Option<&str>); 21] = [
    ("complete", None),
    ("no_source_or_compiler", Some("comparison_incomplete")),
    ("no_chain", Some("comparison_incomplete")),
    ("other_chain", Some("records_contradict")),
    ("no_code", Some("comparison_incomplete")),
    ("no_deployment", Some("comparison_incomplete")),
    ("other_source", None),
    ("upgraded", None),
    ("rolled_back", None),
    ("same_code_without_source", Some("comparison_incomplete")),
    ("disputed_finding", None),
    ("closed_finding", None),
    ("reopened_finding", None),
    ("expired", None),
    ("no_period", Some("comparison_incomplete")),
    ("report_withdrawn", None),
    ("internal_review", None),
    ("proof_of_unknown_origin", Some("comparison_incomplete")),
    ("compiler_without_optimizer", Some("comparison_incomplete")),
    ("unrecorded_dependency", Some("comparison_incomplete")),
    ("unknown_claim", Some("claim_unknown")),
];

#[test]
fn a_review_is_whole_only_when_everything_was_compared() {
    let mut marks = vec![];
    let mut asked = None;
    for v in lines(SITUATIONS) {
        let (a, want) = (&v["ask"], &v["want"]);
        if a["effective_at"] != a["known_at"] || a["withdrawn"] != json!([]) {
            continue;
        }
        let mut q = call("assurance.claim", json!({ "records": v["records"], "claim_id": a["claim_id"] }));
        for (path, x) in [("as_of", &a["known_at"]), ("chain_id", &a["chain_id"]), ("evidence.0.chain_id", &a["chain_id"])] {
            q = put(q, path, x.clone());
        }
        q = put(q, "max_age_seconds", json!(u32::MAX));
        let got = ask(&q).unwrap();
        marks.push((v["name"].as_str().unwrap().to_owned(), got.reason));
        assert_eq!(got.state, ["calculated", "partial", "abstained"][got.reason.map_or(0, |r| 1 + usize::from(r == "claim_unknown"))]);
        if got.state != "abstained" {
            for (k, x) in got.result["completeness"].as_object().unwrap() {
                assert_eq!(x, &want[k], "{} {k}", v["name"]);
            }
            assert_eq!(got.result["state"], want["state"]);
        }
        asked = Some(q);
    }
    assert_eq!(marks, MARKS.map(|(n, r)| (n.to_owned(), r)));
    let q = asked.unwrap();
    assert_eq!(ask(&put(q.clone(), "chain_id", Value::Null)).unwrap_err(), "chain_required");
    assert_eq!(ask(&put(q, "method_version", json!("1"))).unwrap_err(), "method_version_unknown");
}

#[test]
fn recorded_reviews_give_the_same_verdict() {
    let (mut checked, mut gaps) = (0, 0);
    for v in lines(REGISTERS) {
        // The old recording goes on after a refused record. The tool refuses such a register.
        let records: Vec<Value> = v["job"]["add"]
            .as_array()
            .unwrap()
            .iter()
            .zip(v["want"]["added"].as_array().unwrap())
            .filter(|(_, d)| !d.as_str().unwrap().starts_with('!'))
            .map(|(r, _)| r.clone())
            .collect();
        for (q, want) in v["job"]["ask"].as_array().unwrap().iter().zip(v["want"]["answers"].as_array().unwrap()) {
            let (kind, last) = (q[0].as_str().unwrap(), q.as_array().unwrap().len() - 1);
            let old = |c: Value, t: &Value| {
                put(
                    put(put(c, "as_of", t.clone()), "evidence.0.observed_at", json!("2020-01-01T00:00:00Z")),
                    "evidence.0.known_at",
                    json!("2020-01-01T00:00:00Z"),
                )
            };
            let asked = match kind {
                // The tool has one time only: the moment of the question.
                "evaluate" if q[2] == q[3] => old(call("assurance.claim", json!({ "records": records, "claim_id": q[1] })), &q[2]),
                "gaps" if last == 4 && q[4].is_u64() => {
                    old(call("assurance.gaps", json!({ "deployment_id": q[1], "held": q[2], "max_age_days": q[4] })), &q[3])
                }
                _ => continue,
            };
            let got = ask(&put(asked, "max_age_seconds", json!(u32::MAX)));
            if let Some(code) = want.as_str() {
                assert_eq!(got.unwrap_err(), code.trim_start_matches('!'));
                continue;
            }
            let got = got.unwrap();
            if want["state"] == "unknown_claim" {
                assert_eq!(got.reason, Some("claim_unknown"));
            } else {
                let mut got = got.result;
                if let Some(added) = got.as_object_mut().unwrap().remove("completeness") {
                    assert_eq!(added["answer_digest"], digest(want).unwrap());
                }
                assert_eq!(digest(&got).unwrap(), digest(want).unwrap(), "{kind}");
            }
            *(if kind == "gaps" { &mut gaps } else { &mut checked }) += 1;
        }
    }
    assert!(checked >= 40 && gaps >= 20, "{checked} {gaps}");
    assert_eq!(run("assurance.claim", json!({ "records": [], "claim_id": "x" })).unwrap().reason, Some("claim_unknown"));
}

#[test]
fn positions_of_one_owner_have_the_recorded_verdict() {
    let read = |v: &Value| match v["status"] == "observed" {
        true => json!({ "value": { "value": v["value"], "block": v["block"], "updated_at": v["updated_at"] } }),
        false => json!({ "failed": v["reason"] }),
    };
    let comet = |p: &Value| {
        let asset = |a: &Value| json!({ "id": a["id"], "balance": read(&a["balance"]), "price": read(&a["price"]), "scale": a["scale"], "liquidate_factor": a["liquidateFactor"] });
        json!({ "id": p["id"], "principal": read(&p["principal"]), "borrow_index": read(&p["borrow_index"]), "base_price": read(&p["base"]["price"]),
            "base_scale": p["base"]["scale"], "assets": p["assets"].as_array().unwrap().iter().map(asset).collect::<Vec<_>>(), "assets_listed": p["assets_listed"] })
    };
    let morpho = |p: &Value| {
        let m = &p["market"];
        json!({ "id": p["id"], "shares": read(&p["shares"]), "collateral": read(&p["collateral"]), "price": read(&p["price"]), "lltv": p["lltv"],
            "borrow_assets": read(&m["borrowAssets"]), "borrow_shares": read(&m["borrowShares"]), "last_update": read(&m["last_update"]), "rate": read(&m["rate"]) })
    };
    let mut states: BTreeMap<String, usize> = BTreeMap::new();
    for v in lines(LENDING).filter(|v| v["kind"] == "portfolio") {
        let (j, want) = (&v["input"], &v["want"]);
        let of = |kind: &str| j["positions"].as_array().unwrap().iter().filter(|p| p["kind"] == kind).map(|p| p["position"].clone()).collect::<Vec<_>>();
        let searched: Vec<Value> = j["searched"].as_array().unwrap().iter().map(|s| json!({ "place": s["id"], "answered": s["complete"] })).collect();
        let q = json!({ "block": j["context"]["block"], "max_price_age_seconds": j["context"]["max_price_age"], "comet": of("comet").iter().map(comet).collect::<Vec<_>>(),
            "morpho": of("morpho").iter().map(morpho).collect::<Vec<_>>(), "searched": searched });
        // 10000 seconds, the moment of every recorded question.
        assert_eq!(j["context"]["as_of"], 10_000);
        let mut c = put(call("exposure.positions", q), "as_of", json!("1970-01-01T02:46:40Z"));
        for k in ["observed_at", "known_at"] {
            c = put(c, &format!("evidence.0.{k}"), json!("1970-01-01T02:46:00Z"));
        }
        match ask(&c) {
            Err(code) => assert_eq!(code, want["error"].as_str().unwrap_or("no error was recorded"), "{j}"),
            Ok(a) => {
                let r = &a.result["current"];
                for k in ["state", "breached", "undetermined", "unanswered"] {
                    assert_eq!(r[k], want[k], "{k}: {j}");
                }
                assert_eq!((&r["lowest_health"], &r["lowest_health_at_most"]), (&want["lowest_health"]["exact"], &want["lowest_health"]["at_most"]), "{j}");
                let unread = a.result["positions"].as_array().unwrap().iter().any(|p| p["unread"] != json!([])) || r["unanswered"] != json!([]);
                assert_eq!((a.state, a.reason), if unread { ("partial", Some("values_not_read")) } else { ("calculated", None) });
                *states.entry(r["state"].as_str().unwrap().into()).or_default() += 1;
            }
        }
    }
    assert!(states.len() == 3 && states.values().sum::<usize>() >= 20, "{states:?}");
}
