//! The entry point of `dsi`.
use std::ffi::OsString;
use std::io::{stderr, stdin, stdout};
use std::path::PathBuf;
use std::process::ExitCode;
use std::time::{SystemTime, UNIX_EPOCH};

use dsi_cli::{Context, Io, main as run};
use dsi_contracts::Kind;
use dsi_contracts::state::Environment;

fn main() -> ExitCode {
    let argv: Result<Vec<String>, OsString> = std::env::args_os().skip(1).map(OsString::into_string).collect();
    let Ok(argv) = argv else {
        eprintln!("usage: argument_not_utf8");
        return ExitCode::from(Kind::Usage.exit());
    };
    let now = SystemTime::now().duration_since(UNIX_EPOCH).ok().and_then(|d| i64::try_from(d.as_millis()).ok());
    // An installed program is in PREFIX/bin, and the programs of other languages are in PREFIX/libexec/dsi.
    let programs = std::env::current_exe().ok().and_then(|p| Some(p.canonicalize().ok()?.parent()?.parent()?.join("libexec/dsi")));
    let (Ok(dir), Some(now), Some(programs)) = (std::env::current_dir(), now, programs) else {
        eprintln!("unavailable: surroundings_unreadable");
        return ExitCode::from(Kind::Unavailable.exit());
    };
    let website = std::env::var_os("DSI_WEBSITE_REPO").filter(|v| !v.is_empty()).map(PathBuf::from);
    let authority_host = std::env::var_os("DSI_AUTHORITY_HOST").filter(|v| !v.is_empty());
    let context = Context { dir, now, website, programs, state: Environment::current(), authority_host, path: std::env::var_os("PATH") };
    let mut io = Io { input: &mut stdin().lock(), out: &mut stdout().lock(), err: &mut stderr().lock() };
    ExitCode::from(run(&argv, &context, &mut io))
}
