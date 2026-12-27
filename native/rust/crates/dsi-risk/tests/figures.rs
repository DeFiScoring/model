//! Hand-worked cases, published figures and refusals.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic, clippy::float_arithmetic)] // a test may fail loudly
mod common;
use common::{AFTER, declared, h, out, rat, u};
use dsi_replay::prng::Prng;
use dsi_replay::rational::Rat;
use dsi_risk::cascade::cascade;
use dsi_risk::comparison::{FACTORS, LEVELS, compare_stresses, sign};
use dsi_risk::estimators::{self as est, Estimate, Point};
use dsi_risk::hypotheses::{Outcome, Path, Permutations, Test, anomalies, level_change, simulated_breach};
use dsi_risk::laboratory::{Measure, STRESSES, assess_stress, even_system, sensitivity, system, transmission};
use dsi_risk::mechanics::{governance, methods, oracle};
use dsi_risk::{catalog, contagion, exposure, laboratory, liquidity, read, scenario};
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet};

fn num(v: &Value) -> f64 {
    rat(v.as_str().unwrap_or_else(|| panic!("{v}"))).to_f64()
}
fn code<T>(r: dsi_risk::Result<T>) -> &'static str {
    r.err().map_or("accepted", |e| e.code)
}

#[test]
fn the_published_table_of_stresses_is_what_the_code_gives() {
    let table = [
        ("collateral_price", [46_814.0, 0.0, 467_865.0], "depth_lost"),
        ("liquidity", [79_347.0, 884.0, 797_216.0], "depth_lost"),
        ("stablecoin_depeg", [6_040.0, 0.0, 248_580.0], "fall"),
        ("stablecoin_run", [0.998, 0.0, 1.013], "demand"),
        ("oracle_delay", [276_000.0, 0.0, 788_000.0], "passed_on"),
        ("borrowing_rate", [0.0, 0.0, 939_918.0], "yearly_rate"),
        ("shared_protocol", [91_500.0, 0.0, 782_774.0], "pool_loss"),
        ("provider_failure", [54_317.0, 0.0, 189_995.0], "fall"),
        ("concentration", [96_396.0, 0.0, 666_421.0], "largest"),
    ];
    assert_eq!(table.len(), STRESSES.len());
    let mut digests = BTreeSet::new();
    for (id, want, strongest) in table {
        let a = assess_stress(id, 5).unwrap();
        let unit = if id == "stablecoin_run" { 1_000.0 } else { 1.0 };
        let got = [&a["base"], &a["range"]["lowest"]["value"], &a["range"]["highest"]["value"]].map(|x| (num(x) * unit).round() / unit);
        assert_eq!((got, &a["strongest"]), (want, &json!(strongest)), "{id}");
        assert_eq!((&a["uncertainty"]["probability"], &a["evidence_class"]), (&Value::Null, &json!("hypothesis")));
        assert!(!a["assumptions"].as_array().unwrap().is_empty() && !a["uncertainty"]["not_covered"].as_array().unwrap().is_empty());
        let missed = (a["corners_missed_an_extreme"] == true, &a["range"]["evaluated"]);
        assert_eq!(
            missed,
            (
                id == "stablecoin_run",
                &json!(if id == "shared_protocol" {
                    5
                } else if id == "provider_failure" {
                    15
                } else {
                    25
                })
            ),
            "{id}"
        );
        assert!(!a.to_string().contains("score") && !a.to_string().contains("grade"));
        assert_eq!(a, assess_stress(id, 5).unwrap());
        digests.insert(a["input_digest"].to_string());
    }
    assert_eq!(digests.len(), STRESSES.len());
    assert_eq!(code(assess_stress("nothing", 5)), "unknown_stress");
    for points in [-1, 0, 1, 10] {
        assert_eq!(code(assess_stress("shared_protocol", points)), "two_to_nine_points");
    }
}

/// The invented system in plain floating point, written apart from the module:
/// kind, value, threshold and debt.
fn plain() -> Vec<(String, f64, f64, f64)> {
    let s = even_system().unwrap();
    let account = |a: &Value| {
        let (k, c) = a["collateral"].as_object().unwrap().iter().next().unwrap();
        let price = BTreeMap::from([("ether", 2000.0), ("receipt", 2200.0), ("stable", 1.0)])[k.as_str()];
        (k.clone(), num(&c["quantity"]) * price, num(&c["threshold"]), num(&a["debt"]))
    };
    s["accounts"].as_array().unwrap().iter().map(account).collect()
}
fn at(id: &str, values: &[(&'static str, &str)]) -> f64 {
    let s = STRESSES.iter().find(|s| s.id == id).unwrap();
    match s.at(&values.iter().map(|(k, v)| (*k, rat(v))).collect()).unwrap() {
        Measure::Exact(x) | Measure::AtMost(x) => x.to_f64(),
        Measure::None => panic!("no number"),
    }
}
#[test]
fn single_points_of_the_laboratory_agree_with_plain_arithmetic() {
    let all = plain();
    assert_eq!(all.len(), 22);
    assert!(all.iter().all(|(_, v, t, d)| v * t > *d), "healthy before a stress");
    let near = |a: f64, b: f64| assert!((a - b).abs() < 1e-6, "{a} and {b}");
    for (f, p) in [("0.2", "0.3"), ("0.4", "0"), ("0.05", "0.9")] {
        let (fall, seen) = (rat(f).to_f64(), rat(p).to_f64());
        let hidden = |(k, v, t, d): &&(String, f64, f64, f64)| k != "stable" && v * (1.0 - fall) * t < *d && v * (1.0 - fall * seen) * t >= *d;
        near(at("oracle_delay", &[("fall", f), ("passed_on", p)]), all.iter().filter(hidden).map(|a| a.3).sum());
    }
    for (r, days) in [("1.5", "60"), ("0.2", "14"), ("1.5", "14")] {
        let grow = 1.0 + rat(r).to_f64() * rat(days).to_f64() / 365.0;
        near(at("borrowing_rate", &[("yearly_rate", r), ("days", days)]), all.iter().filter(|(_, v, t, d)| v * t < d * grow).map(|a| a.3 * grow).sum());
    }
    near(at("shared_protocol", &[("pool_loss", "0.05")]), 0.0);
    near(at("shared_protocol", &[("pool_loss", "0.15")]), 45_000.0);
    near(at("stablecoin_run", &[("demand", "35"), ("discount", "0.1")]), (76.0 - 10.0 / 0.9) / 65.0);
}
#[test]
fn the_laboratory_says_how_much_of_its_grid_it_saw() {
    let evaluated = |id, n| assess_stress(id, n).unwrap()["range"]["evaluated"].clone();
    assert_eq!((evaluated("provider_failure", 3), evaluated("provider_failure", 2), evaluated("shared_protocol", 9)), (json!(9), json!(6), json!(9)));
    let run = assess_stress("stablecoin_run", 5).unwrap();
    assert_eq!((&run["corners_missed_an_extreme"], &run["unit"]), (&json!(true), &json!("units of backing for each coin")));
    assert!(assess_stress("concentration", 5).unwrap()["range"]["upper_end_of_a_range"].as_u64().unwrap() > 0);
    // A finer grid holds the points of the coarser one and only widens a range.
    for s in STRESSES.iter().filter(|s| s.id != "provider_failure") {
        let r = [3, 5, 9].map(|n| assess_stress(s.id, n).unwrap()["range"].clone());
        let (low, high) = (r.each_ref().map(|r| num(&r["lowest"]["value"])), r.each_ref().map(|r| num(&r["highest"]["value"])));
        assert!(low[0] >= low[1] && low[1] >= low[2] && high[0] <= high[1] && high[1] <= high[2], "{}", s.id);
    }
}
#[test]
fn one_shock_is_followed_to_the_lenders() {
    let t = |f: &str, d: &str, p: &str| transmission(&rat(f), &rat(d), &rat(p));
    let (small, big) = (t("0.05", "0", "1200000").unwrap(), t("0.45", "0.7", "1200000").unwrap());
    assert_eq!(small["upper"]["defaults"], json!([]));
    assert_eq!(big["probability"], Value::Null);
    assert_eq!(num(&big["shortfall"]["lower"]).floor(), 262_000.0);
    assert!(num(&big["shortfall"]["upper"]) > 400_000.0);
    assert!(num(&big["lower"]["missed_payments"]) < num(&big["upper"]["missed_payments"]));
    assert_eq!(t("0.45", "0.7", "1").unwrap()["upper"]["pool_loss"], "1", "a loss above the pool is the whole pool");
    let own = t("0.45", "0.7", "3119100").unwrap()["upper"].clone();
    assert_eq!((&own["defaults"], &own["caused_by_others"]), (&json!(["l1", "l2"]), &json!("0")));
    for pool in ["0", "-5"] {
        assert_eq!(code(t("0.1", "0", pool)), "pool_size_required");
    }
}

fn whole(r: &Value) -> Vec<f64> {
    let ends = [num(&r["lower"]).round(), num(&r["upper"]).round()];
    if r["exact"] == true { vec![ends[0]] } else { ends.to_vec() }
}
#[test]
fn the_published_comparison_is_what_the_code_gives() {
    let all = LEVELS.each_ref().map(|l| compare_stresses(l.id).unwrap());
    type Row = (&'static str, &'static [f64], &'static [f64], &'static str, u64, u64);
    let want: [Row; 3] = [
        ("mild", &[0.0, 12_600.0], &[0.0], "unknown", 12, 10),
        ("middle", &[34_370.0, 276_740.0], &[35_381.0, 38_077.0], "unknown", 50, 17),
        ("severe", &[293_791.0, 1_224_539.0], &[190_925.0, 203_225.0], "more_together", 50, 17),
    ];
    let mut unknown = 0;
    for (c, w) in all.iter().zip(want) {
        assert_eq!((c["level"].as_str().unwrap(), &whole(&c["together"])[..], &whole(&c["added_up"])[..]), (w.0, w.1, w.2));
        assert_eq!((c["verdict"].as_str().unwrap(), c["only_a_range"].as_u64().unwrap(), c["longest_cascade"].as_u64().unwrap()), (w.3, w.4, w.5));
        assert_eq!((&c["evaluated"], &c["probability"]), (&json!(64), &Value::Null));
        let pairs = c["pairs"].as_array().unwrap();
        assert_eq!((pairs.len(), c["factors"].as_array().unwrap().len()), (15, FACTORS.len()));
        for p in pairs {
            let (lo, hi) = (num(&p["together"]["lower"]), num(&p["together"]["upper"]));
            let (d0, d1) = (num(&p["beyond_the_sum"]["lower"]), num(&p["beyond_the_sum"]["upper"]));
            assert!(0.0 <= lo && lo <= hi && hi <= 1.7e6);
            let verdict = if d0 > 0.0 {
                "more_together"
            } else if d1 < 0.0 {
                "less_together"
            } else if d0 == 0.0 && d1 == 0.0 {
                "adds_up"
            } else {
                unknown += 1;
                "unknown"
            };
            assert_eq!(p["verdict"], verdict);
        }
    }
    assert_eq!(unknown, 14);
    for level in ["worst", "constructor", ""] {
        assert_eq!(code(compare_stresses(level)), "unknown_level");
    }
}
#[test]
fn a_range_that_touches_zero_does_not_say_that_losses_add_up() {
    let r = |a: i64, b: i64| sign(&Rat::int(a), &Rat::int(b));
    assert_eq!([r(0, 0), r(0, 1), r(-1, 0), r(-1, 1), r(1, 1), r(-1, -1)], ["adds_up", "unknown", "unknown", "unknown", "more_together", "less_together"]);
}
#[test]
fn more_rounds_change_nothing_after_a_cascade_has_settled() {
    for fall in ["0.12", "0.25", "0.4"] {
        let [a, b] = [60, 600].map(|rounds| {
            let mut s = system(&rat("0.25")).unwrap();
            s["shock"] = json!({"prices": {"ether": fall, "receipt": fall}, "depth_lost": "0.6"});
            s["max_rounds"] = json!(rounds);
            let mut r = cascade(&s).unwrap();
            r.as_object_mut().unwrap().remove("input_digest");
            r
        });
        assert_eq!(a, b);
    }
}

fn base() -> Value {
    let account = |id: &str, debt: &str| json!({"id": id, "collateral": {"X": {"quantity": "10", "threshold": "0.8"}}, "debt": debt});
    json!({"assets": {"X": {"price": "100", "oracle": "o", "bids": [{"price": "100", "size": "5"}, {"price": "95", "size": "5"}, {"price": "80", "size": "100"}]}},
        "oracles": {"o": "live"}, "accounts": [account("a", "790"), account("b", "600")], "shock": {"prices": {"X": "0.1"}, "depth_lost": "0"},
        "close_factor": "0.5", "bonus": "0.05", "liquidations_paused": false, "max_rounds": 40, "min_repay": "1"})
}
fn with(changes: &[(&str, Value)]) -> Value {
    let mut b = base();
    for (k, v) in changes {
        b[*k] = v.clone();
    }
    b
}
#[test]
fn a_hand_worked_cascade() {
    // Price 90. Round 1 repays 395 at 600/7 for each unit into the 90 bid. Round 2 finds 45/114 units
    // left at 90 and repays 235/7. The best bid is then 85.5, and round 3 repays half of the remaining 2530/7.
    let c = cascade(&base()).unwrap();
    assert_eq!(c["rounds"].as_array().unwrap().iter().map(|r| r["repaid"].as_str().unwrap()).collect::<Vec<_>>(), ["395", "235/7", "1265/7", "0"]);
    assert_eq!((&c["state"], &c["debt"]["repaid"], &c["assets"]["X"]["best_bid"]), (&json!("settled"), &json!("4265/7"), &json!("171/2")));
    let frozen = cascade(&with(&[("oracles", json!({"o": "frozen"})), ("shock", json!({"prices": {"X": "0.5"}, "depth_lost": "0"}))])).unwrap();
    assert_eq!(
        (&frozen["debt"]["eligible_at_shock"], &frozen["shortfall"]["bounds"]),
        (&json!("0"), &json!({"lower": "390", "upper": "1005/2"})),
        "20 units at 50, or sold for 250 + 237.5 + 400"
    );
}
#[test]
fn a_small_repayment_closes_the_debt_and_the_largest_holding_is_sold_first() {
    // Half of the debt of 790 is 395. Below the smallest repayment the whole debt is due, and the bid at 90 takes 5 units.
    let first = |min: &str| cascade(&with(&[("min_repay", json!(min))])).unwrap()["rounds"][0]["repaid"].clone();
    assert_eq!([first("395"), first("395.01")], [json!("395"), json!("3000/7")]);
    let asset = |price: &str| json!({"price": price, "oracle": "o", "bids": [{"price": price, "size": "100"}]});
    let hold = |quantity: &str| json!({"quantity": quantity, "threshold": "0.5"});
    // Y is worth 120 and X 100. Y alone pays for half of the debt.
    let c = cascade(&with(&[
        ("assets", json!({"X": asset("100"), "Y": asset("2")})),
        ("accounts", json!([{"id": "a", "debt": "120", "collateral": {"X": hold("1"), "Y": hold("60")}}])),
        ("shock", json!({"prices": {}, "depth_lost": "0"})),
        ("max_rounds", json!(1)),
    ]))
    .unwrap();
    assert_eq!([&c["assets"]["X"]["sold"], &c["assets"]["Y"]["sold"]], [&json!("0"), &json!("63/2")]);
}
#[test]
fn a_cascade_refuses_what_it_cannot_calculate() {
    for bid in [json!({"price": "-1", "size": "5"}), json!({"price": "1", "size": "-5"})] {
        let assets = json!({"X": {"price": "100", "oracle": "o", "bids": [bid]}});
        assert_eq!(code(cascade(&with(&[("assets", assets)]))), "bids");
    }
    let refused = |k: &str, v: Value| code(cascade(&with(&[(k, v)])));
    let without = |k: &str| {
        let mut b = base();
        b.as_object_mut().unwrap().remove(k);
        code(cascade(&b))
    };
    for k in ["max_rounds", "liquidations_paused", "close_factor", "bonus", "min_repay", "shock", "oracles", "assets", "accounts"] {
        assert_eq!(without(k), "malformed_input", "{k}");
    }
    assert_eq!(refused("max_rounds", json!(0)), "max_rounds_required");
    assert_eq!(refused("max_rounds", json!(1.5)), "malformed_input");
    for (k, v) in [("min_repay", "0"), ("close_factor", "0"), ("bonus", "-0.1")] {
        assert_eq!(refused(k, json!(v)), "bonus_dust_or_close_factor", "{k}");
    }
    assert_eq!(refused("close_factor", json!("1.1")), "fraction_between_0_and_1");
    assert_eq!(refused("oracles", json!({})), "oracle_mode");
    assert_eq!(refused("shock", json!({"prices": {"Z": "0.1"}, "depth_lost": "0"})), "shock_on_unknown_asset");
    assert_eq!(refused("shock", json!({"prices": {"X": "1.1"}, "depth_lost": "0"})), "fraction_between_0_and_1");
    let one = base()["accounts"][0].clone();
    assert_eq!(refused("accounts", json!([one, one])), "duplicate_account");
    assert_eq!(refused("score", json!(1)), "malformed_input", "a field that nothing reads");
    assert_eq!(refused("bonus", json!(0.05)), "malformed_input", "a floating-point number is not an exact amount");
}

#[test]
fn prices_that_never_move_are_not_a_risk_of_zero() {
    let series = |ps: &[Option<i64>]| (0..).zip(ps).map(|(i, p)| Point { t: common::day(i), price: p.map(Rat::int) }).collect::<Vec<_>>();
    let Estimate::Degenerate(d) = est::volatility(&series(&[Some(5); 30]), 86_400, 10).unwrap() else { panic!() };
    assert!(out(&d)["note"].as_str().unwrap().contains("frozen feed"));
    let gap = series(&[Some(100), Some(110), None, Some(50), Some(55)]);
    let Estimate::Estimated(d) = est::max_drawdown(&gap, 86_400).unwrap() else { panic!() };
    assert_eq!((d.relation, d.value, d.peak_at, d.trough_at), ("at_least", rat("6/11"), common::day(1), common::day(3)));
    let at = |t: &str, p: i64| Point { t: t.to_owned(), price: Some(Rat::int(p)) };
    let grid = |ps: &[Point]| code(est::volatility(ps, 86_400, 2));
    assert_eq!(grid(&[at("2025-01-01T00:00:00Z", 1), at("2025-01-02T01:00:00Z", 1)]), "off_grid_time");
    assert_eq!(grid(&[at("2025-01-01T00:00:00Z", 1), at("2025-01-01T00:00:00Z", 1)]), "duplicate_time");
    assert_eq!(grid(&[at("2025-01-01T00:00:00Z", 0)]), "non_positive_price");
}
#[test]
fn a_thin_tail_abstains_and_reports_only_the_worst_observation() {
    let xs: Vec<Rat> = (0..100).map(|i| Rat::new(i, 1_000).unwrap()).collect();
    let a = out(&est::historical_tail(&xs, &rat("0.99"), 5, 0.95).unwrap());
    assert_eq!((&a["state"], &a["known"]["worst_observed"], &a["value_at_risk"]), (&json!("abstained"), &json!("99/1000"), &Value::Null));
    let b = out(&est::historical_tail(&xs, &rat("0.95"), 5, 0.95).unwrap());
    assert_eq!((&b["value_at_risk"], &b["expected_shortfall"]), (&json!("47/500"), &json!("97/1000")));
    for confidence in [0.0, 1.0, f64::NAN, f64::INFINITY, -1.0] {
        assert!(est::historical_tail(&xs, &rat("0.95"), 5, confidence).is_err(), "{confidence}");
    }
}
#[test]
fn numbers_that_are_not_finite_never_become_an_estimate() {
    let bad = [f64::NAN, f64::INFINITY, f64::NEG_INFINITY];
    let how = || Permutations { seed: 1, block: 1, count: 199, min_each: 5 };
    for x in bad {
        let mut xs = vec![0.0; 40];
        for (i, v) in (0i32..).zip(xs.iter_mut()) {
            *v = f64::from(i % 3);
        }
        assert_eq!(
            code(est::correlation(&[Some(1.0), Some(2.0), Some(x), Some(4.0)], &[Some(1.0), Some(3.0), Some(2.0), Some(5.0)], 4, 0.95)),
            "finite_number_required"
        );
        xs[7] = x;
        assert_eq!(code(level_change(&xs, &h(Test::LevelChange), AFTER, how())), "finite_number_required");
        assert_eq!(code(anomalies(&vec![1.0; 100], &[x], &h(Test::Anomaly), AFTER, 100)), "finite_number_required");
        for p in [Path { sigma: x, periods: 1, fall: 0.1, draws: 1_000 }, Path { sigma: 0.1, periods: 1, fall: x, draws: 1_000 }] {
            assert_eq!(code(simulated_breach(&p, 1, &h(Test::SimulatedBreach), AFTER)), "simulation_inputs");
        }
    }
}
#[test]
fn exploratory_methods_need_a_hypothesis_declared_before_the_data() {
    let xs: Vec<f64> = (0..40).map(|i| f64::from(i % 3)).collect();
    let run = |h, from| level_change(&xs, &h, from, Permutations { seed: 1, block: 1, count: 999, min_each: 5 });
    let Outcome::Abstained { reason, .. } = run(h(Test::LevelChange), "2024-12-31T00:00:00Z").unwrap() else { panic!() };
    assert_eq!(reason, "declared_after_data_began");
    assert!(matches!(run(h(Test::LevelChange), "2025-01-01T00:00:00Z").unwrap(), Outcome::Estimated(_)), "at the first data point is in time");
    assert_eq!(code(run(h(Test::Anomaly), AFTER)), "declared_hypothesis_required");
    assert_eq!(code(run(declared(Test::LevelChange, 0.05, 500), AFTER)), "too_few_permutations_for_level");
}

#[test]
fn a_scenario_record_reproduces_and_a_changed_one_does_not() {
    let spec = |changes: &[(&str, Value)]| {
        let mut s = json!({"id": "s1", "method": "cascade/1", "evidence": [{"digest": "a".repeat(64), "revision": 1}], "assumptions": ["synthetic"], "input": base(), "seed": null});
        for (k, v) in changes {
            s[*k] = v.clone();
        }
        read::<scenario::Spec>(&s).and_then(scenario::run_scenario)
    };
    let r = out(&spec(&[]).unwrap());
    let again = |v: &Value| scenario::reproduce(&read(v).unwrap()).unwrap().reproduced;
    assert!(again(&r));
    let (mut input, mut result) = (r.clone(), r);
    input["spec"]["input"]["bonus"] = json!("0.06");
    result["result"]["debt"]["repaid"] = json!("0");
    assert!(!again(&input) && !again(&result));
    for (method, x) in [("stress/1", json!({"stress": "provider_failure", "points": 3})), ("stress-comparison/1", json!({"level": "mild"}))] {
        let r = spec(&[("method", json!(method)), ("input", x)]).unwrap();
        assert!(scenario::reproduce(&r).unwrap().reproduced);
    }
    let one = json!({"digest": "a".repeat(64), "revision": 1});
    for (k, v, want) in [
        ("evidence", json!([]), "versioned_evidence_required"),
        ("evidence", json!([one, one]), "evidence_listed_twice"),
        ("evidence", json!([{"digest": "zz", "revision": 1}]), "versioned_evidence_required"),
        ("evidence", json!([{"digest": "a".repeat(63), "revision": 1}]), "versioned_evidence_required"),
        ("evidence", json!([{"digest": "z".repeat(64), "revision": 1}]), "versioned_evidence_required"),
        ("assumptions", json!([]), "assumptions_required"),
        ("assumptions", json!([""]), "assumptions_required"),
        ("method", json!("score/1"), "malformed_input"),
        ("seed", json!(3), "method_uses_no_seed"),
    ] {
        assert_eq!(code(spec(&[(k, v)])), want, "{k}");
    }
    let simulated = |seed: Value| {
        let gate = json!({"hypothesis": h(Test::SimulatedBreach), "dataFrom": AFTER});
        spec(&[
            ("method", json!("simulated-breach/1")),
            ("seed", seed),
            ("input", json!({"parameters": {"sigma": 0.05, "periods": 2, "fall": 0.05, "draws": 1_000}, "gate": gate})),
        ])
    };
    assert_eq!(simulated(json!(7)).unwrap().result["seed"], 7);
    assert_eq!([Value::Null, json!(1i64 << 53)].map(|seed| code(simulated(seed))), ["seed_required"; 2]);
    let stress = |x| spec(&[("method", json!("stress/1")), ("input", x)]).unwrap().result_digest;
    assert_eq!(stress(json!({"stress": "shared_protocol"})), stress(json!({"stress": "shared_protocol", "points": 5})));
}

#[test]
fn sensitivity_ranks_parameters_and_reports_corners_without_a_value() {
    let ranges = |xs: &[(&'static str, [&str; 3])]| xs.iter().map(|(k, v)| (*k, v.map(rat))).collect::<BTreeMap<_, _>>();
    let ratio = |v: &BTreeMap<&str, Rat>| if v["d"].is_zero() { Ok(None) } else { (&v["c"] * &v["t"]).div(&v["d"]).map(Some) };
    let s = sensitivity(ratio, &ranges(&[("c", ["90", "100", "110"]), ("t", ["0.79", "0.8", "0.81"]), ("d", ["60", "80", "90"])])).unwrap();
    assert_eq!(s.single.iter().map(|x| x.parameter.as_str()).collect::<Vec<_>>(), ["d", "c", "t"]);
    assert_eq!((s.base, s.corners.evaluated, s.corners.lowest, s.corners.highest), (Some(Rat::one()), 8, Some(rat("79/100")), Some(rat("297/200"))));
    let hole = sensitivity(|v: &BTreeMap<&str, Rat>| Ok(if v["d"].is_zero() { None } else { Some(Rat::one()) }), &ranges(&[("d", ["0", "1", "2"])])).unwrap();
    assert_eq!((hole.corners.undefined, &hole.single[0].swing), (1, &None));
    let one = |_: &BTreeMap<String, Rat>| Ok(Some(Rat::one()));
    let many = |n: usize| (0..n).map(|i| (format!("p{i}"), ["0", "1", "2"].map(rat))).collect::<BTreeMap<_, _>>();
    assert_eq!(
        (code(sensitivity(one, &many(0))), code(sensitivity(one, &many(10))), code(sensitivity(one, &many(11)))),
        ("one_to_ten_parameters", "accepted", "one_to_ten_parameters")
    );
    assert_eq!(code(sensitivity(one, &BTreeMap::from([("a".to_owned(), ["2", "1", "3"].map(rat))]))), "range_not_ordered");
}

#[test]
fn every_method_in_the_catalogs_is_described_and_exists() {
    let all = catalog::methods().unwrap();
    let ids: BTreeSet<_> = all.iter().map(|m| &m.id).collect();
    assert_eq!((all.len(), ids.len()), (18, 18));
    let covered: BTreeSet<_> = all.iter().map(|m| out(&m.category).to_string()).collect();
    assert_eq!(covered, catalog::CATEGORIES.iter().map(|c| out(c).to_string()).collect());
    // The name must be a public function in the file that the path names.
    let exists = |path: &str| {
        let parts: Vec<_> = path.split("::").collect();
        let (name, modules) = (parts[parts.len() - 1], &parts[..parts.len() - 1]);
        let file = format!("{}/src/{}.rs", env!("CARGO_MANIFEST_DIR"), modules.join("/"));
        let text = std::fs::read_to_string(&file).unwrap_or_default();
        text.contains(&format!("pub fn {name}(")) || text.contains(&format!("pub fn {name}<"))
    };
    for m in &all {
        match out(m)["implemented_by"].as_str() {
            None => assert!(out(m)["gap"].is_string(), "{}", m.id),
            // The assurance crate arrives in a later change and checks its own two entries.
            Some(p) if p.starts_with("dsi_assurance::") => {}
            Some(p) => assert!(exists(p), "{p}"),
        }
    }
    let c = methods::catalog().unwrap();
    assert!(!c.unsupported.is_empty());
    for id in c.unsupported.keys() {
        let e = methods::method(id).unwrap_err();
        assert_eq!((e.code, e.detail.as_deref()), ("unsupported_variant", Some(id.as_str())));
    }
    assert_eq!(code(methods::method("constructor")), "unknown_method");
}

#[test]
fn extremes_are_answered_or_refused_and_never_crash() {
    // A chain of 20,000 wrappers and a ladder that has 2^40 paths.
    let holding = |asset: &str| exposure::Holding { holder: "h".to_owned(), asset: asset.to_owned(), value: Rat::int(8), backs: None };
    let part = |x: String, share: &str| exposure::Backing { underlying: x, share: rat(share) };
    let chain: exposure::Wraps = (0..20_000).map(|i| (format!("w{i}"), vec![part(format!("w{}", i + 1), "1")])).collect();
    assert_eq!(exposure::look_through(&[holding("w0")], &chain).unwrap().by_underlying, BTreeMap::from([("w20000".to_owned(), Rat::int(8))]));
    let ladder: exposure::Wraps = (0..40).map(|i| (format!("w{i}"), vec![part(format!("w{}", i + 1), "1/2"), part(format!("w{}", i + 1), "1/2")])).collect();
    assert_eq!(exposure::look_through(&[holding("w0")], &ladder).unwrap().total, Rat::int(8));
    let net = |n: usize| contagion::Network {
        nodes: (0..n).map(|i| format!("n{i}")).collect(),
        assets: (0..n).map(|i| (format!("n{i}"), Rat::one())).collect(),
        owes: vec![],
    };
    assert_eq!((code(net(contagion::MAX_NODES).clear()), code(net(contagion::MAX_NODES + 1).clear())), ("accepted", "too_many_nodes"));
    let huge = Rat::parse(&"9".repeat(400)).unwrap();
    let book = [liquidity::Level { price: huge.clone(), size: huge.clone() }];
    assert_eq!(liquidity::executable(&book, &huge, &huge, &Rat::zero()).unwrap().state, "full");
    assert_eq!(code(laboratory::system(&rat("2"))), "fraction_between_0_and_1");
}
#[test]
fn a_delay_and_a_change_of_parameters_name_the_accounts_they_reach() {
    let accounts = [("safe", Some(50)), ("edge", Some(78)), ("gone", Some(90)), ("blind", None)];
    let eligible = |a: &Option<i32>, limit: &i32| a.map(|d| d > *limit);
    let c = governance::parameter_change(&accounts, eligible, &80, &75).unwrap();
    assert_eq!(out(&c), json!({"exposed": ["edge"], "relieved": [], "already": ["gone"], "unknown": ["blind"]}));
    assert_eq!(out(&governance::parameter_change(&accounts, eligible, &75, &80).unwrap())["relieved"], json!(["edge"]));
    assert_eq!(code(governance::parameter_change(&[accounts[0], accounts[0]], eligible, &1, &1)), "account_listed_twice");
    let late = out(&oracle::delay_effect(&accounts, eligible, &80, &75));
    assert_eq!(late.to_string().matches("edge").count(), 1, "{late}");
    let safe = |debt: u128, limit: u128| governance::repayment_to_stay_safe(u(debt), |d| d > u(limit));
    assert_eq!((safe(78, 75), safe(75, 75), safe(0, 75)), (Some(u(3)), Some(u(0)), Some(u(0))));
    assert_eq!(governance::repayment_to_stay_safe(u(9), |_| true), None);
}
#[test]
fn draws_are_the_same_on_every_run() {
    let p = Path { sigma: 0.05, periods: 10, fall: 0.2, draws: 20_000 };
    let run = |seed| out(&simulated_breach(&p, seed, &h(Test::SimulatedBreach), AFTER).unwrap());
    let a = run(11);
    assert_eq!(a, run(11));
    assert_ne!(a["hits"], run(12)["hits"]);
    assert!((a["modelled_probability"].as_f64().unwrap() - a["closed_form"].as_f64().unwrap()).abs() < 4.0 * a["standard_error"].as_f64().unwrap());
    let xs: Vec<f64> = {
        let mut r = Prng::new(3);
        (0..100).map(|_| r.normal()).collect()
    };
    let d = |seed| est::block_bootstrap(&xs, est::mean, est::Draws { seed, block: 5, draws: 400, confidence: 0.95 }).unwrap();
    assert_eq!(out(&d(4)), out(&d(4)));
    assert_ne!(out(&d(4)), out(&d(5)));
    for (block, draws) in [(0, 100), (13, 100), (5, 99)] {
        assert!(est::block_bootstrap(&xs, est::mean, est::Draws { seed: 1, block, draws, confidence: 0.95 }).is_err());
    }
}

#[test]
fn a_refusal_names_its_reason_and_never_repeats_the_input() {
    const MARK: &str = "SYNTHETIC-SECRET-7f3a";
    let all = [
        read::<Rat>(&json!(MARK)).err(),
        read::<contagion::Network>(&json!({MARK: 1})).err(),
        STRESSES[0].at(&BTreeMap::new()).err(),
        assess_stress(MARK, 2).err(),
        compare_stresses(MARK).err(),
    ];
    for (i, e) in all.into_iter().enumerate() {
        let e = e.unwrap_or_else(|| panic!("case {i} was accepted"));
        assert!(!e.to_string().contains(MARK) && !dsi_contracts::DsiError::from(e.clone()).to_string().contains(MARK), "case {i}: {e}");
    }
}

#[test]
fn bounds_of_a_network_stop_at_the_limit_or_at_the_tolerance_whichever_comes_first() {
    // a and b owe each other 10 and an outsider 10, and own 1 each. Every round halves what is still possible.
    let owe = |id: &str, from: &str, to: &str| json!({"id": id, "from": from, "to": to, "amount": "10"});
    let net = json!({"nodes": ["a", "b", "c"], "assets": {"a": "1", "b": "1", "c": "0"}, "owes": [owe("1", "a", "b"), owe("2", "b", "a"), owe("3", "a", "c"), owe("4", "b", "c")]});
    let net: contagion::Network = read(&net).unwrap();
    let run = |limits: Value| net.bounds(&read(&limits).unwrap()).unwrap();
    let short = run(json!({"maxIterations": 3, "tolerance": "0"}));
    assert_eq!((short.state, short.iterations), ("not_converged", 3));
    let wide = run(json!({"maxIterations": 50, "tolerance": "3"}));
    assert_eq!((wide.state, wide.iterations, &wide.widest), ("bounded", 3, &rat("2.5")));
    assert_eq!(run(json!({"maxIterations": 40, "tolerance": "0"})), run(json!({"maxIterations": 40, "tolerance": "0", "digits": 30})));
}
#[test]
fn a_tie_in_the_twelfth_digit_goes_away_from_zero() {
    assert_eq!([100_000_000_000.5, -100_000_000_000.5, 100_000_000_000.25].map(est::sig), [100_000_000_001.0, -100_000_000_001.0, 100_000_000_000.0]);
}
#[test]
fn a_tail_that_ends_inside_a_loss_counts_its_part() {
    // 15 percent of ten losses is one and a half: all of 10 and half of 9.
    let xs: Vec<Rat> = (1..=10).map(Rat::int).collect();
    let Estimate::Estimated(t) = est::historical_tail(&xs, &rat("0.85"), 1, 0.95).unwrap() else { panic!() };
    assert_eq!(t.expected_shortfall, rat("29/3"));
}
#[test]
fn a_loss_equal_to_the_quantile_is_no_exceedance() {
    let Estimate::Estimated(b) = est::tail_backtest(&vec![Rat::one(); 60], &rat("0.9"), 50, 5).unwrap() else { panic!() };
    assert_eq!((b.trials, b.historical.exceedances, b.normal_baseline.exceedances), (10, 0, 0));
}
#[test]
fn distributions_refuse_a_parameter_out_of_range() {
    assert_eq!([0.0, 1.0, -0.1, 1.1, f64::NAN].map(|p| code(est::normal_quantile(p))), ["probability"; 5]);
    assert_eq!([0.0, -1.0, 2e9, f64::NAN].map(|shape| code(est::gamma_cdf(shape, 1.0))), ["shape_out_of_range"; 4]);
}

#[test]
fn a_block_bootstrap_draws_whole_blocks_from_a_circle() {
    let xs: Vec<f64> = (0..43).map(f64::from).collect();
    let (seen, draws) = (std::cell::RefCell::new(vec![]), est::Draws { seed: 4, block: 5, draws: 100, confidence: 0.5 });
    let note = |sample: &[f64]| {
        seen.borrow_mut().push(sample.to_vec());
        sample[0]
    };
    let got = est::block_bootstrap(&xs, note, draws).unwrap().interval;
    let (mut firsts, mut starts, mut r) = (vec![], BTreeSet::new(), Prng::new(4));
    for sample in seen.into_inner() {
        assert_eq!(sample.len(), 43);
        for block in sample.chunks(5) {
            assert!(block.windows(2).all(|w| w[1] == (w[0] + 1.0) % 43.0), "{block:?}");
            assert_eq!(block[0] as i64, r.int(0, 42).unwrap(), "every place is as likely as any other");
            starts.insert(block[0] as i64);
        }
        firsts.push(sample[0]);
    }
    assert_eq!(starts, (0..43).collect(), "every place starts a block, the last one too");
    firsts.sort_by(f64::total_cmp);
    assert_eq!((firsts.len(), got.lower, got.upper), (100, firsts[24], firsts[74]), "the 25th and the 75th of 100");
    for confidence in [0.0, 1.0] {
        assert_eq!(code(est::block_bootstrap(&xs, est::mean, est::Draws { confidence, ..draws })), "confidence_between_0_and_1");
    }
}
#[test]
fn distributions_agree_with_their_closed_forms() {
    let near = |a: f64, b: f64| assert!((a - b).abs() < 1e-12 * b.abs().max(1.0), "{a} and {b}");
    for x in [0.5f64, 3.5, 5.0, 30.0] {
        near(est::gamma_cdf(1.0, x).unwrap(), 1.0 - (-x).exp());
        near(est::gamma_cdf(2.0, x).unwrap(), 1.0 - (-x).exp() * (1.0 + x));
        near(est::gamma_cdf(0.5, x).unwrap(), 2.0 * est::normal_cdf((2.0 * x).sqrt()) - 1.0);
    }
    // The last one is beyond the first place where the search looks.
    for p in [1e-9, 0.5, 0.975, 1.0 - 1e-9] {
        let x = est::gamma_quantile(p, 1.0).unwrap();
        assert!((x / -(-p).ln_1p() - 1.0).abs() < 1e-6, "{x} for {p}");
    }
    assert_eq!([0.0, 1.0, f64::NAN].map(|p| code(est::gamma_quantile(p, 1.0))), ["probability"; 3]);
}
#[test]
fn an_interval_of_a_correlation_is_the_one_of_fisher() {
    let xs: Vec<Option<f64>> = (0..28).map(|i| Some(f64::from(i))).collect();
    let ys: Vec<Option<f64>> = (0..28).map(|i| Some(f64::from(i * 7 % 28))).collect();
    let Estimate::Estimated(c) = est::correlation(&xs, &ys, 10, 0.95).unwrap() else { panic!() };
    let far = |v: &[Option<f64>]| v.iter().map(|x| x.map(|x| x + 1e12)).collect::<Vec<_>>();
    assert_eq!(est::correlation(&far(&xs), &far(&ys), 10, 0.95).unwrap(), Estimate::Estimated(c.clone()), "a shift changes nothing");
    // 28 pairs: the half width is 1.95996 / 5.
    let width = 1.959_963_984_540_054 / 5.0;
    assert!((c.interval.lower - (c.value.atanh() - width).tanh()).abs() < 1e-10 && (c.interval.upper - (c.value.atanh() + width).tanh()).abs() < 1e-10);
    for confidence in [0.0, 1.0] {
        assert_eq!(code(est::correlation(&xs, &ys, 10, confidence)), "confidence_between_0_and_1");
    }
}
#[test]
fn a_simulation_that_misses_its_closed_form_says_so() {
    // One run in a thousand has two hits where 0.04 are expected.
    let p = Path { sigma: 0.05, periods: 1, fall: 0.18, draws: 1_000 };
    let run = |seed| match simulated_breach(&p, seed, &h(Test::SimulatedBreach), AFTER).unwrap() {
        Outcome::Abstained { reason, found: Some(found), .. } => (reason, found.hits),
        _ => panic!("no number is given"),
    };
    assert_eq!(run(684), ("simulation_disagrees_with_closed_form", 2));
    assert_eq!(run(1), ("too_few_simulated_events", 0));
}
#[test]
fn a_declaration_has_the_digest_of_its_content_and_the_first_of_equal_changes_counts() {
    let h = h(Test::LevelChange);
    assert_eq!(h.digest(), dsi_replay::canonical::digest(&out(h.declaration())).unwrap());
    // The deviations add up to -2 after two points and to 2 after six, with the same weight.
    let xs = [-1.0, -1.0, 1.0, 1.0, 1.0, 1.0, -1.0, -1.0];
    let how = Permutations { seed: 1, block: 1, count: 99, min_each: 2 };
    let Outcome::Estimated(c) = level_change(&xs, &h, AFTER, how).unwrap() else { panic!() };
    assert_eq!(c.candidate_index, 2);
}
#[test]
fn a_range_may_have_equal_ends_and_must_be_in_order() {
    let run = |r: [i64; 3]| code(sensitivity(|v| Ok(v.get("x").cloned()), &BTreeMap::from([("x", r.map(Rat::int))])));
    assert_eq!(
        [[1, 1, 1], [1, 1, 2], [1, 2, 2], [2, 1, 3], [1, 3, 2]].map(run),
        ["accepted", "accepted", "accepted", "range_not_ordered", "range_not_ordered"]
    );
}
#[test]
fn an_account_exactly_at_its_limit_is_not_hidden_by_a_late_oracle() {
    let s = even_system().unwrap();
    let price = |k: &str| Rat::int(BTreeMap::from([("ether", 2000), ("receipt", 2200), ("stable", 1)])[k]);
    // What an account may owe, and what it owes.
    let accounts: Vec<(bool, Rat, Rat)> = (s["accounts"].as_array().unwrap().iter())
        .map(|a| {
            let (k, c) = a["collateral"].as_object().unwrap().iter().next().unwrap();
            let of = |v: &Value| rat(v.as_str().unwrap());
            (k == "stable", of(&c["quantity"]) * price(k) * of(&c["threshold"]), of(&a["debt"]))
        })
        .collect();
    let stress = STRESSES.iter().find(|s| s.id == "oracle_delay").unwrap();
    for (stable, limit, debt) in &accounts {
        let left = debt.div(limit).unwrap();
        if *stable {
            continue;
        }
        let fall = (Rat::one() - &left).to_string();
        let Measure::Exact(got) = stress.at(&BTreeMap::from([("fall", rat(&fall)), ("passed_on", Rat::zero())])).unwrap() else { panic!() };
        let want: Rat = accounts.iter().filter(|(stable, limit, debt)| !stable && limit * &left < *debt).map(|a| &a.2).sum();
        assert_eq!(got, want);
    }
}
#[test]
fn faults_of_one_message_come_in_the_order_of_their_side() {
    use dsi_risk::mechanics::bridge::{Event, reconcile};
    let e = |kind: &str, amount: &str| read::<Event>(&json!({"kind": kind, "message_id": "m", "amount": amount, "final": true})).unwrap();
    let r = out(&reconcile(&[e("mint", "2"), e("mint", "3"), e("lock", "3"), e("lock", "4"), e("burn", "1"), e("burn", "2")]).unwrap());
    let sides: Vec<_> =
        r["faults"].as_array().unwrap().iter().filter(|f| f["fault"] == "message_with_two_amounts").map(|f| f["kind"].as_str().unwrap()).collect();
    assert_eq!(sides, ["burn", "lock", "mint"]);
}
#[test]
fn a_leg_without_a_positive_price_makes_a_composed_price_unusable() {
    let leg = |answer: i64, inverse| oracle::Leg {
        id: format!("leg {inverse}"),
        upstream: None,
        decimals: 0,
        reading: oracle::Reading::Fresh(oracle::Price { round: None, answer: answer.into(), age: 0 }),
        inverse,
    };
    for answer in [0, -1] {
        for inverse in [false, true] {
            let c = oracle::composed(&[leg(answer, inverse), leg(1, !inverse)], 8).unwrap();
            assert_eq!((c.state, c.answer), ("unusable", None), "{answer} {inverse}");
        }
    }
}
#[test]
fn a_late_price_hides_invents_both_or_neither() {
    // An account says what holds at the market price (0) and at the price that is seen (1).
    let (yes, no) = (Some(true), Some(false));
    let accounts = [("both", [yes, yes]), ("hidden", [yes, no]), ("early", [no, yes]), ("safe", [no, no]), ("a", [None, yes]), ("b", [no, None])];
    let got = oracle::delay_effect(&accounts, |a: &[Option<bool>; 2], at: &usize| a[*at], &1, &0);
    assert_eq!(out(&got), json!({"hidden": ["hidden"], "premature": ["early"], "both": ["both"], "undetermined": ["a", "b"]}));
}
#[test]
fn a_value_needs_a_price_and_two_scales_that_a_token_can_have() {
    use dsi_risk::mechanics::portfolio::{Amount, value_of};
    let run = |price, decimals, price_decimals| value_of(&Amount { units: u(1_500), decimals, price: u(price), price_decimals });
    assert_eq!(run(2_000, 3, 2).unwrap(), Rat::int(30));
    assert!(run(1, 77, 77).is_ok());
    assert_eq!([(1, 78, 0), (1, 0, 78), (1, 78, 78)].map(|(p, a, b)| code(run(p, a, b))), ["decimals_required"; 3]);
    assert_eq!(code(run(0, 0, 0)), "price_required");
}
#[test]
fn a_wrapped_receipt_holds_shares_and_both_ways_round_down() {
    let pool = dsi_risk::mechanics::shares::Staking::new(u(11), u(10)).unwrap();
    assert_eq!((pool.wrap(u(12)).unwrap(), pool.unwrap(u(9)).unwrap()), (u(10), u(9)));
    assert!(pool.wrap(u(0)).is_err() && pool.unwrap(u(0)).is_err());
}
#[test]
fn a_network_without_nodes_clears() {
    let net: contagion::Network = read(&json!({"nodes": [], "assets": {}, "owes": []})).unwrap();
    let cleared = net.clear().unwrap().expect("nothing is owed");
    assert_eq!(out(&cleared)["defaults"], json!([]));
}
#[test]
#[allow(clippy::float_cmp)] // small whole numbers
fn a_variance_of_large_numbers_does_not_lose_their_small_differences() {
    assert_eq!(est::variance(&[1e16, 1e16 + 2.0, 1e16 + 4.0]), 4.0);
}
#[test]
#[allow(clippy::float_cmp)] // a certain event, not an estimate
fn a_certain_count_has_probability_one_exactly() {
    for n in 1..200 {
        assert_eq!([(n, 0.07), (n + 3, 0.6), (0, 0.0)].map(|(k, p)| est::binomial_cdf(k, n as usize, p)), [1.0; 3], "{n}");
    }
    assert_eq!([(-1, 0.5), (3, 1.0)].map(|(k, p)| est::binomial_cdf(k, 9, p)), [0.0; 2]);
}
