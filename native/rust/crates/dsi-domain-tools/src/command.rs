//! The command line: `serve` for other programs, `methods` and `pin` for the operator.
use crate::calculate::Build;
use crate::catalog;
use crate::service::{Service, TOOL};
use dsi_authority::broker::tools_from;
use dsi_authority::ledger::Ledger;
use dsi_authority::store::{Authority, Dirs, system_clock};
use dsi_contracts::error::{DsiError, Kind, Result, fail};
use dsi_contracts::pretty;
use dsi_contracts::process::serve as serve_messages;
use dsi_isolation::options::Options;
use dsi_policy::trust::Trust;
use serde_json::json;
use sha2::{Digest, Sha256};
use std::fmt::Write as _;
use std::io::{BufRead, Read, Write};
use std::path::Path;

/// How to call it.
pub const USAGE: &str = "methods | pin | serve --state DIR --anchor DIR --policy FILE --tools FILE";
const SERVE: [&str; 4] = ["state", "anchor", "policy", "tools"];

/// The version and the digest of the program that runs. The authority compares them with its pin.
///
/// # Errors
/// When the program cannot read its own file.
pub fn build() -> Result<Build> {
    let unreadable = |_| DsiError::new(Kind::Unavailable, "own_program_unreadable");
    let mut file = std::fs::File::open("/proc/self/exe").map_err(unreadable)?;
    let (mut hash, mut part) = (Sha256::new(), vec![0; 1 << 16]);
    loop {
        let n = file.read(&mut part).map_err(unreadable)?;
        if n == 0 {
            break;
        }
        hash.update(&part[..n]);
    }
    let mut digest = String::new();
    for b in hash.finalize() {
        let _ = write!(digest, "{b:02x}");
    }
    Ok(Build { version: env!("CARGO_PKG_VERSION").to_owned(), digest })
}

/// Runs one command. Relative paths start at `dir`. `alone` says that nobody reads the output any more.
///
/// # Errors
/// The reason, with the kind that selects the exit code. It never holds the content of a file or a message.
pub fn run(argv: &[String], dir: &Path, input: &mut dyn BufRead, out: &mut dyn Write, alone: &dyn Fn() -> bool) -> Result<()> {
    let mut print = |text: String| out.write_all(text.as_bytes()).map_err(|_| DsiError::new(Kind::Unavailable, "stream_closed"));
    match argv {
        [c] if c == "methods" => print(pretty(&catalog::to_value()?)?),
        [c] if c == "pin" => {
            let b = build()?;
            print(pretty(&json!({ TOOL: { "version": b.version, "digest": b.digest } }))?)
        }
        [c, rest @ ..] if c == "serve" => {
            let o = Options::new(rest, &SERVE, &[], dir, USAGE)?;
            let trust = Trust::from_value(&o.json("policy")?)?;
            let tools = tools_from(&o.json("tools")?).ok_or_else(|| DsiError::new(Kind::Usage, "tools_malformed"))?;
            let a = Authority::open(&Dirs::new(o.path("state"), o.path("anchor")), system_clock())?;
            let ledger = Ledger::open(&a, trust)?;
            let clock = system_clock();
            let now = || clock().unwrap_or(i64::MIN);
            let service = Service::new(&ledger, tools, build()?, &now, alone);
            serve_messages(&mut &mut *input, &mut &mut *out, |m| service.answer(m))
        }
        _ => fail(Kind::Usage, "command_usage"),
    }
}
