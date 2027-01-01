//! Every calculation that a program may ask for. What is not listed here is refused, and the nearest method is no substitute.
use crate::methods::{Context, Outcome, chain, exposure, governance, lending, liquidity, observed, oracle, shares, stress};
use dsi_finance::aave_rates::RELEASES as AAVE_RATES;
use dsi_finance::release::{AAVE, AAVE_REPOSITORY};
use dsi_finance::seizure::RELEASES as SEIZURE;
use dsi_replay::{Error, Result};
use dsi_risk::mechanics::methods::catalog as mechanics;
use serde_json::{Value, json};

/// Which chain a question has to name.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Scope {
    /// None. The calculation is about values and not about one chain.
    AnyChain,
    /// One chain that `dsi-chain` knows.
    OneChain,
    /// One chain that runs EVM contracts.
    Evm,
}
/// Where the rule of a method is written down.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Rule {
    /// The releases in `dsi-finance`.
    Aave,
    /// The releases whose seizure was read.
    AaveSeizure,
    /// The releases whose rate curve was read.
    AaveRates,
    /// Sources of the lending engines.
    Lending(&'static str),
    /// An entry of the catalog of `dsi-risk`.
    Mechanics(&'static str),
    /// The recorded sources of each network.
    Networks,
    /// A definition of this repository.
    Own(&'static str),
}
type Run = fn(&Context, &Value) -> Result<Outcome>;

/// One calculation.
#[derive(Debug)]
pub struct Method {
    /// Its name.
    pub id: &'static str,
    /// Raised when the same input can give another result.
    pub version: &'static str,
    /// The question that it answers.
    pub measures: &'static str,
    /// Units of input and result.
    pub units: &'static str,
    /// Direction of rounding.
    pub rounding: &'static str,
    /// What has to be true for the result to mean anything.
    pub assumptions: &'static [&'static str],
    /// Where the rule was read.
    pub rule: Rule,
    /// Which chain the question names.
    pub scope: Scope,
    /// Whether an observation in a block that is not final gives no answer.
    pub needs_final: bool,
    /// Whether a part of the input may be chosen and not observed.
    pub assumptions_allowed: bool,
    /// Whether values are in a unit that the caller has to name.
    pub numeraire: bool,
    /// Largest input as canonical JSON.
    pub max_input_bytes: usize,
    /// The family of the independent reference calculation (#125), or none.
    pub independent_reference: Option<&'static str>,
    pub(crate) run: Run,
}

const MIB: usize = 1_048_576;
const RAW: &str = "whole token units, scales of 10^decimals, factors and rates of 1e18";
const EXACT: &str = "none, exact fractions";
/// The part that most methods share.
const BASE: Method = Method {
    id: "",
    version: "1",
    measures: "",
    units: "",
    rounding: EXACT,
    assumptions: &[],
    rule: Rule::Own(""),
    scope: Scope::AnyChain,
    needs_final: true,
    assumptions_allowed: true,
    numeraire: false,
    max_input_bytes: MIB,
    independent_reference: None,
    run: |_, _| Err(Error::usage("method_unknown")),
};
/// State of one lending contract.
const LENDING: Method = Method { scope: Scope::Evm, assumptions_allowed: false, units: RAW, ..BASE };
/// The chain itself. These methods work out what is final, so they take what is not.
const CHAIN: Method = Method { scope: Scope::OneChain, needs_final: false, assumptions_allowed: false, rule: Rule::Networks, max_input_bytes: 4 * MIB, ..BASE };
const VALUES: Method = Method { numeraire: true, units: "the stated unit of account", ..BASE };
pub(crate) const NO_ASSURANCE_WITHDRAWALS: &str = "the tool is not told which sources were withdrawn";

/// All of them, sorted by name.
pub const METHODS: [Method; 54] = [
    Method {
        id: "assurance.claim",
        version: "2",
        scope: Scope::OneChain,
        measures: "whether a review still covers the code that runs, why not, and what was not compared",
        units: "states with reasons",
        assumptions: &["only the given records are known", NO_ASSURANCE_WITHDRAWALS, "a review that applies does not make a contract safe"],
        rule: Rule::Own("dsi-assurance: evaluate, completeness"),
        needs_final: false,
        assumptions_allowed: false,
        run: governance::assurance_claim,
        ..BASE
    },
    Method {
        id: "assurance.gaps",
        measures: "which assurance evidence is missing, old or never verified",
        units: "states, days",
        assumptions: &["evidence on file does not mean that the protocol is safe"],
        rule: Rule::Own("dsi-assurance: checklist"),
        needs_final: false,
        assumptions_allowed: false,
        run: governance::assurance_gaps,
        ..BASE
    },
    Method {
        id: "bridge.reconcile",
        measures: "whether locked tokens cover the claims on them, message by message",
        units: "raw token units",
        rounding: "none",
        assumptions: &["one token and one pair of chains", "a lock-and-mint bridge"],
        rule: Rule::Mechanics("bridge-ledger"),
        assumptions_allowed: false,
        run: liquidity::bridge,
        ..BASE
    },
    Method {
        id: "chain.completeness",
        measures: "which positions of a range are held, missing, skipped or pruned",
        units: "positions",
        rounding: "none",
        assumptions: &["the headers are of one branch"],
        run: chain::history_completeness,
        ..CHAIN
    },
    Method {
        id: "chain.finality",
        measures: "how sure a block is under the rule of its own network",
        units: "positions, voting power",
        rounding: "none",
        assumptions: &["the marks came from a source that the caller trusts", "a depth is a policy of the caller and never final"],
        run: chain::finality,
        ..CHAIN
    },
    Method {
        id: "chain.providers",
        measures: "whether independent providers describe the same chain",
        units: "positions, hashes",
        rounding: "none",
        assumptions: &["an undeclared upstream counts as one common group", "nothing is decided by majority"],
        run: chain::providers,
        ..CHAIN
    },
    Method {
        id: "chain.replay",
        measures: "balances from an event tape, with reorganizations, late data and finality",
        units: "raw token units, positions",
        rounding: "none",
        assumptions: &["the trusted start is right", "each log set states how many entries it has"],
        run: chain::replay,
        ..CHAIN
    },
    Method {
        id: "exposure.borrow_capacity",
        measures: "units of an asset that can still be borrowed",
        units: "raw token units with stated decimals, prices in the stated unit of account",
        rounding: "down to a raw unit",
        assumptions: &["every collateral counts with its stated factor", "no caps, no isolation mode"],
        rule: Rule::Mechanics("portfolio-ratios"),
        run: exposure::borrow_capacity,
        ..VALUES
    },
    Method {
        id: "exposure.common_oracle",
        measures: "value that fails together when one price source fails",
        assumptions: &["a source without a known upstream may still share one"],
        rule: Rule::Own("dsi-risk: oracle.common_source"),
        run: exposure::common_oracle,
        ..VALUES
    },
    Method {
        id: "exposure.concentration",
        measures: "sum of squared shares, as a range when a part belongs to nobody known",
        assumptions: &["values are not negative"],
        rule: Rule::Own("dsi-risk: concentration.herfindahl"),
        independent_reference: Some("measure.exposure"),
        run: exposure::concentration,
        ..VALUES
    },
    Method {
        id: "exposure.dependency",
        measures: "value that rests on each bridge, custodian, price source and governance",
        assumptions: &["only the stated links are known"],
        rule: Rule::Mechanics("dependency-exposure"),
        run: exposure::dependency,
        ..VALUES
    },
    Method {
        id: "exposure.factor_loss",
        measures: "losses when several positions fall for one reason",
        assumptions: &["dependence is stated by the factors and not estimated", "a hedge gives no gain", "no position loses more than its value"],
        rule: Rule::Own("dsi-risk: mechanics::portfolio::factor_loss"),
        run: exposure::factor_loss,
        ..VALUES
    },
    Method {
        id: "exposure.leverage",
        measures: "loan-to-value, leverage, equity, and the leverage that repeated borrowing approaches",
        assumptions: &["values are given", "repeated borrowing has no fee and does not move a price"],
        rule: Rule::Own("dsi-risk: leverage"),
        independent_reference: Some("measure.leverage"),
        run: exposure::leverage,
        ..VALUES
    },
    Method {
        id: "exposure.liquidation_price",
        measures: "the price of the first asset at which the health factor is one",
        units: "raw token units with stated decimals, basis points, prices in the stated unit of account",
        assumptions: &["every other price and the debt stay as they are", "no contract rounding, so the last unit can differ"],
        rule: Rule::Own("dsi-risk: liquidation-price"),
        independent_reference: Some("measure.liquidation_price"),
        run: exposure::liquidation_price,
        ..VALUES
    },
    Method {
        id: "exposure.loan_to_value",
        measures: "debt over collateral",
        units: "raw token units with stated decimals, prices in the stated unit of account",
        assumptions: &["prices are of the same moment"],
        rule: Rule::Mechanics("portfolio-ratios"),
        run: exposure::loan_to_value,
        ..VALUES
    },
    Method {
        id: "exposure.look_through",
        measures: "what wrapped assets finally rest on, each unit counted once",
        assumptions: &["a reserve that is not marked cannot be recognised", "what no share explains stays unresolved"],
        rule: Rule::Own("dsi-risk: collateral.shared"),
        independent_reference: Some("measure.exposure"),
        run: exposure::look_through,
        ..VALUES
    },
    Method {
        id: "exposure.positions",
        measures: "which positions of one owner on Compound III and Morpho Blue can be liquidated, also when some values were not read",
        units: "raw units of the contracts, seconds, health factors as exact fractions",
        rounding: "as the contracts",
        assumptions: &["every value is from the one stated block", "markets are liquidated one by one, so nothing is pooled", "an unread value is never zero"],
        rule: Rule::Lending("comet and morpho"),
        run: observed::positions,
        ..LENDING
    },
    Method {
        id: "exposure.recursive_borrowing",
        measures: "a position that is built by borrowing against the last purchase, round by round",
        assumptions: &["prices stay as they are", "no interest, caps or gas", "the same part is lost in each conversion"],
        rule: Rule::Own("dsi-risk: recursive-borrowing"),
        run: exposure::recursive_borrowing,
        ..VALUES
    },
    Method {
        id: "exposure.reuse",
        measures: "how often one unit of backing is claimed",
        assumptions: &["all claims on a pool are listed"],
        rule: Rule::Own("dsi-risk: collateral.reuse"),
        run: exposure::reuse,
        ..VALUES
    },
    Method {
        id: "governance.exit_window",
        measures: "whether users can leave before a change takes effect",
        units: "seconds",
        rounding: "none",
        assumptions: &["every way to change the contract is listed"],
        rule: Rule::Mechanics("upgrade-window"),
        run: governance::exit_window,
        ..BASE
    },
    Method {
        id: "governance.timelock",
        measures: "stage of a scheduled operation at the moment of the question",
        units: "seconds",
        rounding: "the moment of the question is cut to a whole second",
        assumptions: &["the minimum delay is the one in force when it was scheduled"],
        rule: Rule::Mechanics("upgrade-window"),
        run: governance::timelock,
        ..BASE
    },
    Method {
        id: "lending.aave.accounts",
        measures: "health, limits and eligibility for liquidation of Aave V3 accounts",
        units: "scaled balances, indices of 1e27, prices with the stated decimals, basis points",
        rounding: "by release, as the contract; exact fractions are given beside it",
        assumptions: &["the contract runs the stated release", "no efficiency or isolation mode", "all legs are of one block"],
        rule: Rule::Aave,
        independent_reference: Some("aave.account"),
        run: lending::aave_accounts,
        ..LENDING
    },
    Method {
        id: "lending.aave.interest",
        measures: "factors of simple and compound interest over some seconds",
        units: "annual rate and factors of 1e27, seconds",
        rounding: "products half up, divisions down, and three terms of the series",
        assumptions: &["the rate does not change in between"],
        rule: Rule::Aave,
        run: lending::aave_interest,
        ..LENDING
    },
    Method {
        id: "lending.aave.rates",
        version: "2",
        measures: "usage, borrow rate and supply rate of a reserve",
        units: "raw token units, curve in basis points, usages and annual rates of 1e27",
        rounding: "half up in every step",
        assumptions: &["the reserve uses the published curve of the stated release", "a v3.3 reserve has virtual accounting, which GHO had not"],
        rule: Rule::AaveRates,
        run: lending::aave_rates,
        ..LENDING
    },
    Method {
        id: "lending.aave.seizure",
        version: "2",
        measures: "what one liquidation call repays and seizes, or why it reverts",
        units: "raw token units, prices with the stated decimals, basis points, health factor of 1e18",
        rounding: "release-specific; v3.7 gross and pre-bonus collateral down, capped debt and protocol fee up",
        assumptions: &[
            "the contract runs the stated release",
            "health factor and whole debt are what the contract reports",
            "no efficiency or isolation mode",
            "v3.7 uses an eight-decimal base currency and amounts before share transfers and debt write-offs",
        ],
        rule: Rule::AaveSeizure,
        independent_reference: Some("aave.seizure"),
        run: lending::aave_seizure,
        ..LENDING
    },
    Method {
        id: "lending.comet.account",
        measures: "debt, limits, eligibility and absorption of a Compound III account",
        rounding: "down; a new principal goes up",
        assumptions: &["the market runs the release that was read", "only entered assets are listed"],
        rule: Rule::Lending("comet"),
        independent_reference: Some("comet.account"),
        run: lending::comet_account,
        ..LENDING
    },
    Method {
        id: "lending.comet.accrue",
        measures: "indexes of a Compound III market after some seconds",
        rounding: "down",
        assumptions: &["no other change in between"],
        rule: Rule::Lending("comet"),
        independent_reference: Some("comet.accrue"),
        run: lending::comet_accrue,
        ..LENDING
    },
    Method {
        id: "lending.comet.first_safe_price",
        measures: "lowest collateral price at which a Compound III account with one asset is safe",
        rounding: "to the unit, by search",
        assumptions: &["one collateral asset", "the price of the base asset stays"],
        rule: Rule::Lending("comet"),
        independent_reference: Some("comet.first_safe_price"),
        run: lending::comet_first_safe_price,
        ..LENDING
    },
    Method {
        id: "lending.comet.quote",
        measures: "collateral that a Compound III market sells for an amount of base",
        rounding: "down",
        assumptions: &["the market has the collateral"],
        rule: Rule::Lending("comet"),
        independent_reference: Some("comet.quote"),
        run: lending::comet_quote,
        ..LENDING
    },
    Method {
        id: "lending.comet.rates",
        measures: "utilization of a Compound III market and its two rates",
        units: "raw token units, indexes of 1e15, utilization and rates for one second of 1e18",
        rounding: "down",
        assumptions: &["the indexes are of the moment of the question"],
        rule: Rule::Lending("comet"),
        run: lending::comet_rates,
        ..LENDING
    },
    Method {
        id: "lending.morpho.liquidate",
        measures: "what a liquidation of a Morpho Blue position repays and leaves, and its bad debt",
        rounding: "for the protocol, as the contract",
        assumptions: &["the rate is the one that the rate model gives", "the liquidator names the collateral to seize"],
        rule: Rule::Lending("morpho"),
        independent_reference: Some("morpho.liquidate"),
        run: lending::morpho_liquidate,
        ..LENDING
    },
    Method {
        id: "lending.morpho.oracle_price",
        measures: "price that the usual oracle of a Morpho Blue market gives",
        units: "feed answers with stated decimals; the price has 36 decimals, plus those of the loan token, minus those of the collateral",
        rounding: "down",
        assumptions: &["the market uses this oracle"],
        rule: Rule::Lending("morpho_oracle"),
        independent_reference: Some("morpho.oracle_price"),
        run: lending::morpho_oracle_price,
        ..LENDING
    },
    Method {
        id: "lending.morpho.position",
        measures: "debt, limit, headroom and lowest safe price of a Morpho Blue position",
        rounding: "debt up, limit down",
        assumptions: &["the rate is the one that the rate model gives"],
        rule: Rule::Lending("morpho"),
        independent_reference: Some("morpho.position"),
        run: lending::morpho_position,
        ..LENDING
    },
    Method {
        id: "liquidity.against_holding",
        measures: "what a provider has now against having kept the first amounts",
        units: "raw token units, price in raw units of b for one of a",
        assumptions: &["one price for both sides", "fees that were not collected are not in it"],
        rule: Rule::Mechanics("amm-constant-product"),
        run: liquidity::against_holding,
        ..BASE
    },
    Method {
        id: "liquidity.constant_product",
        measures: "output and slippage of a swap in a constant-product pool with a fee of 0.3%",
        units: "raw token units, parts per million",
        rounding: "output down",
        assumptions: &["no transfer fee", "no other swap in between"],
        rule: Rule::Mechanics("amm-constant-product"),
        run: liquidity::constant_product,
        ..BASE
    },
    Method {
        id: "liquidity.depth",
        measures: "what recorded bids at or above a lowest price pay for a quantity, and what finds no bid",
        assumptions: &["the bids are still there", "each bid is used once"],
        rule: Rule::Own("dsi-risk: liquidity.depth"),
        run: liquidity::depth,
        ..VALUES
    },
    Method {
        id: "liquidity.exact_output",
        measures: "what a pool of two tokens asks for an exact amount out",
        units: "raw token units",
        rounding: "down, and then plus one",
        assumptions: &["fee of 0.3 percent, kept in the pool", "no transfer fee and no rebase"],
        rule: Rule::Mechanics("amm-constant-product"),
        run: liquidity::exact_output,
        ..BASE
    },
    Method {
        id: "liquidity.pool_shares",
        measures: "shares and tokens of one deposit into a pool of two tokens, or one withdrawal",
        units: "raw token units and raw shares",
        rounding: "down",
        assumptions: &["no protocol fee is due", "no transfer fee and no rebase"],
        rule: Rule::Mechanics("amm-constant-product"),
        run: liquidity::pool_shares,
        ..BASE
    },
    Method {
        id: "liquidity.range_position",
        measures: "the tokens of one position in a price range",
        units: "raw token units, square root of the price with 96 binary places",
        rounding: "down, as on leaving",
        assumptions: &["one position", "fees that were not collected are not included"],
        rule: Rule::Mechanics("range-position"),
        run: liquidity::range_position,
        ..BASE
    },
    Method {
        id: "liquidity.reserve_value",
        measures: "the reserves of a constant-product pool at outside prices, as they are and as no swap can raise them",
        units: "raw token units times raw price units of one common scale",
        rounding: "the square root down",
        assumptions: &["both prices have the same scale for one raw unit"],
        rule: Rule::Mechanics("amm-constant-product"),
        run: liquidity::reserve_value,
        ..BASE
    },
    Method {
        id: "liquidity.stable_swap",
        measures: "a swap in a pool for coins that should trade near one another",
        units: "raw token units, rates of 10^(36 - decimals), amplification times 100, fees of 1e10",
        rounding: "as the source: each step down, and one unit held back",
        assumptions: &["fixed rates", "fixed amplification", "no transfer fee"],
        rule: Rule::Mechanics("stable-pool"),
        run: liquidity::stable_swap,
        ..BASE
    },
    Method {
        id: "liquidity.withdrawal_queue",
        measures: "which withdrawal requests a budget pays, in order",
        units: "wei and raw shares, share rate of 1e27, seconds",
        rounding: "down",
        assumptions: &["first come, first served"],
        rule: Rule::Mechanics("withdrawal-queue"),
        run: liquidity::withdrawal_queue,
        ..BASE
    },
    Method {
        id: "oracle.composed",
        measures: "a price made of several feeds, as old as its oldest feed",
        units: "raw price with stated decimals, seconds",
        rounding: "down",
        assumptions: &["feeds with one upstream are one dependency"],
        rule: Rule::Mechanics("oracle-reading"),
        assumptions_allowed: false,
        run: oracle::composed,
        ..BASE
    },
    Method {
        id: "oracle.deviation",
        measures: "how far apart feeds of one price are at the moment of the question, and whether they confirm each other",
        units: "prices without decimals, spread as a part of the lowest price, seconds",
        assumptions: &["all feeds quote the same pair", "feeds with one upstream do not confirm each other", "it does not say which feed is right"],
        rule: Rule::Own("dsi-risk: oracle.deviation"),
        assumptions_allowed: false,
        run: oracle::deviation,
        ..BASE
    },
    Method {
        id: "oracle.reading",
        measures: "what a contract gets from a feed at the moment of the question, and its age",
        units: "raw price with the decimals of the feed, seconds",
        rounding: "the moment of the question is cut to a whole second",
        assumptions: &["a round is known from its own time on"],
        rule: Rule::Mechanics("oracle-reading"),
        assumptions_allowed: false,
        run: oracle::reading,
        ..BASE
    },
    Method {
        id: "shares.staking",
        measures: "shares of a staking pool for an amount, and its ether for as many shares",
        units: "wei and raw shares",
        rounding: "down, and one form up",
        assumptions: &["the rate is that of the last accepted report", "a loss that is not reported yet is not in it"],
        rule: Rule::Mechanics("staking-shares"),
        run: shares::staking,
        ..BASE
    },
    Method {
        id: "shares.vault",
        measures: "assets and shares of one step in a vault without a fee",
        units: "raw asset units and raw shares",
        rounding: "against the caller: deposit and redeem down, mint and withdraw up",
        assumptions: &["the vault reports its assets correctly", "no fee"],
        rule: Rule::Mechanics("vault-shares"),
        run: shares::vault,
        ..BASE
    },
    Method {
        id: "shares.vault_with_fees",
        measures: "the same with fees on entry and exit, and a limit on what can be paid today",
        units: "raw asset units, raw shares, fees in basis points",
        rounding: "fee up, and the rest against the caller",
        assumptions: &["the fees leave the vault", "a real vault can calculate its fee in another way"],
        rule: Rule::Mechanics("vault-fees"),
        run: shares::vault_with_fees,
        ..BASE
    },
    Method {
        id: "stress.clearing",
        measures: "who cannot pay after a loss, and which defaults others caused",
        assumptions: &["no default costs", "creditors share in proportion to what they are owed", "one clearing date"],
        rule: Rule::Own("dsi-risk: counterparty.clearing"),
        run: stress::clearing,
        ..VALUES
    },
    Method {
        id: "stress.forced_selling",
        measures: "a cascade in one asset in which liquidators sell at any price",
        assumptions: &["liquidators also sell at a loss", "bids are used once and never refilled", "no probability"],
        rule: Rule::Own("dsi-risk: forced-selling"),
        independent_reference: Some("stress.cascade"),
        run: stress::forced_selling,
        ..VALUES
    },
    Method {
        id: "stress.liquidation_cascade",
        measures: "debt repaid and debt left when prices fall and liquidators sell into recorded bids",
        assumptions: &["liquidators sell only at break-even or better", "bids are used once and never refilled", "no probability"],
        rule: Rule::Own("dsi-risk: leverage.cascade"),
        independent_reference: Some("stress.break_even_cascade"),
        run: stress::liquidation_cascade,
        ..VALUES
    },
    Method {
        id: "stress.peg_module",
        measures: "a swap in a module that keeps a stablecoin at one",
        units: "raw reserve units, stablecoin with 18 decimals, fees of 1e18",
        rounding: "fee down",
        assumptions: &["the module holds the stated reserve"],
        rule: Rule::Mechanics("peg-module"),
        run: stress::peg_module,
        ..BASE
    },
    Method {
        id: "stress.redemption_run",
        measures: "coins paid and backing left when holders redeem at par",
        assumptions: &["first come, first served", "liquid reserves go first", "no new reserves"],
        rule: Rule::Mechanics("stablecoin-backing"),
        run: stress::redemption_run,
        ..VALUES
    },
    Method {
        id: "stress.stablecoin_backing",
        measures: "reserves over liabilities, as a range when a reserve is not verified",
        assumptions: &["an unverified reserve is worth between nothing and its claim"],
        rule: Rule::Mechanics("stablecoin-backing"),
        run: stress::stablecoin_backing,
        ..VALUES
    },
];

/// The method with this name.
///
/// # Errors
/// `method_unknown`.
pub fn find(id: &str) -> Result<&'static Method> {
    METHODS.binary_search_by(|m| m.id.cmp(id)).ok().and_then(|i| METHODS.get(i)).ok_or(Error::usage("method_unknown"))
}

fn file(repository: &str, commit: &str, path: &str, read_on: &str) -> Value {
    json!({ "repository": repository, "commit": commit, "path": path, "read_on": read_on })
}
fn comet() -> Vec<Value> {
    let at = |path| file("https://github.com/compound-finance/comet", "f766f51583c23acc33b2a7824654ef2029a96804", path, "2026-12-25");
    vec![at("CometWithExtendedAssetList.sol"), at("CometCore.sol")]
}
fn morpho() -> Value {
    json!({
        "registry": "https://registry.npmjs.org", "name": "@morpho-org/morpho-blue", "version": "1.0.0",
        "tarball_sha256": "876c5022282b50d66aa263d9341944ef04078a907190bdf75fd3a45260d57f06", "read_on": "2026-12-25",
    })
}
impl Method {
    /// Where the rule was read, with the exact revision.
    ///
    /// # Errors
    /// When a catalog of the engines is damaged or has lost an entry.
    pub fn sources(&self) -> Result<Vec<Value>> {
        Ok(match self.rule {
            Rule::Aave | Rule::AaveSeizure | Rule::AaveRates => {
                let allowed = if self.rule == Rule::AaveRates { AAVE_RATES.as_slice() } else { SEIZURE.as_slice() };
                let read = AAVE.iter().filter(|r| self.rule == Rule::Aave || allowed.contains(&r.id));
                read.map(|r| json!({ "release": r.id, "repository": AAVE_REPOSITORY, "commit": r.commit, "tag": r.tag })).collect()
            }
            Rule::Lending("comet") => comet(),
            Rule::Lending("morpho") => vec![morpho()],
            Rule::Lending("comet and morpho") => comet().into_iter().chain([morpho()]).collect(),
            Rule::Lending(_) => vec![file(
                "https://github.com/morpho-org/morpho-blue-oracles",
                "faf932e42ede1d466226be9539f20ecc5b273e33",
                "MorphoChainlinkOracleV2.sol",
                "2026-12-26",
            )],
            Rule::Mechanics(id) => {
                let all = mechanics()?;
                let m = all.methods.get(id).ok_or(Error::drift("method_source_missing"))?;
                m.source.iter().map(|s| serde_json::to_value(s).map_err(|_| Error::drift("method_source_missing"))).collect::<Result<_>>()?
            }
            Rule::Networks => {
                let of = |n: &dsi_chain::profiles::Profile| -> Vec<Value> {
                    n.sources.iter().map(|s| json!({ "network": n.id, "source": file(s.repository, s.commit, s.path, s.read_on) })).collect()
                };
                dsi_chain::profiles::NETWORKS.iter().flat_map(of).collect()
            }
            Rule::Own(name) => vec![json!({ "definition": name })],
        })
    }
    /// The entry for a reader in another language.
    ///
    /// # Errors
    /// As [`Method::sources`].
    pub fn to_value(&self) -> Result<Value> {
        let scope = match self.scope {
            Scope::AnyChain => "none",
            Scope::OneChain => "one_chain",
            Scope::Evm => "one_evm_chain",
        };
        Ok(json!({
            "id": self.id, "version": self.version, "measures": self.measures, "units": self.units, "rounding": self.rounding, "assumptions": self.assumptions,
            "sources": self.sources()?, "scope": scope, "needs_final_evidence": self.needs_final, "assumptions_allowed": self.assumptions_allowed,
            "numeraire": self.numeraire, "max_input_bytes": self.max_input_bytes, "independent_reference": self.independent_reference,
        }))
    }
}
/// The whole catalog. Also what a caller must not ask for, and why.
///
/// # Errors
/// As [`Method::sources`].
pub fn to_value() -> Result<Value> {
    let methods = METHODS.iter().map(Method::to_value).collect::<Result<Vec<_>>>()?;
    let networks: Vec<Value> = dsi_chain::profiles::NETWORKS
        .iter()
        .map(|n| json!({ "id": n.id, "name": n.name, "admission": dsi_chain::profiles::DSI_ADMISSION, "product_decision": n.product_admission.decision }))
        .collect();
    Ok(json!({ "schema": "dsi.domain-methods/1", "methods": methods, "unsupported": mechanics()?.unsupported, "networks": networks }))
}
