//! The operator command of the runner.
use std::io::Write;
use std::process::ExitCode;

fn main() -> ExitCode {
    let argv: Vec<String> = std::env::args().skip(1).collect();
    let (text, code) = match dsi_isolation::command::run(&argv) {
        Ok(report) => (dsi_contracts::pretty(&report).unwrap_or_default(), if report["clean"] == true { 0 } else { 1 }),
        Err(e) => {
            // The list of probes that failed is what an operator needs.
            let _ = writeln!(std::io::stderr(), "error: {} {}", e.code, e.detail);
            return ExitCode::from(e.kind.exit());
        }
    };
    if writeln!(std::io::stdout(), "{}", text.trim_end()).is_err() { ExitCode::from(70) } else { ExitCode::from(code) }
}
