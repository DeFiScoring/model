//! Reads one recorded job and gives the result in the form of the recorded answer.
#![allow(dead_code, clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a test may fail loudly
use dsi_finance::boundary::{Boundary, LowestPrice, liquidation_price};
use dsi_finance::comet::{self, Asset, Base, Borrower, Curve};
use dsi_finance::morpho::{self, Holding, Market, Part};
use dsi_finance::morpho_oracle::{self, Feed, Side};
use dsi_finance::observed::{self, CometAsset, CometReadings, Context, MorphoReadings, Position, Reading, Verdict};
use dsi_finance::u256::Direction;
use dsi_finance::{Error, Result, U256, events, position, units};
use dsi_replay::prng::Prng;
use num_bigint::{BigInt, BigUint};
use serde_json::{Value, json};

pub fn u(v: &Value) -> U256 {
    U256::parse(v.as_str().expect("a number as text")).expect("fits")
}
pub fn n(x: u128) -> U256 {
    U256::new(x)
}
/// A seeded generator of small and large numbers.
pub struct Gen(Prng);
impl Gen {
    pub fn new(seed: u64) -> Self {
        Self(Prng::new(seed))
    }
    pub fn int(&mut self, lo: i64, hi: i64) -> i64 {
        self.0.int(lo, hi).unwrap()
    }
    pub fn num(&mut self, lo: i64, hi: i64) -> U256 {
        U256::from(u64::try_from(self.int(lo, hi)).unwrap())
    }
    pub fn big(&mut self, lo: U256, hi: U256) -> U256 {
        narrow(&self.0.big(&lo.big(), &hi.big()).unwrap())
    }
    pub fn pick<T: Clone>(&mut self, xs: &[T]) -> T {
        xs[usize::try_from(self.int(0, i64::try_from(xs.len()).unwrap() - 1)).unwrap()].clone()
    }
    pub fn one_in(&mut self, k: i64) -> bool {
        self.int(1, k) == 1
    }
    pub fn shuffle<T>(&mut self, xs: &mut [T]) {
        for i in (1..xs.len()).rev() {
            xs.swap(i, usize::try_from(self.int(0, i64::try_from(i).unwrap())).unwrap());
        }
    }
}
pub fn narrow(x: &BigInt) -> U256 {
    U256::narrow(&BigUint::try_from(x.clone()).expect("not negative")).expect("fits")
}

fn base(v: &Value) -> Base {
    Base { price: u(&v["price"]), scale: u(&v["scale"]) }
}
fn asset(v: &Value) -> Asset {
    Asset {
        balance: u(&v["balance"]),
        price: Some(u(&v["price"])),
        scale: u(&v["scale"]),
        borrow_factor: u(&v["borrowFactor"]),
        liquidate_factor: u(&v["liquidateFactor"]),
        liquidation_factor: u(&v["liquidationFactor"]),
    }
}
fn borrower(v: &Value) -> Borrower {
    let assets = v["assets"].as_array().unwrap().iter().map(asset).collect();
    Borrower { principal: u(&v["principal"]), borrow_index: u(&v["borrowIndex"]), base: base(&v["base"]), assets }
}
fn curve(v: &Value) -> Curve {
    Curve { base: u(&v["base"]), low: u(&v["low"]), high: u(&v["high"]), kink: u(&v["kink"]) }
}
fn market(v: &Value) -> Market {
    Market { borrow_assets: u(&v["borrowAssets"]), borrow_shares: u(&v["borrowShares"]), lltv: u(&v["lltv"]) }
}
fn seconds(v: &Value) -> u64 {
    v.as_str().unwrap().parse().unwrap()
}
fn side(v: &Value) -> Side {
    let digits = |v: &Value| u32::try_from(v.as_u64().unwrap()).unwrap();
    let feeds = v["feeds"].as_array().unwrap().iter().map(|f| Feed { answer: Some(u(&f["answer"])), decimals: digits(&f["decimals"]) }).collect();
    Side { decimals: digits(&v["decimals"]), feeds, vault: Some((u(&v["sample"]), u(&v["assets"]))) }
}
fn reading(v: &Value) -> Reading {
    if v["status"] == "observed" {
        Reading::Observed { value: u(&v["value"]), block: v["block"].as_u64().unwrap(), updated_at: v["updated_at"].as_u64() }
    } else {
        Reading::Failed(v["reason"].as_str().unwrap_or_default().into())
    }
}
fn context(v: &Value) -> Context {
    let at = |k: &str| v[k].as_u64().unwrap();
    Context { block: at("block"), as_of: at("as_of"), max_price_age: at("max_price_age") }
}
fn verdict(v: &Verdict) -> Value {
    json!({"liquidatable": v.liquidatable, "health": {"lower": v.lower.as_ref().map(ToString::to_string), "upper": v.upper.as_ref().map(ToString::to_string)}})
}
fn seen(p: &Position) -> Value {
    let unread: Vec<_> = p.unread.iter().map(|(f, r)| json!({"field": f, "reason": r})).collect();
    json!({"id": p.id, "method": p.method, "state": if unread.is_empty() { "complete" } else { "partial" }, "unread": unread, "contract": verdict(&p.contract), "current": verdict(&p.current)})
}
pub fn comet_readings(v: &Value) -> CometReadings {
    let assets = v["assets"].as_array().unwrap().iter();
    let assets = assets.map(|a| CometAsset {
        id: a["id"].as_str().unwrap().into(),
        balance: reading(&a["balance"]),
        price: reading(&a["price"]),
        scale: u(&a["scale"]),
        liquidate_factor: u(&a["liquidateFactor"]),
    });
    CometReadings {
        id: v["id"].as_str().unwrap().into(),
        principal: reading(&v["principal"]),
        borrow_index: reading(&v["borrow_index"]),
        base_price: reading(&v["base"]["price"]),
        base_scale: u(&v["base"]["scale"]),
        assets: assets.collect(),
        assets_listed: v["assets_listed"].as_bool().unwrap(),
    }
}
pub fn morpho_readings(v: &Value) -> MorphoReadings {
    let m = |k: &str| reading(&v["market"][k]);
    MorphoReadings {
        id: v["id"].as_str().unwrap().into(),
        shares: reading(&v["shares"]),
        collateral: reading(&v["collateral"]),
        price: reading(&v["price"]),
        lltv: u(&v["lltv"]),
        borrow_assets: m("borrowAssets"),
        borrow_shares: m("borrowShares"),
        last_update: m("last_update"),
        rate: m("rate"),
    }
}
fn boundary(b: Boundary) -> Value {
    match b {
        Boundary::Already => json!({"already": true}),
        Boundary::Never => json!({"at": null}),
        Boundary::At(x) => json!({"at": x.to_string()}),
    }
}

/// One job: `[kind, input]`.
pub fn run(kind: &str, q: &Value) -> Value {
    result(kind, q).unwrap_or_else(|e| json!({"error": e.code}))
}
fn direction(v: &Value) -> Option<Direction> {
    match v.as_str() {
        None => None,
        Some("floor") => Some(Direction::Floor),
        Some("ceil") => Some(Direction::Ceil),
        Some("half_up") => Some(Direction::HalfUp),
        Some(x) => panic!("direction {x}"),
    }
}
fn result(kind: &str, q: &Value) -> Result<Value> {
    Ok(match kind {
        "aave" => position::reconstruct(&q["snapshot"], q["profile"].as_str().unwrap())?.to_value(),
        "tape" => {
            let events = q["events"].as_array().unwrap().iter().map(events::Event::from_json).collect::<Result<Vec<_>>>()?;
            events::scaled_balances(&events, q["profile"].as_str().unwrap())?.to_value()
        }
        "units" => {
            let digits = |k: &str| u32::try_from(q[k].as_u64().unwrap()).unwrap();
            let x = units::to_units(q["text"].as_str().unwrap(), digits("from"), direction(&q["direction"]))?;
            json!([
                x.to_string(),
                units::from_units(x, digits("from"))?,
                units::rescale(x, digits("from"), digits("to"), direction(&q["direction"]))?.to_string()
            ])
        }
        "comet" => {
            let b = borrower(q);
            let a = comet::account(&b)?;
            let mut out = json!({"debt": a.debt.to_string(), "debtValue": a.debt_value.to_string(), "collateral": a.collateral.to_string(), "borrowing": a.borrowing.to_string(),
                "liquidation": a.liquidation.to_string(), "liquidatable": a.liquidatable, "capacity": a.capacity.to_string()});
            if let Some(x) = comet::absorb(&b)? {
                out["absorb"] = json!({"credit": x.credit.to_string(), "supplied": x.supplied.to_string(), "shortfall": x.shortfall.to_string()});
            }
            out
        }
        "comet_accrue" => {
            let m = &q["market"];
            let m = comet::Market {
                supply_index: u(&m["supplyIndex"]),
                borrow_index: u(&m["borrowIndex"]),
                supply_base: u(&m["supplyBase"]),
                borrow_base: u(&m["borrowBase"]),
                supply: curve(&m["supply"]),
                borrow: curve(&m["borrow"]),
            };
            let a = comet::accrue(&m, seconds(&q["seconds"]))?;
            json!({"utilization": comet::rates(&m)?.0.to_string(), "supplyIndex": a.supply_index.to_string(), "borrowIndex": a.borrow_index.to_string()})
        }
        "quote" => comet::quote(u(&q["amount"]), base(&q["base"]), &asset(&q["asset"]), u(&q["storeFrontFactor"]))?.to_string().into(),
        "morpho" => {
            let m = market(&q["market"]).accrue(u(&q["rate"]), seconds(&q["seconds"]))?;
            let (p, price) = (Holding { shares: u(&q["position"]["shares"]), collateral: u(&q["position"]["collateral"]) }, u(&q["price"]));
            let a = morpho::position(p, &m, price)?;
            let mut out = json!({"borrowAssets": m.borrow_assets.to_string(), "debt": a.debt.to_string(), "limit": a.limit.to_string(), "liquidatable": a.liquidatable, "capacity": a.headroom.to_string()});
            if a.liquidatable {
                let take = p.collateral.over(u(&q["part"]))?.max(U256::ONE);
                out["liquidate"] = match morpho::liquidate(p, &m, price, Part::Seize(take)) {
                    Err(Error { code, .. }) => code.into(),
                    Ok(l) => {
                        let l = l.expect("liquidatable");
                        json!({"repaid": l.repaid.to_string(), "repaidShares": l.repaid_shares.to_string(), "badDebt": l.bad_debt.to_string(), "shares": l.left.shares.to_string()})
                    }
                };
            }
            out
        }
        "oracle" => {
            let p = morpho_oracle::price(&side(&q["base"]), &side(&q["quote"]))?;
            let exact = p.exact.to_string();
            let (n, d) = exact.split_once('/').unwrap_or((&exact, "1"));
            json!({"price": p.price.to_string(), "n": n, "d": d})
        }
        "oracle_lost" => morpho_oracle::price(&side(&q["base"]), &side(&q["quote"]))?.lost_ppb.to_string().into(),
        "observed_comet" => seen(&observed::comet_position(&comet_readings(&q["position"]), &context(&q["context"]))?),
        "observed_morpho" => seen(&observed::morpho_position(&morpho_readings(&q["position"]), &context(&q["context"]))?),
        "boundary_comet" => {
            let mut b = borrower(q);
            let now = b.assets[0].price.unwrap();
            boundary(liquidation_price(
                |x| {
                    b.assets[0].price = Some(x);
                    Ok(comet::account(&b)?.liquidatable)
                },
                now,
                LowestPrice::One,
            )?)
        }
        "boundary_morpho" => {
            let m = market(&q["market"]).accrue(u(&q["rate"]), seconds(&q["seconds"]))?;
            let p = Holding { shares: u(&q["position"]["shares"]), collateral: u(&q["position"]["collateral"]) };
            boundary(liquidation_price(|x| Ok(morpho::position(p, &m, x)?.liquidatable), u(&q["price"]).times(n(2))?, LowestPrice::Zero)?)
        }
        "portfolio" => {
            let judged: Vec<Position> = q["positions"]
                .as_array()
                .unwrap()
                .iter()
                .map(|p| {
                    if p["kind"] == "comet" {
                        observed::comet_position(&comet_readings(&p["position"]), &context(&q["context"]))
                    } else {
                        observed::morpho_position(&morpho_readings(&p["position"]), &context(&q["context"]))
                    }
                })
                .collect::<Result<_>>()?;
            let list: Vec<(&str, &Verdict)> = judged.iter().map(|p| (p.id.as_str(), &p.current)).collect();
            let searched: Vec<(&str, bool)> =
                q["searched"].as_array().unwrap().iter().map(|s| (s["id"].as_str().unwrap(), s["complete"].as_bool().unwrap())).collect();
            let p = observed::positions(&list, &searched)?;
            let text = |r: &Option<dsi_replay::rational::Rat>| r.as_ref().map(ToString::to_string);
            json!({"state": p.state, "breached": p.breached, "undetermined": p.undetermined, "unanswered": p.unanswered, "lowest_health": {"exact": text(&p.lowest_health.exact), "at_most": text(&p.lowest_health.at_most)}, "pooled_health": null})
        }
        other => panic!("unknown job {other}"),
    })
}
