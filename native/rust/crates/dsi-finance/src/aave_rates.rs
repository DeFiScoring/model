//! The borrow and supply rate of an Aave v3 reserve from its utilization.
//!
//! The borrow rate rises along one slope up to the optimal usage and along a second one above it. Suppliers get the part of
//! it that is really lent out, without the reserve factor. A deficit counts among what suppliers are owed, so it lowers
//! their rate and not that of borrowers. Every step rounds half up. The curve is written from this arithmetic, which is the
//! same in v3.3 to v3.7, and no contract code is copied.
//!
//! A reserve of v3.3 without virtual accounting, which was GHO, pays no supply rate and always costs the base rate. It is no
//! reserve of this kind and has no answer here.
use crate::release::aave;
use crate::u256::{BPS, Direction::HalfUp, RAY, U256, mul_div};
use dsi_replay::{Error, Result};
use serde::{Deserialize, Serialize};

/// Name of the calculation.
pub const METHOD: &str = "aave-rates/2";
/// The releases whose interest-rate curves were checked.
pub const RELEASES: [&str; 5] = ["aave-v3.3", "aave-v3.4", "aave-v3.5", "aave-v3.6", "aave-v3.7"];
/// One basis point with 27 decimals.
const BPS_RAY: U256 = U256::new(100_000_000_000_000_000_000_000);
/// The highest rate that a reserve accepts, 1000 percent.
const MAX_RATE: u64 = 100_000;

/// The curve in basis points, as a reserve stores it.
#[derive(Clone, Copy, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Curve {
    /// Usage at which the second slope starts. 100 to 9900.
    pub optimal_usage_bps: u32,
    /// Rate of an unused reserve.
    pub base_bps: u32,
    /// What is added up to the optimal usage.
    pub slope_1_bps: u32,
    /// What is added from there to full usage.
    pub slope_2_bps: u32,
}
/// One reserve at one moment. Amounts are in raw units of its token.
#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Reserve {
    /// The release of the contract.
    pub release: String,
    /// Its curve.
    pub curve: Curve,
    /// What can still be borrowed or withdrawn: the virtual balance.
    pub available_liquidity: U256,
    /// All debt with interest.
    pub total_debt: U256,
    /// Debt that was written off and not covered yet. In v3.3 also what bridges minted without backing.
    pub deficit: U256,
    /// The part of the interest that the protocol keeps.
    pub reserve_factor_bps: u32,
}
/// Rates for one year and usages, all with 27 decimals.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
pub struct Rates {
    /// Debt over debt and liquidity.
    pub borrow_usage: U256,
    /// The same with the deficit in the denominator.
    pub supply_usage: U256,
    /// What borrowers pay.
    pub borrow_rate: U256,
    /// What suppliers get.
    pub supply_rate: U256,
}

/// Calculates the rates of a reserve.
///
/// # Errors
/// For a release whose curve was not read, a curve that no reserve accepts, and a step that does not fit in 256 bits.
pub fn rates(r: &Reserve) -> Result<Rates> {
    aave(&r.release)?;
    if !RELEASES.contains(&r.release.as_str()) {
        return Err(Error::usage("unsupported_release").with(&r.release));
    }
    let c = r.curve;
    let highest = [c.base_bps, c.slope_1_bps, c.slope_2_bps].into_iter().map(u64::from).sum::<u64>();
    let keeps = U256::new(r.reserve_factor_bps.into());
    if !(100..=9_900).contains(&c.optimal_usage_bps) || c.slope_1_bps > c.slope_2_bps || highest > MAX_RATE || keeps > BPS {
        return Err(Error::usage("rate_parameters"));
    }
    let ray = |bps: u32| BPS_RAY.times(U256::new(bps.into()));
    let mul = |a, b| mul_div(a, b, RAY, HalfUp);
    let div = |a, b| mul_div(a, RAY, b, HalfUp);
    let (best, base, low, high) = (ray(c.optimal_usage_bps)?, ray(c.base_bps)?, ray(c.slope_1_bps)?, ray(c.slope_2_bps)?);
    if r.total_debt.is_zero() {
        return Ok(Rates { borrow_usage: U256::ZERO, supply_usage: U256::ZERO, borrow_rate: base, supply_rate: U256::ZERO });
    }
    let lent_and_free = r.available_liquidity.plus(r.total_debt)?;
    let borrow_usage = div(r.total_debt, lent_and_free)?;
    let supply_usage = div(r.total_debt, lent_and_free.plus(r.deficit)?)?;
    let borrow_rate = if borrow_usage > best {
        base.plus(low)?.plus(mul(high, div(borrow_usage.minus(best)?, RAY.minus(best)?)?)?)?
    } else {
        base.plus(div(mul(low, borrow_usage)?, best)?)?
    };
    let supply_rate = mul_div(mul(borrow_rate, supply_usage)?, BPS.minus(keeps)?, BPS, HalfUp)?;
    Ok(Rates { borrow_usage, supply_usage, borrow_rate, supply_rate })
}
