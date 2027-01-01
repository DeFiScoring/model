//! Small cases worked out by hand from the stated rule, for methods without an independent program.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)]
mod common;
use common::{ask, call, put, result, run};
use serde_json::{Value, json};

fn partial(method: &str, input: Value, why: &str) -> Value {
    let a = run(method, input).unwrap();
    assert_eq!((a.state, a.reason), ("partial", Some(why)));
    a.result
}
fn abstains(method: &str, input: Value, why: &str) {
    let a = run(method, input).unwrap();
    assert_eq!((a.state, a.reason, a.result), ("abstained", Some(why), Value::Null));
}

#[test]
fn one_pool_that_two_protocols_claim_is_not_counted_twice() {
    let claim = |who: &str, value: &str| json!({ "claimant": who, "pool": "p", "value": value });
    let q = |backing: Value| json!({ "claims": [claim("a", "60"), claim("b", "60")], "backing": backing });
    let r = result("exposure.reuse", q(json!({ "p": "80" })));
    let p = &r["pools"][0];
    assert_eq!((&p["claimed"], &p["counted"], &p["claims_per_unit"], &p["state"]), (&json!("120"), &json!("80"), &json!("3/2"), &json!("over_claimed")));
    assert_eq!(partial("exposure.reuse", q(json!({})), "backing_unknown")["pools"][0]["counted"], Value::Null);
}

#[test]
fn positions_that_share_a_feed_fail_together() {
    let on = |id: &str, value: &str, source: &str| json!({ "position_id": id, "holder": "h", "value": value, "source_id": source });
    let exposures = json!([on("1", "30", "feed-a"), on("2", "50", "feed-b"), on("3", "20", "feed-c")]);
    let r = result("exposure.common_oracle", json!({ "exposures": exposures, "upstreams": { "feed-a": "x", "feed-b": "x", "feed-c": "y" } }));
    let x = r["groups"].as_array().unwrap().iter().find(|g| g["group"] == "x").unwrap();
    assert_eq!((&x["value"], &x["share"]), (&json!("80"), &json!("4/5")));
    let r = partial("exposure.common_oracle", json!({ "exposures": exposures, "upstreams": { "feed-a": "x", "feed-b": "x" } }), "upstream_unknown");
    assert!(r["groups"].as_array().unwrap().iter().any(|g| g["independence_known"] == false));
}

#[test]
fn correlated_exposures_cannot_net_negative_values_or_merge_distinct_holders() {
    let b = |holder: &str, value: &str| json!({"position_id": "same", "holder": holder, "value": value, "source_id": "feed-b"});
    let a = json!({"position_id": "same", "holder": "owner-a", "value": "30", "source_id": "feed-a"});
    let q = |second: Value| json!({"exposures": [a, second], "upstreams": {"feed-a": "shared", "feed-b": "shared"}});
    let same = result("exposure.common_oracle", q(b("owner-a", "30")));
    let group = &same["groups"][0];
    assert_eq!((&group["value"], &group["share"], &group["sources"]), (&json!("30"), &json!("1"), &json!(["feed-a", "feed-b"])));
    assert_eq!(run("exposure.common_oracle", q(b("owner-b", "30"))).unwrap_err(), "position_holder_conflict");
    assert_eq!(run("exposure.common_oracle", q(b("owner-a", "-30"))).unwrap_err(), "negative_exposure");
}

#[test]
fn a_reserve_that_nobody_checked_gives_a_range() {
    let one =
        |id: &str, value: &str, haircut: &str, verified: bool| json!({ "id": id, "value": value, "haircut": haircut, "verified": verified, "liquid": true });
    let q = |reserves: Value| json!({ "reserves": reserves, "liabilities": "100" });
    let r = partial("stress.stablecoin_backing", q(json!([one("bills", "90", "0.1", true), one("loan", "40", "0.5", false)])), "reserves_not_verified");
    // 90*0.9 = 81 is sure, and 40*0.5 = 20 more is possible.
    assert_eq!((&r["ratio"]["lower"], &r["ratio"]["upper"], &r["state"]), (&json!("81/100"), &json!("101/100"), &json!("unknown")));
    assert_eq!(result("stress.stablecoin_backing", q(json!([one("bills", "90", "0.1", true)])))["state"], "short");
}

#[test]
fn only_the_bids_above_the_limit_pay() {
    let level = |price: &str, size: &str| json!({ "price": price, "size": size });
    let book = json!([level("99", "5"), level("90", "100"), level("100", "5")]);
    let q = |levels: Value| json!({ "levels": levels, "quantity": "12", "reference": "100", "limit": "95" });
    let r = partial("liquidity.depth", q(book.clone()), "book_exhausted");
    assert_eq!((&r["filled"], &r["unfilled"], &r["proceeds"]), (&json!("10"), &json!("2"), &json!("995")));
    assert_eq!(result("liquidity.depth", put(q(book), "quantity", json!("10")))["unfilled"], "0", "just enough");
    abstains("liquidity.depth", q(json!([])), "no_depth_recorded");
}

#[test]
fn a_bridge_counts_each_message_once_in_any_order() {
    let e = |kind: &str, id: &str, amount: &str, last: bool| json!({ "kind": kind, "message_id": id, "amount": amount, "final": last });
    let tape = [e("mint", "1", "70", true), e("lock", "1", "70", true), e("lock", "2", "30", true), e("lock", "2", "30", true)];
    let r = result("bridge.reconcile", json!({ "events": tape }));
    assert_eq!([&r["locked"], &r["claims"], &r["in_flight"], &r["unbacked"]], ["100", "70", "30", "0"].map(Value::from).each_ref());
    let mut back = tape.to_vec();
    back.reverse();
    assert_eq!(result("bridge.reconcile", json!({ "events": back })), r);
    let r = partial("bridge.reconcile", json!({ "events": [e("mint", "9", "5", true)] }), "messages_contradict");
    assert_eq!((&r["unbacked"], &r["covered"]), (&json!("5"), &json!(false)));
}

/// Seconds of 2026-01-01T00:00:00Z.
const T: i64 = 1_767_225_600;
fn feed(answer: &str, age: i64) -> Value {
    json!({ "rounds": [{ "round": 7, "answer": answer, "updated_at": T - age }], "max_age_seconds": 3600 })
}
#[test]
fn a_price_is_as_old_as_the_question_makes_it() {
    let r = result("oracle.reading", feed("250000000", 3600));
    assert_eq!((&r["state"], &r["answer"], &r["age"]), (&json!("fresh"), &json!("250000000"), &json!(3600)));
    assert_eq!(partial("oracle.reading", feed("250000000", 3601), "price_stale")["state"], "stale");
    partial("oracle.reading", feed("0", 1), "price_invalid");
    partial("oracle.reading", feed("-5", 1), "price_invalid");
    abstains("oracle.reading", json!({ "rounds": [], "max_age_seconds": 1 }), "no_round_yet");
    let long = "9".repeat(79);
    for bad in ["", "-", "-0", "00", "07", "-07", "+5", "5x", "5.0", " 5", &long] {
        assert_eq!(run("oracle.reading", feed(bad, 1)).unwrap_err(), "input_malformed", "{bad:?}");
    }
    assert_eq!(result("oracle.reading", feed(&long[1..], 1))["answer"], long[1..]);
    let leg =
        |id: &str, answer: &str, age: i64, inverse: bool| json!({ "id": id, "upstream": "one", "decimals": 8, "inverse": inverse, "feed": feed(answer, age) });
    // 2.5 / 1.25 = 2, as old as its oldest part.
    let q = |age: i64| json!({ "legs": [leg("a", "250000000", 10, false), leg("b", "125000000", age, true)], "decimals": 6 });
    let r = &result("oracle.composed", q(20))["composed"];
    assert_eq!((&r["answer"], &r["age"], &r["upstreams"]), (&json!("2000000"), &json!(20), &json!(["one"])));
    partial("oracle.composed", q(4000), "price_stale");
    abstains("oracle.composed", json!({ "legs": [leg("a", "0", 10, false)], "decimals": 6 }), "price_unusable");
}

#[test]
fn a_liquidation_cascade_that_was_cut_off_is_only_a_part_of_an_answer() {
    // At 80, 10 units count for 640 and 700 are owed. One round repays a half: 350, for 385 / 80 = 4.8125 units.
    // The shock lowers the bid from 100 to 80 as well, so a liquidator just gets the bonus.
    let q = |rounds: u32| {
        let account = json!({ "id": "a", "debt": "700", "collateral": { "x": { "quantity": "10", "threshold": "0.8" } } });
        json!({ "assets": { "x": { "price": "100", "oracle": "feed", "bids": [{ "price": "100", "size": "100" }] } }, "oracles": { "feed": "live" }, "accounts": [account],
            "shock": { "prices": { "x": "0.2" }, "depth_lost": "0" }, "close_factor": "0.5", "bonus": "0.1", "liquidations_paused": false, "max_rounds": rounds, "min_repay": "1" })
    };
    let r = partial("stress.liquidation_cascade", q(1), "not_converged");
    assert_eq!((&r["debt"]["repaid"], &r["assets"]["x"]["sold"]), (&json!("350"), &json!("77/16")));
    assert_ne!(result("stress.liquidation_cascade", q(50))["state"], "not_converged");
}

#[test]
fn a_change_that_comes_before_the_exit_is_seen() {
    let op = |at: i64| json!({ "operation": { "scheduled_at": at, "delay": 100, "executed_at": null, "cancelled_at": null }, "min_delay": 100 });
    let stage = |at: i64| result("governance.timelock", op(at))["stage"].clone();
    assert_ne!(stage(T - 99), stage(T - 100), "ready on the last second of the delay");
    let q = |a: Value| json!({ "paths": [{ "id": "vote", "delay": 1000 }, { "id": "guardian", "delay": a }], "exit_seconds": 400, "notice_seconds": 100 });
    let r = result("governance.exit_window", q(json!(100)));
    assert_eq!((&r["state"], &r["spare"], &r["shortest"]["id"]), (&json!("cannot_leave_in_time"), &json!("-400"), &json!("guardian")));
    assert_eq!(result("governance.exit_window", q(json!(500)))["spare"], "0");
    assert_eq!(partial("governance.exit_window", q(Value::Null), "delay_unknown")["state"], "unknown");
}

fn at(position: i64, hash: &str) -> Value {
    json!({ "position": position, "hash": hash })
}
#[test]
fn a_block_is_as_final_as_its_own_network_says() {
    let chain = json!([at(100, "a"), at(101, "b"), at(102, "c")]);
    let q = |block: Value, marks: Value| json!({ "block": block, "epoch": null, "time": "2025-12-01T00:00:00Z", "chain": chain, "marks": marks });
    let below = q(at(100, "a"), json!({ "finalized": at(101, "b"), "safe": at(102, "c"), "tip": at(102, "c") }));
    assert_eq!(result("chain.finality", below.clone())["verdict"], "finalized");
    let above = result("chain.finality", q(at(102, "c"), json!({ "finalized": at(101, "b"), "safe": at(102, "c"), "tip": at(102, "c") })));
    assert_eq!(above["verdict"], "safe");
    let r = partial("chain.finality", q(at(103, "d"), json!({})), "finality_unknown");
    assert_eq!(r["verdict"], "unknown");
    // The evidence of this question may itself be a block that is not final.
    assert_eq!(ask(&put(call("chain.finality", below), "evidence.0.finality", json!("not_final"))).unwrap().state, "calculated");
}

#[test]
fn a_milestone_counts_with_two_thirds_of_the_power() {
    // Bor. The figures are larger than 64 bits, and one unit decides.
    let v = |power: &str, total: &str| {
        let milestone = json!({ "block": at(80_000_001, "b"), "power": power, "total": total });
        let q = json!({ "block": at(80_000_000, "a"), "epoch": null, "time": "2025-12-01T00:00:00Z",
            "chain": [at(80_000_000, "a"), at(80_000_001, "b")], "marks": { "milestone": milestone } });
        ask(&put(put(call("chain.finality", q), "chain_id", json!("eip155:137")), "evidence.0.chain_id", json!("eip155:137")))
    };
    let verdict = |power: &str| v(power, "300000000000000000000").unwrap().result["verdict"].clone();
    assert_eq!((verdict("200000000000000000000"), verdict("199999999999999999999")), (json!("finalized"), json!("observed")));
    assert_eq!((verdict("0"), v("1", "1").unwrap().result["verdict"].clone()), (json!("observed"), json!("finalized")));
    for bad in ["", "02", "-1", "+1", "0x2", "2.0"] {
        assert_eq!(v(bad, "3").unwrap_err(), "input_malformed", "{bad}");
    }
}

#[test]
fn a_layer_two_needs_its_parent() {
    let batch = json!({ "first": 90, "last": 100, "last_hash": "l100", "parent": at(500, "p500") });
    let q = |finalized: i64, hash: &str| {
        let parent = json!({ "chain": [at(500, "p500"), at(501, "p501")], "finalized": at(finalized, hash), "safe": null });
        json!({ "block": at(95, "l95"), "epoch": null, "time": null, "chain": [at(95, "l95"), at(100, "l100")], "marks": { "batches": [batch], "parent": parent } })
    };
    // The evidence is about Ethereum, and the question about Arbitrum.
    let v = |q: Value| put(call("chain.finality", q), "chain_id", json!("eip155:42161"));
    let a = ask(&v(q(501, "p501"))).unwrap();
    assert_eq!(a.result["verdict"], "finalized", "{}", a.result);
    assert_ne!(ask(&v(q(499, "p499"))).map(|a| a.result["verdict"].clone()).unwrap_or_default(), "finalized");
    assert_eq!(ask(&put(v(q(501, "p501")), "evidence.0.chain_id", json!("eip155:137"))).unwrap_err(), "evidence_of_another_chain");
}

#[test]
fn two_providers_with_one_source_are_one_witness() {
    let one = |p: &str, up: Value, hash: &str| json!({ "provider": p, "upstream": up, "network": "eip155:1", "head": at(10, hash), "finalized": null, "headers": [at(9, "n"), at(10, hash)] });
    let ask = |reports: Value| json!({ "reports": reports, "min_independent": 2 });
    assert_eq!(result("chain.providers", ask(json!([one("a", json!("x"), "h"), one("b", json!("y"), "h")])))["verdict"], "agree");
    let r = partial("chain.providers", ask(json!([one("a", json!("x"), "h"), one("b", json!("x"), "h")])), "too_few_independent_sources");
    assert_eq!(r["independent_upstreams"], 1);
    partial("chain.providers", ask(json!([one("a", json!("x"), "h"), one("b", json!("y"), "other")])), "providers_contradict");
}

#[test]
fn a_hole_in_the_history_is_named() {
    let h = |p: i64, hash: &str, parent: &str| json!({ "position": p, "hash": hash, "parent": parent, "parent_position": null });
    let q = |headers: Value, bodies: Value| json!({ "from": 1, "to": 3, "headers": headers, "bodies": bodies, "retained_from": 0 });
    let all = json!([h(1, "a", "z"), h(2, "b", "a"), h(3, "c", "b")]);
    assert_eq!(result("chain.completeness", q(all.clone(), json!(["a", "b", "c"])))["state"], "complete");
    let r = partial("chain.completeness", q(all, json!(["a", "c"])), "history_incomplete");
    assert!(r["ranges"].as_array().unwrap().contains(&json!({ "class": "header_only", "from": 2, "to": 2 })));
    let r = partial("chain.completeness", q(json!([h(1, "a", "z"), h(3, "c", "b")]), json!(["a", "c"])), "history_incomplete");
    assert!(r["ranges"].as_array().unwrap().contains(&json!({ "class": "missing", "from": 2, "to": 2 })));
}

/// 100 is trusted. Two blocks 101 compete, and x gets 5 in the first and 7 in the second.
fn story(second: bool, seen: &str) -> Value {
    let net = "eip155:1";
    let mut m = vec![];
    let mut add = |hash: &str, delta: &str| {
        m.push(json!({ "network": net, "op": "header", "hash": hash, "position": 101, "parent": "g100", "observed_at": seen }));
        m.push(json!({ "network": net, "op": "logs", "block_hash": hash, "total": 1, "items": [{ "ordinal": 0, "account": "x", "delta": delta }] }));
        m.push(json!({ "network": net, "op": "head", "hash": hash }));
    };
    add("one", "5");
    if second {
        add("two", "7");
    }
    json!({ "start": { "position": 100, "hash": "g100", "total_work": null }, "checkpoint": null, "max_rewind": 8, "messages": m, "through": "head", "return_checkpoint": false })
}
#[test]
fn a_reorganization_replaces_the_balance_and_adds_nothing() {
    let seen = "2025-12-31T23:59:00Z";
    let balance = |v: &Value| v["projection"]["balances"].clone();
    assert_eq!(balance(&result("chain.replay", story(false, seen))), json!([{ "account": "x", "balance": "5" }]));
    let r = result("chain.replay", story(true, seen));
    assert_eq!(balance(&r), json!([{ "account": "x", "balance": "7" }]));
    assert_eq!((&r["orphans"], &r["checkpoint"]["text"]), (&json!(["one"]), &Value::Null));
    // Each message twice changes nothing.
    let mut twice = story(true, seen);
    let doubled: Vec<Value> = twice["messages"].as_array().unwrap().chunks(3).flat_map(|c| c.iter().chain(c).cloned().collect::<Vec<_>>()).collect();
    twice["messages"] = doubled.into();
    assert_eq!(balance(&result("chain.replay", twice)), balance(&r));
    assert_eq!(balance(&result("chain.replay", story(true, "2026-01-01T00:00:00Z"))), balance(&r), "seen in the last moment that counts");
    assert_eq!(run("chain.replay", story(true, "2026-01-01T00:00:01Z")).unwrap_err(), "message_after_as_of");
}

#[test]
fn a_replayed_checkpoint_needs_dated_evidence_for_its_exact_state() {
    let make = |mut input: Value| {
        input["return_checkpoint"] = true.into();
        let mut request = call("chain.replay", input);
        request["as_of"] = "2026-01-03T00:00:00Z".into();
        request["max_age_seconds"] = u32::MAX.into();
        let outcome = ask(&request).unwrap();
        assert_eq!(outcome.state, "calculated");
        outcome.result["checkpoint"].clone()
    };
    let saved = make(story(false, "2025-12-31T23:59:00Z"));
    let later_header = make(story(false, "2026-01-02T00:00:00Z"));
    let mut later_log = story(false, "2025-12-31T23:59:00Z");
    later_log["messages"][1]["observed_at"] = "2026-01-02T00:00:00Z".into();
    let later_log = make(later_log);
    let resume = |checkpoint: &Value| {
        call(
            "chain.replay",
            json!({
                "start": null, "checkpoint": checkpoint, "max_rewind": null, "messages": [], "through": "head", "return_checkpoint": true
            }),
        )
    };
    let cite = |request: &mut Value, checkpoint: &Value, capture: &str| {
        request["evidence"][0]["digest"] = checkpoint["digest"].clone();
        request["evidence"][0]["observed_at"] = capture.into();
        request["evidence"][0]["known_at"] = capture.into();
    };

    let mut request = resume(&saved);
    assert_eq!(ask(&request).unwrap_err(), "checkpoint_evidence_required");
    cite(&mut request, &saved, "2026-01-02T00:00:00Z");
    assert_eq!(ask(&request).unwrap_err(), "evidence_after_as_of");

    for later in [later_header, later_log] {
        let mut request = resume(&later);
        cite(&mut request, &saved, "2026-01-01T00:00:00Z");
        assert_eq!(ask(&request).unwrap_err(), "checkpoint_evidence_required");
        cite(&mut request, &later, "2026-01-01T00:00:00Z");
        assert_eq!(ask(&request).unwrap_err(), "checkpoint_after_as_of");
    }

    let mut request = resume(&saved);
    cite(&mut request, &saved, "2026-01-01T00:00:00Z");
    assert_eq!(ask(&request).unwrap().result["projection"]["balances"], json!([{ "account": "x", "balance": "5" }]));
}

#[test]
fn a_small_question_cannot_ask_for_a_huge_answer() {
    // 1024 holdings with 93 letters each, and three bytes around each name. 64 times that are exactly 6 MiB.
    let graph = |links: usize| {
        let holdings: Vec<Value> = (0..1024).map(|i| json!({ "id": format!("{i:0>93}"), "asset": "x", "value": "1" })).collect();
        let links: Vec<Value> = (0..links).map(|i| json!({ "from": "x", "to": format!("t{i}"), "kind": "price" })).collect();
        run("exposure.dependency", json!({ "holdings": holdings, "links": links, "incomplete": [] }))
    };
    assert_eq!(graph(64).unwrap().state, "calculated");
    assert_eq!(graph(65).unwrap_err(), "too_many_combinations");
}

#[test]
fn leaving_a_pool_takes_the_same_part_of_both_tokens() {
    let pool = json!({ "a": "1000", "b": "4000", "supply": "2000" });
    let r = result("liquidity.pool_shares", json!({ "pool": pool, "step": { "withdraw": { "shares": "500" } } }));
    assert_eq!(r, json!({ "shares": "500", "a": "250", "b": "1000", "next": { "a": "750", "b": "3000", "supply": "1500" } }));
    // 100 is a tenth of one token, and 500 more than a tenth of the other. The scarcer one decides.
    let r = result("liquidity.pool_shares", json!({ "pool": pool, "step": { "deposit": { "a": "100", "b": "500" } } }));
    assert_eq!(r, json!({ "shares": "200", "a": "100", "b": "500", "next": { "a": "1100", "b": "4500", "supply": "2200" } }));
}

#[test]
fn a_vault_rounds_against_the_caller_and_pays_only_what_it_has() {
    // 300 assets for 200 shares, without extra decimals: one share is worth 301/201.
    let v = json!({ "assets": "300", "supply": "200", "offset": 0 });
    let step = |step: &str, amount: &str| result("shares.vault", json!({ "vault": v, "step": step, "amount": amount }));
    let pair = |r: Value| (r["assets"].as_str().unwrap().to_owned(), r["shares"].as_str().unwrap().to_owned());
    let is = |a: &str, s: &str| (a.to_owned(), s.to_owned());
    // 100*201/301 = 66.8 and 100*301/201 = 149.8.
    assert_eq!((pair(step("deposit", "100")), pair(step("withdraw", "100"))), (is("100", "66"), is("100", "67")));
    assert_eq!((pair(step("mint", "100")), pair(step("redeem", "100"))), (is("150", "100"), is("149", "100")));
    let fees = |step: &str, cash: &str| {
        run("shares.vault_with_fees", json!({ "vault": v, "entry_fee_bps": "0", "exit_fee_bps": "100", "cash": cash, "step": step, "amount": "100" }))
    };
    // 100 and one of fee: 101*201/301 = 67.4.
    let r = fees("withdraw", "101").unwrap().result;
    assert_eq!((&r["fee"], &r["shares"]), (&json!("1"), &json!("68")));
    assert_eq!(fees("withdraw", "100").unwrap_err(), "not_enough_cash");
    // 149 with the fee inside: 149*100/10100 = 1.5, so 2. Without an entry fee, minting costs what it costs above.
    let r = fees("redeem", "300").unwrap().result;
    assert_eq!((&r["fee"], &r["assets"]), (&json!("2"), &json!("147")));
    let r = fees("mint", "300").unwrap().result;
    assert_eq!((&r["fee"], &r["assets"]), (&json!("0"), &json!("150")));
}

#[test]
fn a_cascade_that_did_not_end_is_only_a_part_of_an_answer() {
    let q = |size: &str, rounds: u32| {
        json!({ "price": "100", "shock": "0.2", "oracle": "live", "max_rounds": rounds, "bids": [{ "price": "70", "size": size }],
            "positions": [{ "units": "10", "debt": "700", "threshold": "0.8", "bonus": "0.1", "close_factor": "0.5" }] })
    };
    assert_eq!(partial("stress.forced_selling", q("1", 9), "book_exhausted")["units_unsold"], "61/16");
    assert_eq!(partial("stress.forced_selling", q("100", 1), "not_converged")["debt_left"], "350");
    assert_eq!(result("stress.forced_selling", q("100", 9))["status"], "settled");
}

#[test]
fn a_seizure_names_only_the_releases_that_were_read() {
    let q = json!({ "release": "aave-v3.4", "base_decimals": 8, "total_debt_base": "1500000000000", "health_factor_wad": "970000000000000000", "debt_to_cover": "15000000000",
        "collateral": { "balance": "10000000000000000000", "decimals": 18, "price": "200000000000", "bonus_bps": 10500, "protocol_fee_bps": 1000 },
        "debt": { "balance": "15000000000", "decimals": 6, "price": "100000000" } });
    let a = run("lending.aave.seizure", q.clone()).unwrap();
    assert_eq!((&a.result["outcome"], &a.result["repaid"], &a.result["seized"]), (&json!("liquidated"), &json!("7500000000"), &json!("3937500000000000000")));
    let read: Vec<&str> = a.receipt["method"]["sources"].as_array().unwrap().iter().map(|s| s["release"].as_str().unwrap()).collect();
    assert_eq!(read, ["aave-v3.3", "aave-v3.4", "aave-v3.5", "aave-v3.6", "aave-v3.7"]);
    assert_eq!(a.receipt["method"]["version"], "2");

    let new_release = put(q.clone(), "release", json!("aave-v3.7"));
    assert_eq!(result("lending.aave.seizure", new_release.clone())["repaid"], "7500000000");
    let old_version = put(call("lending.aave.seizure", new_release.clone()), "method_version", json!("1"));
    assert_eq!(ask(&old_version).unwrap_err(), "method_version_unknown");

    let old_observation = put(call("lending.aave.seizure", new_release), "evidence.0.observed_at", json!("2025-12-31T22:59:59Z"));
    let withheld = ask(&old_observation).unwrap();
    assert_eq!((withheld.state, withheld.reason), ("abstained", Some("evidence_stale")));
    assert_eq!(run("lending.aave.seizure", put(q.clone(), "release", json!("aave-v3.8"))).unwrap_err(), "unsupported_rounding_profile");
    abstains("lending.aave.seizure", put(q, "debt.price", Value::Null), "missing_price");
}

#[test]
fn a_wrong_factor_is_an_error_and_not_a_missing_price() {
    // 100 units of debt at 1, and one unit of collateral. With a factor of 80 percent it has to be worth 125.
    let one = json!({ "price": "100000000", "scale": "1000000" });
    let q = |factor: &str, balance: &str| {
        let asset = json!({ "balance": balance, "scale": "1000000", "liquidate_factor": factor });
        let v = json!({ "principal": "100000000", "borrow_index": "1000000000000000", "base": one, "asset": asset });
        let v = put(put(call("lending.comet.first_safe_price", v), "chain_id", json!("eip155:1")), "evidence.0.chain_id", json!("eip155:1"));
        ask(&v).map(|a| a.result)
    };
    assert_eq!(q("800000000000000000", "1000000").unwrap(), json!({ "outcome": "price", "price": "12500000000" }));
    assert_eq!(q("800000000000000000", "0").unwrap(), json!({ "outcome": "no_price_is_enough", "price": null }));
    assert_eq!(q("1000000000000000001", "1000000").unwrap_err(), "bad_factor");
}

#[test]
fn a_reserve_has_the_rates_of_its_curve() {
    let q = json!({ "release": "aave-v3.6", "available_liquidity": "60", "total_debt": "40", "deficit": "100", "reserve_factor_bps": 1000,
        "curve": { "optimal_usage_bps": 8000, "base_bps": 100, "slope_1_bps": 400, "slope_2_bps": 6000 } });
    let r = result("lending.aave.rates", q.clone());
    // 1 + 4 * 40/80 = 3 percent. Suppliers are owed 200, so they get 3 * 0.2 * 0.9 = 0.54 percent.
    assert_eq!((&r["borrow_rate"], &r["supply_rate"]), (&json!("30000000000000000000000000"), &json!("5400000000000000000000000")));
    assert_eq!(result("lending.aave.rates", put(q.clone(), "release", json!("aave-v3.7"))), r);
    assert_eq!(run("lending.aave.rates", put(q.clone(), "release", json!("aave-v3.8"))).unwrap_err(), "unsupported_rounding_profile");
    abstains("lending.aave.rates", put(q.clone(), "total_debt", json!(format!("1{}", "0".repeat(77)))), "u256_overflow");
    assert_eq!(run("lending.aave.rates", put(q, "curve.kink", json!(1))).unwrap_err(), "input_malformed");
}

#[test]
fn interest_for_a_year_has_three_terms_of_the_series() {
    // At 60 percent: 1 + 0.6 + 0.18 + 0.036.
    let q = |release: &str| json!({ "release": release, "annual_rate": "600000000000000000000000000", "seconds": 31_536_000 });
    let r = result("lending.aave.interest", q("aave-v3.7"));
    assert_eq!((&r["linear"], &r["compound"]), (&json!("1600000000000000000000000000"), &json!("1816000000000000000000000000")));
    // v3.3 counts pairs and triples of seconds. The third power of the rate for one second is cut to four digits, 6887.06...,
    // which loses about one part in 100000 of the last term.
    let old = result("lending.aave.interest", q("aave-v3.3"))["compound"].as_str().unwrap().parse::<u128>().unwrap();
    assert!((1_815_999_600_000_000_000_000_000_000..1_816_000_000_000_000_000_000_000_000).contains(&old), "{old}");
    assert_eq!(run("lending.aave.interest", q("aave-v2")).unwrap_err(), "unsupported_rounding_profile");
}

#[test]
fn a_market_that_is_half_used_is_below_its_kink() {
    let curve = |base: &str, low: &str, high: &str| json!({ "base": base, "low": low, "high": high, "kink": "800000000000000000" });
    let q = json!({ "supply_index": "2000000000000000", "borrow_index": "1000000000000000", "supply_principal": "1000", "borrow_principal": "1000",
        "supply_curve": curve("0", "1000000000", "9000000000"), "borrow_curve": curve("500000000", "2000000000", "9000000000") });
    let r = result("lending.comet.rates", q.clone());
    // 1000 of 2000 are lent: 0.5 * 1e9, and 0.5e9 + 0.5 * 2e9.
    assert_eq!([&r["utilization"], &r["supply_rate"], &r["borrow_rate"]], ["500000000000000000", "500000000", "1500000000"].map(Value::from).each_ref());
    // At 90 percent: 0.8e9 + 0.1 * 9e9, and 0.5e9 + 1.6e9 + 0.9e9.
    // The contract keeps a rate in 64 bits.
    abstains("lending.comet.rates", put(q.clone(), "borrow_curve.base", json!("18446744073709551616")), "u64_overflow");
    let r = result("lending.comet.rates", put(q, "borrow_principal", json!("1800")));
    assert_eq!([&r["supply_rate"], &r["borrow_rate"]], ["1700000000", "3000000000"].map(Value::from).each_ref());
}

#[test]
fn a_loop_of_two_rounds_is_added_up() {
    let q = json!({ "equity": "100", "borrow_fraction": "0.5", "rounds": 2, "conversion_loss": "0", "liquidation_threshold": "0.8" });
    let r = result("exposure.recursive_borrowing", q.clone());
    // 100 + 50 + 25 against 50 + 25. At a threshold of 0.8 the collateral counts 140, and 75 is owed.
    let want = json!({ "collateral": "175", "debt": "75", "lost": "0", "equity": "100", "leverage": "7/4", "leverage_limit": "2",
        "health_factor": "28/15", "price_fall_to_liquidation": "13/28" });
    assert_eq!(r, want);
    // A tenth is lost each time: 50 buys 45, then 22.5 buys 20.25.
    let r = result("exposure.recursive_borrowing", put(q.clone(), "conversion_loss", json!("0.1")));
    assert_eq!([&r["collateral"], &r["debt"], &r["lost"], &r["equity"]], ["661/4", "145/2", "29/4", "371/4"].map(Value::from).each_ref());
    let r = result("exposure.recursive_borrowing", put(q.clone(), "rounds", json!(0)));
    assert_eq!((&r["leverage"], &r["health_factor"], &r["price_fall_to_liquidation"]), (&json!("1"), &Value::Null, &Value::Null));
    for (path, x, why) in
        [("rounds", json!(65), "too_many_rounds"), ("borrow_fraction", json!("1"), "fraction_below_one"), ("equity", json!("0"), "equity_required")]
    {
        assert_eq!(run("exposure.recursive_borrowing", put(q.clone(), path, x)).unwrap_err(), why);
    }
}

#[test]
fn feeds_with_one_source_agree_without_confirming_each_other() {
    let one = |id: &str, upstream: Value, decimals: u32, answer: &str, age: i64| json!({ "id": id, "upstream": upstream, "decimals": decimals, "feed": feed(answer, age) });
    let q = |b: Value| json!({ "feeds": [one("b", json!("y"), 8, "10200000000", 10), b], "limit": "0.01" });
    // 102 against 100 is 2 percent of the lower one.
    let r = result("oracle.deviation", q(one("a", json!("x"), 6, "100000000", 70)));
    assert_eq!((&r["spread"], &r["exceeds"], &r["seconds_apart"], &r["independent"]), (&json!("1/50"), &json!(true), &json!(60), &json!(true)));
    assert_eq!(result("oracle.deviation", q(one("a", json!("y"), 6, "100000000", 70)))["independent"], false);
    let at_the_limit = put(q(one("a", json!("x"), 6, "100000000", 70)), "limit", json!("0.02"));
    assert_eq!(result("oracle.deviation", at_the_limit)["exceeds"], false);
    assert_eq!(result("oracle.deviation", q(one("a", json!("x"), 6, "101000000", 70)))["exceeds"], false, "1/101 is below 1/100");
    assert_eq!(partial("oracle.deviation", q(one("a", Value::Null, 6, "100000000", 70)), "upstream_unknown")["independent"], Value::Null);
    // An old price and a price of nothing are no evidence for a difference.
    abstains("oracle.deviation", q(one("a", json!("x"), 6, "100000000", 3601)), "fewer_than_two_prices");
    abstains("oracle.deviation", q(one("a", json!("x"), 6, "0", 70)), "fewer_than_two_prices");
    let mut three = q(one("a", json!("x"), 6, "100000000", 70));
    three["feeds"].as_array_mut().unwrap().push(one("c", json!("z"), 0, "500", 4000));
    let r = partial("oracle.deviation", three.clone(), "price_not_usable");
    assert_eq!((&r["spread"], &r["left_out"]), (&json!("1/50"), &json!([{ "id": "c", "state": "stale" }])));
    // Two of three share an upstream, so they are not independent. The third upstream is still unknown.
    let mut shared = q(one("a", json!("y"), 6, "100000000", 70));
    shared["feeds"].as_array_mut().unwrap().push(one("c", Value::Null, 0, "100", 5));
    assert_eq!(partial("oracle.deviation", shared, "upstream_unknown")["independent"], false);
    assert_eq!(run("oracle.deviation", put(three.clone(), "feeds.2.id", json!("a"))).unwrap_err(), "feed_listed_twice");
    assert_eq!(run("oracle.deviation", put(three.clone(), "limit", json!("-0.1"))).unwrap_err(), "bad_feeds");
    assert_eq!(run("oracle.deviation", put(three, "feeds", json!([]))).unwrap_err(), "bad_feeds");
}

#[test]
fn a_provider_loses_against_holding_when_the_price_moves() {
    // The price of a goes from 1 to 4, and 100 and 100 become 50 and 200: 400 against 500.
    let q = json!({ "first": { "a": "100", "b": "100" }, "now": { "a": "50", "b": "200" }, "price": "4" });
    assert_eq!(result("liquidity.against_holding", q.clone())["change"], "-1/5");
    assert_eq!(run("liquidity.against_holding", put(q.clone(), "price", json!("-1"))).unwrap_err(), "negative_value");
    abstains("liquidity.against_holding", put(q, "first", json!({ "a": "0", "b": "0" })), "nothing_held");
    // Spot is 50 * 4 + 200 = 400. A swap that moves the pool to 100 and 100 shows 500, and the fair value stays 400.
    let q = json!({ "reserves": { "a": "50", "b": "200" }, "prices": { "a": "4", "b": "1" } });
    assert_eq!(result("liquidity.reserve_value", q.clone()), json!({ "spot": "400", "fair": "400" }));
    let moved = put(q.clone(), "reserves", json!({ "a": "100", "b": "100" }));
    assert_eq!(result("liquidity.reserve_value", moved), json!({ "spot": "500", "fair": "400" }));
    assert_eq!(run("liquidity.reserve_value", put(q, "prices.a", json!("0"))).unwrap_err(), "positive_amount_required");
}

#[test]
fn a_portfolio_receipt_requires_evidence_at_the_portfolio_block() {
    let q = json!({"block": 100, "max_price_age_seconds": 3600, "comet": [], "morpho": [], "searched": [{"place": "comet", "answered": true}]});
    let matching = call("exposure.positions", q);
    assert_eq!(ask(&matching).unwrap().state, "calculated");
    let wrong = put(matching.clone(), "evidence.0.block.position", json!(99));
    let a = ask(&wrong).unwrap();
    assert_eq!((a.state, a.reason, a.result), ("abstained", Some("evidence_block_mismatch"), Value::Null));
    let unpinned = put(put(matching, "evidence.0.block", Value::Null), "evidence.0.finality", Value::Null);
    let a = ask(&unpinned).unwrap();
    assert_eq!((a.state, a.reason, a.result), ("abstained", Some("evidence_block_required"), Value::Null));
}

#[test]
fn an_unread_price_decides_nothing_and_an_old_one_only_for_the_contract() {
    let value = |v: &str, at: Value| json!({ "value": { "value": v, "block": 100, "updated_at": at } });
    let q = |price: Value| {
        json!({ "block": 100, "max_price_age_seconds": 3600, "morpho": [], "searched": [{ "place": "comet", "answered": true }], "comet": [{
            "id": "one", "principal": value("1000000000", Value::Null), "borrow_index": value("1000000000000000", Value::Null),
            "base_price": value("100000000", json!(T - 10)), "base_scale": "1000000", "assets_listed": true,
            "assets": [{ "id": "x", "balance": value("1000000000000000000", Value::Null), "price": price, "scale": "1000000000000000000", "liquidate_factor": "800000000000000000" }],
        }] })
    };
    // 1250 * 0.8 is exactly the debt of 1000, and that is still enough.
    let sure = json!({ "liquidatable": false, "health_at_least": "1", "health_at_most": "1" });
    let r = result("exposure.positions", q(value("125000000000", json!(T - 10))));
    assert_eq!((&r["positions"][0]["contract"], &r["positions"][0]["current"], &r["current"]["state"]), (&sure, &sure, &json!("no_breach")));
    let r = result("exposure.positions", q(value("124999999999", json!(T - 10))));
    assert_eq!((&r["positions"][0]["current"]["liquidatable"], &r["current"]["breached"]), (&json!(true), &json!(["one"])));
    // No price is known now, so the health can be anything. The contract still uses the old one.
    let r = partial("exposure.positions", q(value("125000000000", json!(T - 3601))), "values_not_read");
    let p = &r["positions"][0];
    assert_eq!((&p["contract"], &p["current"]["liquidatable"], &p["current"]["health_at_most"]), (&sure, &Value::Null, &Value::Null));
    assert_eq!(
        (&p["unread"], &r["contract"]["state"], &r["current"]["state"]),
        (&json!([{ "field": "x.price", "reason": "stale" }]), &json!("no_breach"), &json!("undetermined"))
    );
    let mut silent = q(value("125000000000", json!(T - 10)));
    silent["searched"][0]["answered"] = json!(false);
    assert_eq!(partial("exposure.positions", silent, "values_not_read")["current"]["unanswered"], json!(["comet"]));

    // The block observation is only 60 seconds old. It does not refresh its older price.
    let requested = put(call("exposure.positions", q(value("125000000000", json!(T - 61)))), "max_age_seconds", json!(60));
    let a = ask(&requested).unwrap();
    assert_eq!((a.state, a.reason), ("partial", Some("values_not_read")));
    assert_eq!(a.result["positions"][0]["contract"], sure);
    assert!(a.result["positions"][0]["current"]["liquidatable"].is_null());
}

#[test]
fn what_nobody_explains_is_only_a_part_of_an_answer() {
    let shares = |unknown: &str| json!({ "values": ["60", "20"], "unattributed": unknown });
    // 0.6 and 0.2, and the other 0.2 are either dust or belong to the largest: 0.36 + 0.04, or 0.64 + 0.04.
    let r = partial("exposure.concentration", shares("20"), "owners_not_known");
    assert_eq!((&r["lower"], &r["upper"]), (&json!("2/5"), &json!("17/25")));
    assert_eq!(result("exposure.concentration", shares("0"))["lower"], "5/8");

    let held = json!([{ "holder": "h", "asset": "w", "value": "100", "backs": null }]);
    let q = |part: &str| json!({ "holdings": held, "wraps": { "w": [{ "underlying": "u", "share": part }] } });
    let r = partial("exposure.look_through", q("0.7"), "backing_not_explained");
    assert_eq!(r["by_underlying"], json!({ "u": "70", "unresolved:w": "30" }));
    assert_eq!(result("exposure.look_through", q("1"))["by_underlying"], json!({ "u": "100" }));
}

#[test]
fn a_shortfall_that_is_a_range_is_only_a_part_of_an_answer() {
    // Nothing is sold while liquidations are paused. 100 are owed, and 10 units have bids for 5 at 9 and 5 at 1.
    let q = |second: &str| {
        let bids = json!([{ "price": "9", "size": "5" }, { "price": second, "size": "5" }]);
        let account = json!({ "id": "a", "debt": "100", "collateral": { "x": { "quantity": "10", "threshold": "0.8" } } });
        json!({ "assets": { "x": { "price": "9", "oracle": "feed", "bids": bids } }, "oracles": { "feed": "live" }, "accounts": [account],
            "shock": { "prices": {}, "depth_lost": "0" }, "close_factor": "0.5", "bonus": "0.1", "liquidations_paused": true, "max_rounds": 5, "min_repay": "1" })
    };
    let r = partial("stress.liquidation_cascade", q("1"), "shortfall_is_a_range");
    assert_eq!(r["shortfall"]["bounds"], json!({ "lower": "10", "upper": "50" }));
    assert_eq!(result("stress.liquidation_cascade", q("9"))["shortfall"]["value"], "10");
}
