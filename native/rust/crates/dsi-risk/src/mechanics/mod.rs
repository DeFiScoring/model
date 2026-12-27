//! What single protocols do, in the integers that their contracts use. Each
//! calculation is named in [`methods`], with its source and its limits.
pub mod amm;
pub mod bridge;
pub mod dependency;
pub mod deployment;
pub mod governance;
pub mod methods;
pub mod oracle;
pub mod portfolio;
pub mod range;
pub mod shares;
pub mod stable_pool;
pub mod stablecoin;
pub mod withdrawal;

pub(crate) use crate::need;
use crate::{Error, Result, U256};
use num_bigint::{BigInt, BigUint};

fn positive(xs: &[U256]) -> Result<()> {
    need(xs.iter().all(|x| !x.is_zero()), "positive_amount_required")
}
/// A number without a limit, as one that a contract could hold.
fn whole(x: &BigInt) -> Result<U256> {
    U256::narrow(&BigUint::try_from(x.clone()).map_err(|_| Error::refused("u256_underflow"))?)
}
