//! The verifier as its own small program, so that it can run as another user than the agents.
use dsi_contracts::Kind;
use std::io::{stdin, stdout};
use std::process::ExitCode;

fn main() -> ExitCode {
    let argv: Result<Vec<String>, _> = std::env::args_os().skip(1).map(std::ffi::OsString::into_string).collect();
    let (Ok(argv), Ok(dir)) = (argv, std::env::current_dir()) else {
        eprintln!("usage: surroundings_unreadable");
        return ExitCode::from(Kind::Usage.exit());
    };
    match dsi_review::command::run(&argv, &dir, &mut stdin().lock(), &mut stdout().lock()) {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("{}: {e}", e.kind.name());
            ExitCode::from(e.kind.exit())
        }
    }
}
