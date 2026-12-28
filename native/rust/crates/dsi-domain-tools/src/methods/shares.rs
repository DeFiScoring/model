//! Shares of vaults and staking pools: `dsi-risk`.
use super::{Context, Outcome, input, stated, whole};
use dsi_finance::u256::U256;
use dsi_replay::Result;
use dsi_risk::mechanics::shares::{self, Vault};
use dsi_risk::mechanics::withdrawal::FeeVault;
use serde::Deserialize;
use serde_json::{Value, json};

#[derive(Clone, Copy, Deserialize)]
#[serde(rename_all = "lowercase")]
enum Step {
    Deposit,
    Mint,
    Withdraw,
    Redeem,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Plain {
    vault: Vault,
    step: Step,
    amount: U256,
}
pub(crate) fn vault(_: &Context, v: &Value) -> Result<Outcome> {
    let q: Plain = input(v)?;
    stated(&v["vault"], &["offset"])?;
    whole(&match q.step {
        Step::Deposit => q.vault.deposit(q.amount)?,
        Step::Mint => q.vault.mint(q.amount)?,
        Step::Withdraw => q.vault.withdraw(q.amount)?,
        Step::Redeem => q.vault.redeem(q.amount)?,
    })
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct WithFees {
    vault: Vault,
    entry_fee_bps: U256,
    exit_fee_bps: U256,
    cash: U256,
    step: Step,
    amount: U256,
}
pub(crate) fn vault_with_fees(_: &Context, v: &Value) -> Result<Outcome> {
    let q: WithFees = input(v)?;
    stated(&v["vault"], &["offset"])?;
    let vault = FeeVault::new(q.vault, q.entry_fee_bps, q.exit_fee_bps, q.cash)?;
    whole(&match q.step {
        Step::Deposit => vault.deposit(q.amount)?,
        Step::Mint => vault.mint(q.amount)?,
        Step::Withdraw => vault.withdraw(q.amount)?,
        Step::Redeem => vault.redeem(q.amount)?,
    })
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Staked {
    pooled_ether: U256,
    total_shares: U256,
    amount: U256,
}
pub(crate) fn staking(_: &Context, v: &Value) -> Result<Outcome> {
    let q: Staked = input(v)?;
    let pool = shares::Staking::new(q.pooled_ether, q.total_shares)?;
    Ok(Outcome::Calculated(json!({
        "shares_for_ether": pool.shares_for(q.amount)?, "ether_for_shares": pool.ether_for(q.amount)?, "ether_for_shares_up": pool.ether_for_up(q.amount)?,
    })))
}
