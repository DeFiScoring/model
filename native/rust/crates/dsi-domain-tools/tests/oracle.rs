//! The answers of the independent Python oracle (#125), through the same door that a specialist uses.
//!
//! The oracle was written by somebody else from the public rules, and shares no code with the engines. This file only renames
//! fields, and divides where a case asks for shares.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)]
mod common;
use common::run;
use dsi_replay::rational::Rat;
use serde_json::{Value, json};
use std::collections::BTreeMap;

const VECTORS: &str = include_str!("../../../../../migration/domain/finance/vectors/oracle.v1.jsonl");

fn rat(v: &Value) -> Rat {
    Rat::parse(v.as_str().unwrap_or("not a text")).unwrap()
}
/// The method and its input for a case.
fn question(family: &str, q: &Value) -> (&'static str, Value) {
    let same = |m| (m, q.clone());
    match family {
        "aave.account" => {
            let mut legs = q["legs"].clone();
            for (i, l) in legs.as_array_mut().unwrap().iter_mut().enumerate() {
                l["leg_id"] = i.to_string().into();
            }
            let snapshot = json!({ "schema": "dsi-lending-snapshot/1", "as_of": q["as_of"], "max_price_age_seconds": q["max_price_age_seconds"],
                "base_currency": { "decimals": q["base_decimals"] }, "accounts": [{ "account_id": "a", "legs": legs }] });
            ("lending.aave.accounts", json!({ "release": q["release"], "snapshot": snapshot }))
        }
        "comet.account" => same("lending.comet.account"),
        "comet.accrue" => same("lending.comet.accrue"),
        "comet.first_safe_price" => {
            let a = &q["asset"];
            let asset = json!({ "balance": a["balance"], "scale": a["scale"], "liquidate_factor": a["liquidate_factor"] });
            ("lending.comet.first_safe_price", json!({ "principal": q["principal"], "borrow_index": q["borrow_index"], "base": q["base"], "asset": asset }))
        }
        "comet.quote" => {
            let a = &q["asset"];
            let asset = json!({ "price": a["price"], "scale": a["scale"], "liquidation_factor": a["liquidation_factor"] });
            ("lending.comet.quote", json!({ "asset": asset, "base": q["base"], "storefront_factor": q["storefront_factor"], "amount": q["amount"] }))
        }
        "morpho.position" => same("lending.morpho.position"),
        "morpho.liquidate" => same("lending.morpho.liquidate"),
        "morpho.oracle_price" => {
            let side = |s: &Value| {
                let feed = |f: &Value| {
                    let seen = f["status"].as_str().is_none_or(|s| s == "observed");
                    json!({ "decimals": f["decimals"], "answer": if seen { f["answer"].clone() } else { Value::Null } })
                };
                let feeds: Vec<Value> = s["feeds"].as_array().unwrap().iter().map(feed).collect();
                json!({ "decimals": s["decimals"], "feeds": feeds, "sample": s["sample"], "assets": s["assets"] })
            };
            ("lending.morpho.oracle_price", json!({ "base": side(&q["base"]), "quote": side(&q["quote"]) }))
        }
        "stress.break_even_cascade" => {
            let positions = q["positions"].as_array().unwrap().iter().enumerate();
            let accounts: Vec<Value> = positions
                .map(|(i, p)| json!({ "id": i.to_string(), "debt": p["debt"], "collateral": { "x": { "quantity": p["units"], "threshold": p["threshold"] } } }))
                .collect();
            let bids: Vec<Value> = q["bids"].as_array().unwrap().iter().map(|b| json!({ "price": b[0], "size": b[1] })).collect();
            let v = json!({ "assets": { "x": { "price": q["price"], "oracle": "feed", "bids": bids } }, "oracles": { "feed": q["oracle"] }, "accounts": accounts,
                "shock": { "prices": { "x": q["shock"] }, "depth_lost": q["depth_lost"] }, "close_factor": q["close_factor"], "bonus": q["bonus"],
                "liquidations_paused": false, "max_rounds": q["max_rounds"], "min_repay": q["min_repay"] });
            ("stress.liquidation_cascade", v)
        }
        "aave.seizure" => same("lending.aave.seizure"),
        "measure.leverage" => same("exposure.leverage"),
        "measure.liquidation_price" => same("exposure.liquidation_price"),
        "stress.cascade" => {
            let mut v = q.clone();
            v["oracle"] = if q["oracle"] == "frozen" { "frozen" } else { "live" }.into();
            v["bids"] = q["bids"].as_array().unwrap().iter().map(|b| json!({ "price": b[0], "size": b[1] })).collect();
            ("stress.forced_selling", v)
        }
        _ => panic!("no method for {family}"),
    }
}
/// The answer in the fields of the oracle.
fn renamed(family: &str, r: &Value) -> Value {
    match family {
        "aave.account" => {
            let (a, f, x) = (&r["accounts"][0], &r["accounts"][0]["fixed"], &r["accounts"][0]["exact"]);
            json!({ "exact_health_factor": x["health_factor"], "exact_ltv": x["ltv"], "exact_buffer": x["buffer"],
                "total_collateral_base": f["total_collateral_base"], "total_debt_base": f["total_debt_base"],
                "average_threshold_bps": f["avg_liquidation_threshold_bps"], "average_ltv_bps": f["avg_ltv_bps"],
                "health_factor_wad": f["health_factor_wad"], "available_borrows_base": f["available_borrows_base"], "liquidatable": a["liquidation_eligible"] })
        }
        "stress.break_even_cascade" => {
            let end = &r["assets"]["x"];
            json!({ "state": if r["state"] == "not_converged" { "not_converged" } else { "settled" }, "units_sold": end["sold"], "debt_repaid": r["debt"]["repaid"],
                "debt_left": r["debt"]["remaining"], "oracle_price": end["oracle_price"], "depth_left": end["depth_left"],
                "joint_sale_shortfall": r["stuck"]["joint_sale_shortfall"] })
        }
        _ => r.clone(),
    }
}
/// The one family that needs two methods and a division.
fn exposure(q: &Value) -> Value {
    let list = q["holdings"].as_array().unwrap();
    let held = |h: &Value| json!({ "holder": "one", "asset": h["group"], "value": h["value"], "backs": null });
    let Ok(look) = run("exposure.look_through", json!({ "holdings": list.iter().map(held).collect::<Vec<_>>(), "wraps": {} })) else {
        return json!({ "status": "unknown" });
    };
    let by = look.result["by_underlying"].as_object().unwrap();
    let c = run("exposure.concentration", json!({ "values": by.values().collect::<Vec<_>>(), "unattributed": "0" })).unwrap();
    if c.state == "abstained" {
        return json!({ "status": "unknown" });
    }
    let total = rat(&look.result["total"]);
    let part = |v: &Rat| v.div(&total).unwrap().to_string();
    let shares: serde_json::Map<String, Value> = by.iter().map(|(k, v)| (k.clone(), part(&rat(v)).into())).collect();
    let largest = by.values().map(rat).fold(Rat::zero(), Rat::max);
    let hhi = rat(&c.result["lower"]);
    json!({ "status": "ok", "value": { "total": total.to_string(), "shares": shares, "largest": part(&largest), "hhi": hhi.to_string(),
        "effective_number": Rat::one().div(&hhi).unwrap().to_string() } })
}

/// The engine may state too high an upper end, and never one that is too low.
fn check_shortfall(id: &str, want: &Value, got: &Value) {
    if want.is_null() {
        assert!(got["value"].is_null(), "{id}: a cascade that did not settle has no number");
        return;
    }
    let ends = if got["value"].is_null() { (&got["bounds"]["lower"], &got["bounds"]["upper"]) } else { (&got["value"], &got["value"]) };
    assert_eq!(ends.0, &want["lower"], "{id}");
    assert!(rat(ends.1) >= rat(&want["worst_case"]), "{id}");
    assert_eq!(got["left_out"], want["left_out"], "{id}");
}

#[test]
fn every_reference_answer_comes_back_through_the_tool() {
    let mut agreed: BTreeMap<String, u32> = BTreeMap::new();
    for line in VECTORS.lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        let (case, want) = (&row["case"], &row["expected"]);
        let (id, family) = (case["id"].as_str().unwrap(), case["family"].as_str().unwrap());
        *agreed.entry(family.to_owned()).or_default() += 1;
        if family == "measure.exposure" {
            let got = exposure(&case["input"]);
            assert_eq!((&got["status"], &got["value"]), (&want["status"], &want["value"]), "{id}");
            continue;
        }
        let (method, input) = question(family, &case["input"]);
        let got = run(method, input);
        match want["status"].as_str().unwrap() {
            "ok" => {
                let got = got.unwrap_or_else(|e| panic!("{id}: {e}"));
                let mut value = want["value"].clone();
                if let Some(range) = value.as_object_mut().unwrap().remove("shortfall") {
                    check_shortfall(id, &range, &got.result["shortfall"]);
                }
                assert_eq!(renamed(family, &got.result), value, "{id}");
            }
            // The oracle and the engine may name another reason. Neither may give a number.
            "unknown" => assert!(got.as_ref().is_ok_and(|a| a.state == "abstained" || a.reason == Some("price_not_usable")), "{id}: {got:?}"),
            _ => assert!(got.is_err(), "{id}: {got:?}"),
        }
    }
    assert_eq!((agreed.len(), agreed.values().sum::<u32>()), (14, 700));
}
