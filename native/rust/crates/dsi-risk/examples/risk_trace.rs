//! Reads jobs `["kind", input]`, one on each line, and prints an answer for each.
#[path = "../tests/common/mod.rs"]
mod common;
use std::io::{BufRead, Write};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut out = std::io::BufWriter::new(std::io::stdout().lock());
    for line in std::io::stdin().lock().lines() {
        let (kind, input): (String, serde_json::Value) = serde_json::from_str(&line?)?;
        writeln!(out, "{}", common::line(&kind, &input))?;
    }
    Ok(out.flush()?)
}
