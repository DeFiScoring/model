//! Reads jobs, one on each line, and prints an answer for each.
#[path = "../tests/common/mod.rs"]
mod common;
use std::io::{BufRead, Write};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut out = std::io::BufWriter::new(std::io::stdout().lock());
    for line in std::io::stdin().lock().lines() {
        writeln!(out, "{}", dsi_replay::canonical::canonical(&common::run(&serde_json::from_str(&line?)?))?)?;
    }
    Ok(out.flush()?)
}
