//! The operator command for emergencies, backups and the migration.
use dsi_contracts::Kind;
use std::io::Write;
use std::process::ExitCode;

fn main() -> ExitCode {
    let argv: Result<Vec<String>, _> = std::env::args_os().skip(1).map(std::ffi::OsString::into_string).collect();
    let (Ok(argv), Ok(dir)) = (argv, std::env::current_dir()) else {
        eprintln!("usage: surroundings_unreadable");
        return ExitCode::from(Kind::Usage.exit());
    };
    match dsi_recovery::command::run(&argv, &dir) {
        Ok((code, v)) => {
            let text = dsi_contracts::pretty(&v).unwrap_or_default();
            if std::io::stdout().write_all(text.as_bytes()).is_err() { ExitCode::from(Kind::Unavailable.exit()) } else { ExitCode::from(code) }
        }
        Err(e) => {
            eprintln!("{}: {e}", e.kind.name());
            ExitCode::from(e.kind.exit())
        }
    }
}
