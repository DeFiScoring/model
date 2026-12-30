//! Measures one-asset forced selling with 1x and 2x synthetic order books.
use dsi_replay::rational::Rat;
use dsi_risk::cascade::Oracle;
use dsi_risk::forced_selling::{Position, Scenario, forced_selling};
use dsi_risk::liquidity::Level;
use serde_json::json;
use std::hint::black_box;
use std::time::Instant;

fn scenario(rounds: u32, levels: u32) -> dsi_replay::Result<Scenario> {
    let opening_price = levels + 1;
    // The highest remaining bid decreases by one each round. The threshold
    // makes precisely the borrower at that price eligible to sell one unit.
    let threshold = Rat::new(2 * opening_price - 1, 2 * opening_price)?;
    let positions = (0..rounds)
        .map(|i| Position { units: Rat::one(), debt: Rat::int(opening_price - i), threshold: threshold.clone(), bonus: Rat::zero(), close_factor: Rat::one() })
        .collect();
    let bids = (0..levels).map(|i| Level { price: Rat::int(opening_price - i), size: Rat::one() }).collect();
    Ok(Scenario { price: Rat::int(opening_price), shock: Rat::zero(), oracle: Oracle::Live, positions, bids, max_rounds: rounds })
}

fn main() -> dsi_replay::Result<()> {
    for load in [1, 2] {
        let (rounds, levels) = (256 * load, 4_096 * load);
        let given = scenario(rounds, levels)?;
        let mut elapsed = Vec::new();
        for _ in 0..15 {
            let at = Instant::now();
            let answer = black_box(forced_selling(black_box(&given))?);
            elapsed.push(at.elapsed().as_micros());
            assert_eq!(answer.status, "settled");
            assert_eq!(answer.rounds, rounds);
            assert_eq!(answer.units_sold, Rat::int(rounds));
            assert!(answer.debt_left.is_zero());
        }
        elapsed.sort_unstable();
        println!("{}", json!({"rounds":rounds, "bid_levels":levels, "samples":elapsed.len(), "median_us":elapsed[7], "p95_us":elapsed[14]}));
    }
    Ok(())
}
