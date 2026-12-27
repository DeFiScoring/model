//! The `dsi` command. It implements some commands itself and passes the others to the program of another language.
//! Every command of the JavaScript version is in `commands.v1.json`. One that is not ported yet is refused.
pub mod args;
mod compat;
mod contract;
mod ownership;
mod registry;
mod route;
mod serve;

use std::io::Write;
use std::path::{Path, PathBuf};

use dsi_contracts::error::{EXIT_OK, fail};
use dsi_contracts::state::Environment;
use dsi_contracts::{DsiError, Kind, Result};

pub use compat::{Files, compat};
pub use ownership::{check_files, owner_of, ownership_map};
pub use registry::{Command, Registry, similar};
pub use route::pass_on;

/// Where a command reads and writes.
pub struct Io<'a> {
    /// Standard input.
    pub input: &'a mut dyn std::io::BufRead,
    /// Standard output.
    pub out: &'a mut dyn Write,
    /// Standard error.
    pub err: &'a mut dyn Write,
}

impl Io<'_> {
    pub(crate) fn say(&mut self, text: &str) -> Result<()> {
        self.out.write_all(text.as_bytes()).and_then(|()| self.out.flush()).map_err(|_| DsiError::new(Kind::Unavailable, "output_closed"))
    }
    /// Nothing is left to do when the text of an error cannot be shown. The exit code still tells it.
    fn complain(&mut self, text: &str) {
        let _ = self.err.write_all(text.as_bytes());
    }
}

/// What a command takes from its surroundings. It is read once, in `main`.
pub struct Context {
    /// The working directory.
    pub dir: PathBuf,
    /// Milliseconds since 1970.
    pub now: i64,
    /// `DSI_WEBSITE_REPO`.
    pub website: Option<PathBuf>,
    /// The directory of the programs in other languages.
    pub programs: PathBuf,
    /// The variables that select the private directory.
    pub state: Environment,
    /// `DSI_AUTHORITY_HOST`: the file that connects the repair command to an authority. Only the operator who starts `dsi` can set it.
    pub authority_host: Option<std::ffi::OsString>,
    /// `PATH`.
    pub path: Option<std::ffi::OsString>,
}

impl Context {
    /// The top of the checkout of this repository that holds the working directory.
    pub(crate) fn root(&self) -> Result<&Path> {
        let found = self.dir.ancestors().find(|d| d.join("contracts/ownership.v1.json").is_file() && d.join(".git").exists());
        found.ok_or_else(|| DsiError::with(Kind::Usage, "repository_not_found", "run dsi inside a checkout of the model repository"))
    }
}

/// Runs one command and returns its exit code.
pub fn main(argv: &[String], context: &Context, io: &mut Io) -> u8 {
    match run(argv, context, io) {
        Ok(code) => code,
        Err(e) => {
            io.complain(&format!("{}: {e}\n", e.kind.name()));
            e.kind.exit()
        }
    }
}

fn run(argv: &[String], context: &Context, io: &mut Io) -> Result<u8> {
    let registry = Registry::load()?;
    let usage = Kind::Usage.exit();
    let Some((name, rest)) = argv.split_first() else {
        io.say(&registry.list())?;
        return Ok(usage);
    };
    let asked = match (name.as_str(), rest) {
        ("help" | "--help", []) => {
            io.say(&registry.list())?;
            return Ok(EXIT_OK);
        }
        // Only as the single argument. After other words it can belong to the command.
        (name, [flag]) if flag == "--help" && name != "help" => Some(name),
        ("help", [name, ..]) => Some(name.as_str()),
        _ => None,
    };
    let wanted = asked.unwrap_or(name);
    let Some(command) = registry.get(wanted) else {
        io.complain(&registry.unknown(wanted));
        return Ok(usage);
    };
    if asked.is_some() {
        io.say(&command.usage())?;
        return Ok(EXIT_OK);
    }
    if command.is_pending() {
        return Err(DsiError::with(Kind::Unavailable, "command_not_ported", format!("{} waits for issue #{}", command.name, command.issue)));
    }
    if command.program != "dsi" {
        return pass_on(command, rest, context, io);
    }
    match command.name.as_str() {
        "compat" => compat(rest, context, io, None),
        "contract" => contract::run(rest, context, io),
        "ownership" => ownership::run(rest, context, io),
        "serve" => serve::run(rest, io),
        _ => fail(Kind::Internal, "command_without_code"),
    }
}
