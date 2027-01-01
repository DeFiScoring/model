//! Lending accounts rebuilt from a snapshot that does not change.
//!
//! Each account is calculated twice: exactly, as fractions, and in the scaled
//! integers that a named release would produce. The exact value is the
//! economics. The integer value is the verdict that the contract would give.
//!
//! - An account is one netting set. Accounts are never pooled.
//! - A missing, stale, future or non-positive price is never a zero. The
//!   account becomes undetermined, with a bound when one side is still known.
//! - No debt, an undefined ratio and a debt that rounds to zero are three
//!   different states.
//! - `liquidation_eligible` says that a threshold was crossed. It does not say
//!   that a liquidation happened.
use crate::release::{Aave, aave};
use crate::u256::{BPS, Direction, RAY, U256, WAD, down, mul_div};
use dsi_replay::canonical::{compare, digest, whole};
use dsi_replay::evidence::instant;
use dsi_replay::rational::Rat;
use dsi_replay::{Error, Result};
use num_bigint::BigInt;
use serde_json::{Value, json};
use std::collections::HashSet;

/// Schema of an input snapshot.
pub const SNAPSHOT: &str = "dsi-lending-snapshot/1";
const MAX_DECIMALS: u32 = 36;

fn bad(code: &'static str, at: &str) -> Error {
    Error::usage(code).with(at)
}

/// Why this price cannot be used at a time, or none when it can.
///
/// # Errors
/// When `as_of` is not an instant.
pub fn price_problem(price: &Value, as_of: &str, max_age_seconds: i64) -> Result<Option<String>> {
    let now = instant(as_of)?;
    let text = |k: &str| price[k].as_str().filter(|s| !s.is_empty());
    Ok(match (text("status"), price["value"].as_str()) {
        (Some("withheld"), _) => Some("withheld".into()),
        (status, _) if status != Some("observed") => Some(text("reason").or(status).unwrap_or("missing").into()),
        (_, value) => usable(value, &price["observed_at"], &price["known_at"], now, max_age_seconds).err().map(String::from),
    })
}
fn usable(value: Option<&str>, observed: &Value, known: &Value, now: i64, max_age_seconds: i64) -> std::result::Result<(), &'static str> {
    let plain = |v: &&str| !v.is_empty() && v.bytes().all(|b| b.is_ascii_digit()) && (v.len() == 1 || !v.starts_with('0'));
    if value.filter(plain).ok_or("malformed")? == "0" {
        return Err("non_positive");
    }
    let at = |v: &Value| v.as_str().and_then(|s| instant(s).ok()).ok_or("malformed");
    let (observed, known) = (at(observed)?, at(known)?);
    if known > now {
        Err("not_yet_known")
    } else if observed > known {
        Err("observed_after_known")
    } else if now - observed > max_age_seconds.saturating_mul(1000) {
        Err("stale")
    } else {
        Ok(())
    }
}

/// Which side of an account a leg is on.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Side {
    /// It backs the debt.
    Collateral {
        /// Whether the account uses it as collateral.
        enabled: bool,
        /// Liquidation threshold in basis points.
        threshold: U256,
        /// Loan-to-value limit in basis points, at most the threshold.
        ltv: U256,
    },
    /// It is owed.
    Debt,
}

fn active(side: Side, scaled: U256) -> bool {
    !scaled.is_zero() && !matches!(side, Side::Collateral { enabled: false, .. })
}

/// One balance of an account, with a usable price.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Leg {
    /// The side, with the parameters of that side.
    pub side: Side,
    /// Scaled balance.
    pub scaled: U256,
    /// Index with 27 decimals.
    pub index: U256,
    /// `10^decimals` of the token.
    pub unit: U256,
    /// Price of one token in base units.
    pub price: U256,
}

/// What the contract would calculate.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Fixed {
    /// Collateral in base units.
    pub collateral: U256,
    /// Debt in base units.
    pub debt: U256,
    /// Average liquidation threshold in basis points.
    pub average_threshold: U256,
    /// Average loan-to-value limit in basis points.
    pub average_ltv: U256,
    /// Health factor with 18 decimals. None without debt.
    pub health: Option<U256>,
    /// What can still be borrowed, in base units.
    pub available: U256,
}

/// One account in the integers of one release. Only enabled collateral and nonzero balances count.
///
/// # Errors
/// When a counted leg has an invalid scale, index, collateral factor or price, or a step does not fit in 256 bits.
pub fn fixed_account<'a>(legs: impl IntoIterator<Item = &'a Leg>, p: &Aave) -> Result<Fixed> {
    let (mut collateral, mut debt, mut by_threshold, mut by_ltv) = (U256::ZERO, U256::ZERO, U256::ZERO, U256::ZERO);
    for l in legs.into_iter().filter(|l| active(l.side, l.scaled)) {
        let token_unit = l.unit.small().is_some_and(|s| s.checked_ilog10().is_some_and(|d| d <= MAX_DECIMALS && s == 10_u128.pow(d)));
        if !token_unit {
            return Err(Error::usage("bad_decimals"));
        }
        if l.index < RAY {
            return Err(Error::usage("index_below_one"));
        }
        if let Side::Collateral { threshold, ltv, .. } = l.side {
            if threshold > BPS || ltv > BPS {
                return Err(Error::usage("expected_bps"));
            }
            if ltv > threshold {
                return Err(Error::usage("ltv_above_threshold"));
            }
        }
        match l.side {
            Side::Collateral { threshold, .. } if threshold.is_zero() && !p.zero_threshold_counts => {}
            _ if l.price.is_zero() => return Err(Error::usage("missing_price")),
            Side::Debt => {
                let units = mul_div(l.scaled, l.index, RAY, p.debt_index)?;
                debt = debt.plus(mul_div(units, l.price, l.unit, p.debt_value)?)?;
            }
            Side::Collateral { threshold, ltv, .. } => {
                let units = mul_div(l.scaled, l.index, RAY, p.collateral_index)?;
                let value = down(units, l.price, l.unit)?;
                collateral = collateral.plus(value)?;
                by_threshold = by_threshold.plus(value.times(threshold)?)?;
                by_ltv = by_ltv.plus(value.times(ltv)?)?;
            }
        }
    }
    let average = |sum: U256| if collateral.is_zero() { Ok(U256::ZERO) } else { sum.over(collateral) };
    let (average_threshold, average_ltv) = (average(by_threshold)?, average(by_ltv)?);
    let half_up = |a, b, c| mul_div(a, b, c, Direction::HalfUp);
    let health = if debt.is_zero() {
        None
    } else if p.truncated_threshold {
        Some(half_up(half_up(collateral, average_threshold, BPS)?, WAD, debt)?)
    } else {
        Some(half_up(by_threshold, WAD, debt)?.over(BPS)?)
    };
    let power = mul_div(collateral, average_ltv, BPS, p.borrow_power)?;
    Ok(Fixed { collateral, debt, average_threshold, average_ltv, health, available: power.minus_or_zero(debt) })
}

/// The sums of an account without rounding, as whole numbers over one denominator.
struct Exact {
    collateral: BigInt,
    adjusted: BigInt,
    debt: BigInt,
    denominator: BigInt,
}
impl Exact {
    fn value(&self, sum: &BigInt) -> Result<Rat> {
        Rat::new(sum.clone(), self.denominator.clone())
    }
}
fn exact_account(legs: &[&Leg], base_unit: U256) -> Result<Exact> {
    // Every unit is a power of ten, so the largest one is a multiple of the others.
    let unit = legs.iter().map(|l| l.unit).max().unwrap_or(U256::ONE);
    let denominator = RAY.big() * unit.big() * base_unit.big() * BPS.big();
    let mut x = Exact { collateral: 0.into(), adjusted: 0.into(), debt: 0.into(), denominator };
    for l in legs {
        let v = l.scaled.big() * l.index.big() * l.price.big() * unit.over(l.unit)?.big();
        match l.side {
            Side::Debt => x.debt += v * BPS.big(),
            Side::Collateral { threshold, .. } => {
                x.adjusted += &v * threshold.big();
                x.collateral += v * BPS.big();
            }
        }
    }
    Ok(x)
}

struct RawLeg {
    id: String,
    leg: Leg,
    unpriced: Option<String>,
}
struct Context {
    as_of: String,
    max_age: i64,
    base_unit: U256,
    release: &'static Aave,
}

fn decimals(v: &Value) -> Option<u32> {
    whole(v).and_then(|d| u32::try_from(d).ok()).filter(|d| *d <= MAX_DECIMALS)
}
fn uint(v: &Value, at: &str, field: &str) -> Result<U256> {
    U256::parse(v.as_str().unwrap_or_default()).map_err(|e| Error { detail: Some(format!("{at}.{field}")), ..e })
}
fn basis_points(v: &Value, at: &str, field: &str) -> Result<U256> {
    let n = whole(v).and_then(|n| u64::try_from(n).ok()).filter(|n| *n <= 10_000);
    n.map(U256::from).ok_or_else(|| bad("expected_bps", &format!("{at}.{field}")))
}
fn leg(l: &Value, at: &str, c: &Context) -> Result<RawLeg> {
    let side = l["side"].as_str().filter(|s| ["collateral", "debt"].contains(s)).ok_or_else(|| bad("bad_side", at))?;
    let unit = U256::ten_to(decimals(&l["decimals"]).ok_or_else(|| bad("bad_decimals", at))?)?;
    let index = uint(&l["index_ray"], at, "index_ray")?;
    if index < RAY {
        return Err(bad("index_below_one", at));
    }
    let scaled = uint(&l["scaled_balance"], at, "scaled_balance")?;
    let side = if side == "debt" {
        Side::Debt
    } else {
        let enabled = l["enabled_as_collateral"].as_bool().ok_or_else(|| bad("bad_collateral_flag", at))?;
        let threshold = basis_points(&l["liquidation_threshold_bps"], at, "liquidation_threshold_bps")?;
        let ltv = basis_points(&l["ltv_bps"], at, "ltv_bps")?;
        if ltv > threshold {
            return Err(bad("ltv_above_threshold", at));
        }
        Side::Collateral { enabled, threshold, ltv }
    };
    let active = active(side, scaled);
    let unpriced = if active { price_problem(&l["price"], &c.as_of, c.max_age)? } else { None };
    let price = if active && unpriced.is_none() { uint(&l["price"]["value"], at, "price")? } else { U256::ZERO };
    let id = l["leg_id"].as_str().unwrap_or_default().to_string();
    Ok(RawLeg { id, leg: Leg { side, scaled, index, unit, price }, unpriced })
}

/// One account of a result.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Account {
    /// Its name in the snapshot.
    pub id: String,
    /// Exact health factor. None without debt, and none when a price is missing.
    pub health: Option<Rat>,
    /// Whether every price that matters could be used.
    pub determined: bool,
    /// Whether the threshold was crossed. None when the prices that are missing could decide it.
    pub liquidation_eligible: Option<bool>,
    /// The integers of the contract. None when a price is missing.
    pub fixed: Option<Fixed>,
    value: Value,
}
impl Account {
    /// The record as in `dsi-lending-reconstruction/1`.
    #[must_use]
    pub fn to_value(&self) -> &Value {
        &self.value
    }
}
fn text(r: Option<&Rat>) -> Value {
    r.map_or(Value::Null, |r| r.to_string().into())
}

fn account(id: &str, legs: &[RawLeg], c: &Context) -> Result<Account> {
    let active: Vec<&RawLeg> = legs.iter().filter(|l| active(l.leg.side, l.leg.scaled)).collect();
    let priced: Vec<&Leg> = active.iter().filter(|l| l.unpriced.is_none()).map(|l| &l.leg).collect();
    let x = exact_account(&priced, c.base_unit)?;
    if priced.len() < active.len() { bounds(id, &active, &priced, &x, c) } else { settled(id, &priced, &x, c) }
}

fn bounds(id: &str, active: &[&RawLeg], priced: &[&Leg], x: &Exact, c: &Context) -> Result<Account> {
    let is_debt = |l: &&&RawLeg| l.leg.side == Side::Debt;
    let dark = || active.iter().filter(|l| l.unpriced.is_some());
    let (dark_debt, dark_collateral) = (dark().any(|l| is_debt(&l)), dark().any(|l| !is_debt(&l)));
    let no_collateral = dark_debt && active.iter().all(|l| is_debt(&l));
    // More collateral can only raise the ratio. More debt can only lower it.
    let owed = x.debt > BigInt::ZERO;
    let known = if owed { Some(Rat::new(x.adjusted.clone(), x.debt.clone())?) } else { None };
    let lower = known.as_ref().filter(|_| !dark_debt);
    let zero = Rat::zero(); // unknown debt above zero with no enabled collateral has a ratio of zero
    let upper = if no_collateral { Some(&zero) } else { known.as_ref().filter(|_| !dark_collateral) };
    // The verdict is the one of the release, so a bound decides it only beyond
    // the most that rounding could move it: one token unit and one base unit
    // for each priced leg, one basis point of an average that is cut, and the
    // last place of the ratio.
    let unit = Rat::int(c.base_unit.big());
    let (adjusted, debt) = (x.value(&x.adjusted)? * unit.clone(), x.value(&x.debt)? * unit.clone());
    let mut slack = Rat::int(4) + debt.div(&Rat::int(WAD.big()))?;
    for l in priced {
        slack = slack + Rat::one() + Rat::new(l.price.big(), l.unit.big())?;
    }
    if c.release.truncated_threshold {
        slack = slack + x.value(&x.collateral)? * unit.div(&Rat::int(BPS.big()))?;
    }
    // Under a release that rounds debt up, any debt is at least one unit.
    let bare = no_collateral && c.release.debt_value == Direction::Ceil;
    let eligible = if !active.iter().any(|l| is_debt(&l)) {
        Some(false)
    } else if bare || (!dark_collateral && owed && &adjusted + &slack < debt) {
        Some(true)
    } else if !dark_debt && &debt + &slack < adjusted {
        Some(false)
    } else {
        None
    };
    let unpriced: Vec<Value> =
        dark().map(|l| json!({"leg_id": l.id, "side": if l.leg.side == Side::Debt { "debt" } else { "collateral" }, "reason": l.unpriced})).collect();
    let value = json!({"account_id": id, "unpriced": unpriced, "health_state": "undetermined", "debt_ratio_state": "undetermined",
        "exact": {"collateral_value": null, "adjusted_collateral": null, "debt_value": null, "health_factor": null, "ltv": null, "weighted_threshold": null, "buffer": null, "uniform_price_drop_to_threshold": null},
        "bounds": {"lower": text(lower), "upper": text(upper)}, "fixed": null, "fixed_state": "undetermined",
        "liquidation_eligible": eligible, "eligibility_basis": if eligible.is_none() { "undetermined" } else { "bound" }});
    Ok(Account { id: id.into(), health: None, determined: false, liquidation_eligible: eligible, fixed: None, value })
}

fn settled(id: &str, priced: &[&Leg], x: &Exact, c: &Context) -> Result<Account> {
    let f = fixed_account(priced.iter().copied(), c.release)?;
    let (has_debt, has_collateral) = (x.debt > BigInt::ZERO, x.collateral > BigInt::ZERO);
    let ratio = |on: bool, a: &BigInt, b: &BigInt| if on { Rat::new(a.clone(), b.clone()).map(Some) } else { Ok(None) };
    let health = ratio(has_debt, &x.adjusted, &x.debt)?;
    let buffer = &x.adjusted - &x.debt;
    // The same fall of every collateral price that brings the health factor to one.
    let drop = ratio(has_debt && buffer >= BigInt::ZERO, &buffer, &x.adjusted)?;
    let eligible = f.health.is_some_and(|h| h < WAD);
    let value = json!({"account_id": id, "unpriced": [],
        "health_state": if has_debt { "defined" } else { "no_debt" },
        "debt_ratio_state": match (has_debt, has_collateral) { (true, true) => "defined", (true, false) => "undefined_no_collateral", (false, true) => "zero_debt", (false, false) => "empty" },
        "exact": {"collateral_value": text(Some(&x.value(&x.collateral)?)), "adjusted_collateral": text(Some(&x.value(&x.adjusted)?)), "debt_value": text(Some(&x.value(&x.debt)?)),
            "health_factor": text(health.as_ref()), "ltv": text(ratio(has_collateral, &x.debt, &x.collateral)?.as_ref()),
            "weighted_threshold": text(ratio(has_collateral, &x.adjusted, &x.collateral)?.as_ref()),
            "buffer": text(Some(&x.value(&buffer)?)), "uniform_price_drop_to_threshold": text(drop.as_ref())},
        "bounds": null,
        "fixed": {"total_collateral_base": f.collateral.to_string(), "total_debt_base": f.debt.to_string(),
            "avg_liquidation_threshold_bps": f.average_threshold.to_string(), "avg_ltv_bps": f.average_ltv.to_string(),
            "health_factor_wad": f.health.map(|h| h.to_string()), "available_borrows_base": f.available.to_string()},
        "fixed_state": if !f.debt.is_zero() { "defined" } else if has_debt { "debt_rounds_to_zero" } else { "no_debt" },
        "liquidation_eligible": eligible, "eligibility_basis": "fixed"});
    Ok(Account { id: id.into(), health, determined: true, liquidation_eligible: Some(eligible), fixed: Some(f), value })
}

/// Every account of a snapshot under one release.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Reconstruction {
    /// In order of name.
    pub accounts: Vec<Account>,
    /// `breach`, `undetermined` or `no_breach`.
    pub state: &'static str,
    /// The release.
    pub profile: &'static str,
    /// The time of the snapshot.
    pub as_of: String,
    /// Digest of the whole snapshot.
    pub input_digest: String,
}

/// Rebuilds every account of a snapshot.
///
/// # Errors
/// On a release that was not read, on ambiguous input, and when a step does not fit in 256 bits.
pub fn reconstruct(snapshot: &Value, release: &str) -> Result<Reconstruction> {
    let release = aave(release)?;
    if snapshot["schema"] != SNAPSHOT {
        return Err(Error::usage("unsupported_schema"));
    }
    let as_of = snapshot["as_of"].as_str().ok_or(Error::usage("invalid_instant"))?;
    instant(as_of)?;
    let max_age = whole(&snapshot["max_price_age_seconds"]).filter(|n| *n >= 0).ok_or(Error::usage("bad_max_price_age"))?;
    let base_unit = U256::ten_to(decimals(&snapshot["base_currency"]["decimals"]).ok_or(Error::usage("bad_base_currency"))?)?;
    let c = Context { as_of: as_of.into(), max_age, base_unit, release };
    let mut parsed: Vec<(&str, Vec<RawLeg>)> = vec![];
    let mut seen = HashSet::new();
    for a in snapshot["accounts"].as_array().ok_or(Error::usage("bad_accounts"))? {
        let id = a["account_id"].as_str().filter(|s| !s.is_empty()).ok_or(Error::usage("bad_account_id"))?;
        if !seen.insert(id) {
            return Err(bad("duplicate_account", id));
        }
        let (mut legs, mut names) = (vec![], HashSet::new());
        for l in a["legs"].as_array().ok_or_else(|| bad("bad_legs", id))? {
            let at = format!("{id}/{}", l["leg_id"].as_str().unwrap_or_default());
            if !l["leg_id"].as_str().is_some_and(|s| !s.is_empty() && names.insert(s)) {
                return Err(bad("duplicate_or_missing_leg", &at));
            }
            legs.push(leg(l, &at, &c)?);
        }
        parsed.push((id, legs));
    }
    parsed.sort_by(|a, b| compare(a.0, b.0));
    let accounts = parsed.iter().map(|(id, legs)| account(id, legs, &c)).collect::<Result<Vec<_>>>()?;
    let has = |v: Option<bool>| accounts.iter().any(|a| a.liquidation_eligible == v);
    let state = if has(Some(true)) {
        "breach"
    } else if has(None) {
        "undetermined"
    } else {
        "no_breach"
    };
    Ok(Reconstruction { accounts, state, profile: release.id, as_of: as_of.into(), input_digest: digest(snapshot)? })
}

impl Reconstruction {
    /// The lowest exact health factor among the accounts whose prices could be used.
    #[must_use]
    pub fn worst_known_health(&self) -> Option<&Rat> {
        self.accounts.iter().filter_map(|a| a.health.as_ref()).min()
    }
    /// The record `dsi-lending-reconstruction/1`.
    #[must_use]
    pub fn to_value(&self) -> Value {
        let with = |v: Option<bool>| self.accounts.iter().filter(|a| a.liquidation_eligible == v).map(|a| a.id.as_str()).collect::<Vec<_>>();
        let worst = self.worst_known_health();
        // An undetermined account can be worse, so the minimum is then unknown.
        let sure = worst.filter(|_| self.accounts.iter().all(|a| a.determined));
        json!({"schema": "dsi-lending-reconstruction/1", "evidence_class": "deterministic_calculation", "profile": self.profile, "as_of": self.as_of,
            "input_digest": self.input_digest, "accounts": self.accounts.iter().map(Account::to_value).collect::<Vec<_>>(),
            "portfolio": {"state": self.state, "breached_accounts": with(Some(true)), "undetermined_accounts": with(None),
                "worst_health_factor": text(sure), "worst_known_health_factor": text(worst),
                "pooled_health_factor": null}, // absent on purpose: accounts are separate netting sets
            "limits": ["research calculation, not a score, grade or credit decision", "efficiency-mode parameters must be resolved into each leg before reconstruction"]})
    }
}
