//! `anomalies` as a program, with the peak memory at the end. For measurements and by hand.
//!
//! `cargo run --release --example anomaly_load -- bench --events 100000`
use dsi_anomaly::command::{Host, Read, run};
use std::time::Instant;

struct Terminal(Instant);
impl Host for Terminal {
    fn out(&mut self, text: &str) {
        print!("{text}");
    }
    fn err(&mut self, text: &str) {
        eprint!("{text}");
    }
    fn read(&mut self, path: &str, max: u64) -> Read {
        match std::fs::metadata(path) {
            Ok(m) if m.len() > max => Read::TooLarge,
            _ => std::fs::read(path).map_or(Read::Unreadable, Read::Bytes),
        }
    }
    fn clock(&mut self) -> u64 {
        u64::try_from(self.0.elapsed().as_nanos()).unwrap_or(u64::MAX)
    }
}
fn main() {
    let argv: Vec<String> = std::env::args().skip(1).collect();
    let code = run(&argv, &mut Terminal(Instant::now())).map_or_else(
        |e| {
            eprintln!("{e} {}", e.detail.as_deref().unwrap_or_default());
            2
        },
        |()| 0,
    );
    let status = std::fs::read_to_string("/proc/self/status").unwrap_or_default();
    eprintln!("{}", status.lines().find(|l| l.starts_with("VmHWM")).unwrap_or("peak memory: not known here"));
    std::process::exit(code);
}
