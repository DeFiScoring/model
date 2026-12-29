//! Hand-worked cases for the scenario that allows liquidators to sell at a loss.
#![allow(clippy::unwrap_used)] // Test literals are small exact fractions.
use dsi_replay::rational::Rat;
use dsi_risk::cascade::Oracle;
use dsi_risk::forced_selling::{Position, Scenario, forced_selling};
use dsi_risk::liquidity::Level;

#[test]
fn bids_are_consumed_once_and_sales_at_a_loss_do_not_create_collateral() {
    let given = Scenario {
        price: Rat::int(100),
        shock: Rat::zero(),
        oracle: Oracle::Frozen,
        positions: vec![Position {
            units: Rat::int(8),
            debt: Rat::int(1_000),
            threshold: Rat::new(4, 5).unwrap(),
            bonus: Rat::zero(),
            close_factor: Rat::new(1, 2).unwrap(),
        }],
        bids: vec![Level { price: Rat::int(60), size: Rat::int(4) }, Level { price: Rat::int(70), size: Rat::int(4) }],
        max_rounds: 3,
    };
    let settled = forced_selling(&given).unwrap();
    // The borrower sells 5, 2.5 and 0.5 units. Four sell at 70 and four at 60.
    assert_eq!((settled.status, settled.rounds), ("settled", 3));
    assert_eq!(settled.units_sold, Rat::int(8));
    assert!(settled.units_unsold.is_zero());
    assert_eq!(settled.proceeds, Rat::int(520));
    assert_eq!(settled.debt_repaid, Rat::int(800));
    assert_eq!(settled.debt_left, Rat::int(200));
    assert_eq!(settled.debt_without_collateral, Some(Rat::int(200)));

    let capped = forced_selling(&Scenario { max_rounds: 2, ..given.clone() }).unwrap();
    assert_eq!((capped.status, capped.rounds), ("not_converged", 2));
    assert_eq!(capped.units_sold, Rat::new(15, 2).unwrap());
    assert_eq!(capped.proceeds, Rat::int(490));
    assert_eq!(capped.debt_left, Rat::int(250));
    assert_eq!(capped.debt_without_collateral, None);

    let mut permuted = given;
    permuted.positions.push(Position {
        units: Rat::int(2),
        debt: Rat::int(100),
        threshold: Rat::new(1, 5).unwrap(),
        bonus: Rat::zero(),
        close_factor: Rat::one(),
    });
    permuted.bids[0].size = Rat::int(5);
    let two = forced_selling(&permuted).unwrap();
    assert_eq!((two.units_sold.clone(), two.debt_repaid.clone(), two.debt_left.clone()), (Rat::int(9), Rat::int(900), Rat::int(200)));
    permuted.bids.reverse();
    permuted.positions.reverse();
    assert_eq!(forced_selling(&permuted).unwrap(), two);
}

#[test]
fn exactly_depleted_bids_leave_no_live_price_even_when_no_debt_remains() {
    let given = Scenario {
        price: Rat::int(80),
        shock: Rat::zero(),
        oracle: Oracle::Live,
        positions: vec![Position { units: Rat::one(), debt: Rat::int(65), threshold: Rat::new(4, 5).unwrap(), bonus: Rat::zero(), close_factor: Rat::one() }],
        bids: vec![Level { price: Rat::int(70), size: Rat::new(13, 16).unwrap() }],
        max_rounds: 1,
    };
    let live = forced_selling(&given).unwrap();
    assert_eq!((live.status, live.rounds, live.last_price), ("book_exhausted", 1, None));
    assert!(live.debt_left.is_zero() && live.units_unsold.is_zero());
    assert_eq!(live.proceeds, Rat::new(455, 8).unwrap());

    let frozen = forced_selling(&Scenario { oracle: Oracle::Frozen, ..given }).unwrap();
    assert_eq!((frozen.status, frozen.rounds, frozen.last_price), ("settled", 1, Some(Rat::int(80))));
    assert_eq!(frozen.debt_without_collateral, Some(Rat::zero()));
}
