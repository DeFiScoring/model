//! The operator command of the runner.
use std::io::Write;
use std::os::fd::AsFd;
use std::process::ExitCode;

fn main() -> ExitCode {
    let argv: Vec<String> = std::env::args().skip(1).collect();
    if argv.first().is_some_and(|a| a == "serve") {
        let (Ok(dir), out) = (std::env::current_dir(), std::io::stdout()) else { return ExitCode::from(70) };
        return match dsi_isolation::command::serve(&argv, &dir, &mut std::io::stdin().lock(), &mut out.lock(), out.as_fd()) {
            Ok(()) => ExitCode::SUCCESS,
            Err(e) => {
                let _ = writeln!(std::io::stderr(), "{}: {e}", e.kind.name());
                ExitCode::from(e.kind.exit())
            }
        };
    }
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
