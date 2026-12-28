//! Reads `dsi.finance-case/1` lines and writes one `dsi.finance-result/1` line for each, for the judge of #125.
//!
//! `oracle_answers < cases.jsonl > results.jsonl`
#[path = "../tests/oracle/mod.rs"]
mod oracle;

use std::io::{BufRead, BufWriter, Write};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut out = BufWriter::new(std::io::stdout().lock());
    for line in std::io::stdin().lock().lines() {
        let case = serde_json::from_str(&line?)?;
        writeln!(out, "{}", oracle::answer(&case).map_err(|e| e.code)?)?;
    }
    Ok(out.flush()?)
}
