//! The contract releases that this crate has read, and the rounding of each.
//!
//! "Aave V3" has no single rounding. It changed by release, and near the
//! liquidation limit the change can turn the verdict around. A snapshot has to
//! name the release that it came from. The rules were read from tagged source
//! and written again from their arithmetic. No contract code is copied.
//!
//! | Release | Balance x index | Debt value | Threshold | Division for the health factor |
//! |---|---|---|---|---|
//! | 3.3, 3.4 | half up | down | average, cut | half up |
//! | 3.5 to 3.7 | collateral down, debt up | up | sum, not cut | half up in basis points, then down |
//!
//! From 3.6, enabled collateral with a threshold of zero counts in the total,
//! which changes the loan-to-value ratio and not the health factor. From 3.4
//! compound interest is a Taylor series and not a binomial one.
use crate::interest::Compounding;
use crate::u256::Direction::{self, Ceil, Floor, HalfUp};
use dsi_replay::{Error, Result};

/// The rounding rules of one Aave V3 release.
#[derive(Debug, PartialEq, Eq)]
pub struct Aave {
    /// Name in snapshots.
    pub id: &'static str,
    /// Collateral balance times index.
    pub collateral_index: Direction,
    /// Debt balance times index.
    pub debt_index: Direction,
    /// Debt units times price.
    pub debt_value: Direction,
    /// Whether the average threshold is cut to whole basis points before it is used.
    pub truncated_threshold: bool,
    /// Collateral times loan-to-value.
    pub borrow_power: Direction,
    /// Whether each scaled change rounds for the protocol, and not half up.
    pub directed_changes: bool,
    /// Whether collateral with a threshold of zero counts.
    pub zero_threshold_counts: bool,
    /// Compound interest.
    pub compounding: Compounding,
    /// Source tag.
    pub tag: &'static str,
    /// Source commit.
    pub commit: &'static str,
}

/// Repository of all sources in [`AAVE`], read on 2026-12-24.
pub const AAVE_REPOSITORY: &str = "https://github.com/aave-dao/aave-v3-origin";

const fn half_up(id: &'static str, compounding: Compounding, tag: &'static str, commit: &'static str) -> Aave {
    Aave {
        id,
        collateral_index: HalfUp,
        debt_index: HalfUp,
        debt_value: Floor,
        truncated_threshold: true,
        borrow_power: HalfUp,
        directed_changes: false,
        zero_threshold_counts: false,
        compounding,
        tag,
        commit,
    }
}
const fn directed(id: &'static str, zero_threshold_counts: bool, tag: &'static str, commit: &'static str) -> Aave {
    Aave {
        id,
        collateral_index: Floor,
        debt_index: Ceil,
        debt_value: Ceil,
        truncated_threshold: false,
        borrow_power: Floor,
        directed_changes: true,
        zero_threshold_counts,
        compounding: Compounding::Taylor3,
        tag,
        commit,
    }
}

/// Every supported Aave release.
pub const AAVE: [Aave; 5] = [
    half_up("aave-v3.3", Compounding::Binomial3, "v3.3.0", "5431379f8beb4d7128c84a81ced3917d856efa84"),
    half_up("aave-v3.4", Compounding::Taylor3, "v3.4.0", "d7a64127dbecb944a73670fbe6fba136329d9e15"),
    directed("aave-v3.5", false, "v3.5.0", "6138e1fda45884b6547d094a1ddeef43dcab4977"),
    directed("aave-v3.6", true, "v3.6.0", "5a230ec82fcb10afc7fe7cffa8978752fb17aa2b"),
    directed("aave-v3.7", true, "v3.7.0", "cff15de6d1271b0c800fc001f4aea4c263e8a597"),
];

/// The rules of one Aave release.
///
/// # Errors
/// When the release was not read. "Close enough" is not an answer.
pub fn aave(id: &str) -> Result<&'static Aave> {
    AAVE.iter().find(|p| p.id == id).ok_or_else(|| Error::usage("unsupported_rounding_profile").with(id))
}

/// The method for a release, or the reason why there is none.
///
/// # Errors
/// The reason as text: `source_not_read`, `not_compared_with_the_release_read` or `unknown_release`.
pub fn method_for(release: &str) -> std::result::Result<&'static str, &'static str> {
    match release {
        "compound-v3@extended-asset-list" => Ok(crate::comet::METHOD),
        "morpho-blue@1.0.0" => Ok(crate::morpho::METHOD),
        "compound-v3@asset-list-of-15" => Err("not_compared_with_the_release_read"),
        "aave-v2" | "aave-v4" | "compound-v2" => Err("source_not_read"),
        id if aave(id).is_ok() => Ok("reconstruct"),
        _ => Err("unknown_release"),
    }
}
