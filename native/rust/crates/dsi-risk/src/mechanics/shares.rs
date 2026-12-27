//! Shares of a pool of assets: vaults and staking receipts.
use super::{need, positive};
use crate::{Error, Result, U256};
use dsi_finance::u256::{Direction, down, mul_div, up};
use serde::{Deserialize, Serialize};

/// A gain or a loss.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Change {
    /// More assets behind every share.
    Gain(U256),
    /// Fewer.
    Loss(U256),
}

/// A vault with virtual shares and one virtual asset. See the method `vault-shares`.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(try_from = "Stored")]
pub struct Vault {
    assets: U256,
    supply: U256,
    offset: u32,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Stored {
    assets: U256,
    supply: U256,
    #[serde(default)]
    offset: u32,
}
impl TryFrom<Stored> for Vault {
    type Error = Error;
    fn try_from(s: Stored) -> Result<Self> {
        Self::new(s.assets, s.supply, s.offset)
    }
}
/// One step of a vault.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
pub struct Step {
    /// Assets that moved.
    pub assets: U256,
    /// Shares that moved.
    pub shares: U256,
    /// The vault after it.
    pub next: Vault,
}
impl Vault {
    /// `offset` is the number of extra share decimals.
    ///
    /// # Errors
    /// When `offset` is above 18.
    pub fn new(assets: U256, supply: U256, offset: u32) -> Result<Self> {
        need(offset <= 18, "bad_offset")?;
        Ok(Self { assets, supply, offset })
    }
    /// Assets, shares and offset.
    #[must_use]
    pub const fn state(&self) -> (U256, U256, u32) {
        (self.assets, self.supply, self.offset)
    }
    fn shares(&self, assets: U256, direction: Direction) -> Result<U256> {
        mul_div(assets, self.supply.plus(U256::ten_to(self.offset)?)?, self.assets.plus(U256::ONE)?, direction)
    }
    fn assets(&self, shares: U256, direction: Direction) -> Result<U256> {
        mul_div(shares, self.assets.plus(U256::ONE)?, self.supply.plus(U256::ten_to(self.offset)?)?, direction)
    }
    fn enter(&self, assets: U256, shares: U256) -> Result<Step> {
        Ok(Step { assets, shares, next: Self { assets: self.assets.plus(assets)?, supply: self.supply.plus(shares)?, ..*self } })
    }
    fn leave(&self, assets: U256, shares: U256) -> Result<Step> {
        need(assets <= self.assets && shares <= self.supply, "more_than_vault_holds")?;
        Ok(Step { assets, shares, next: Self { assets: self.assets.minus(assets)?, supply: self.supply.minus(shares)?, ..*self } })
    }
    /// Shares for assets, rounded down.
    ///
    /// # Errors
    /// When a product does not fit.
    pub fn deposit(&self, assets: U256) -> Result<Step> {
        self.enter(assets, self.shares(assets, Direction::Floor)?)
    }
    /// Assets for shares, rounded up.
    ///
    /// # Errors
    /// When a product does not fit.
    pub fn mint(&self, shares: U256) -> Result<Step> {
        self.enter(self.assets(shares, Direction::Ceil)?, shares)
    }
    /// Shares that assets cost, rounded up.
    ///
    /// # Errors
    /// When the vault does not hold as much.
    pub fn withdraw(&self, assets: U256) -> Result<Step> {
        self.leave(assets, self.shares(assets, Direction::Ceil)?)
    }
    /// Assets that shares give, rounded down.
    ///
    /// # Errors
    /// When there are not as many shares.
    pub fn redeem(&self, shares: U256) -> Result<Step> {
        self.leave(self.assets(shares, Direction::Floor)?, shares)
    }
    /// A gain, a donation or a loss changes the assets behind every share.
    ///
    /// # Errors
    /// When the loss is larger than the assets.
    pub fn revalue(&self, change: Change) -> Result<Self> {
        let assets = match change {
            Change::Gain(x) => self.assets.plus(x)?,
            Change::Loss(x) => {
                need(x <= self.assets, "loss_above_assets")?;
                self.assets.minus(x)?
            }
        };
        Ok(Self { assets, ..*self })
    }
    /// What shares are worth now, rounded down.
    ///
    /// # Errors
    /// When a product does not fit.
    pub fn worth(&self, shares: U256) -> Result<U256> {
        self.assets(shares, Direction::Floor)
    }
}

/// A staking receipt. The wrapped token holds shares, and the plain one shows a
/// balance that moves with the rate. See the method `staking-shares`.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
pub struct Staking {
    ether: U256,
    shares: U256,
}
impl Staking {
    /// The pool after its last accepted report.
    ///
    /// # Errors
    /// When it is empty.
    pub fn new(ether: U256, shares: U256) -> Result<Self> {
        need(!ether.is_zero() && !shares.is_zero(), "empty_pool")?;
        Ok(Self { ether, shares })
    }
    /// Shares for an amount, rounded down.
    ///
    /// # Errors
    /// When a product does not fit.
    pub fn shares_for(&self, amount: U256) -> Result<U256> {
        down(amount, self.shares, self.ether)
    }
    /// The amount that shares stand for, rounded down.
    ///
    /// # Errors
    /// When a product does not fit.
    pub fn ether_for(&self, shares: U256) -> Result<U256> {
        down(shares, self.ether, self.shares)
    }
    /// The amount that shares stand for, rounded up.
    ///
    /// # Errors
    /// When a product does not fit.
    pub fn ether_for_up(&self, shares: U256) -> Result<U256> {
        up(shares, self.ether, self.shares)
    }
    /// Wrapped tokens for a balance.
    ///
    /// # Errors
    /// When the balance is zero.
    pub fn wrap(&self, balance: U256) -> Result<U256> {
        positive(&[balance])?;
        self.shares_for(balance)
    }
    /// The balance for wrapped tokens.
    ///
    /// # Errors
    /// When there are none.
    pub fn unwrap(&self, wrapped: U256) -> Result<U256> {
        positive(&[wrapped])?;
        self.ether_for(wrapped)
    }
    /// An accepted report of rewards or slashing. Shares do not change.
    ///
    /// # Errors
    /// When nothing would be left.
    pub fn report(&self, change: Change) -> Result<Self> {
        let ether = match change {
            Change::Gain(x) => self.ether.plus(x)?,
            Change::Loss(x) => {
                need(x < self.ether, "loss_above_pool")?;
                self.ether.minus(x)?
            }
        };
        Ok(Self { ether, ..*self })
    }
}
