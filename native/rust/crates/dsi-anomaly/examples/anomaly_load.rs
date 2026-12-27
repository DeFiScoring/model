//! `dsi-anomaly` with the peak memory at the end, for measurements.
//!
//! `cargo run --release --example anomaly_load -- bench --events 100000`
#[path = "../bin/terminal.rs"]
mod terminal;

fn main() -> std::process::ExitCode {
    let code = terminal::command();
    let status = std::fs::read_to_string("/proc/self/status").unwrap_or_default();
    eprintln!("{}", status.lines().find(|l| l.starts_with("VmHWM")).unwrap_or("peak memory: not known here"));
    code.into()
}
