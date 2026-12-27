//! `dsi-isolation probe`: qualifies this host and prints every probe, for a reviewer who repeats the run.
//! `dsi-isolation serve`: runs jobs for other programs, see [`crate::service`].
use crate::host::Facts;
use crate::image::programs_with;
use crate::options::Options;
use crate::runner::{Disposable, Runner, Setup, system_clock};
use crate::service::Service;
use dsi_authority::broker::tools_from;
use dsi_authority::ledger::Ledger;
use dsi_authority::store::{Authority, Dirs, system_clock as authority_clock};
use dsi_contracts::error::{DsiError, Kind, Result};
use dsi_policy::paths::check_relative_path;
use dsi_policy::trust::Trust;
use rustix::event::{PollFd, PollFlags, Timespec, poll};
use serde_json::{Value, json};
use std::io::{BufRead, Write};
use std::os::fd::BorrowedFd;
use std::path::Path;

/// One line about the command.
pub const SUMMARY: &str = "Probe the disposable Linux runner on this host";
const USAGE: &str = "probe --runner DIR --disposable-vm NAME --revision SHA --checkout DIR [--program /usr/bin/NAME[=FILE]...]";

/// Runs `probe`. The report names the kernel, the image and the revision, and no host.
pub fn run(argv: &[String]) -> Result<Value> {
    let usage = || dsi_contracts::error::DsiError::with(dsi_contracts::error::Kind::Usage, "command_usage", USAGE);
    let args: Vec<&str> = argv.iter().map(String::as_str).collect();
    let ["probe", "--runner", dir, "--disposable-vm", by, "--revision", revision, "--checkout", checkout, more @ ..] = args.as_slice() else {
        return Err(usage());
    };
    let added = more.chunks(2).map(|p| if let ["--program", v] = p { Ok(*v) } else { Err(usage()) }).collect::<Result<Vec<_>>>()?;
    crate::revision::check(Path::new(checkout), revision)?;
    let setup = Setup {
        state_dir: Path::new(dir),
        disposable: Disposable { attested_by: (*by).to_owned(), vm_is_disposable: true },
        image_digest: None,
        programs: programs_with(&added)?,
        facts: Facts::read(),
        now: system_clock(),
    };
    let r = Runner::prepare(setup)?;
    let clean = r.leftovers()? == crate::runner::Leftovers::default();
    Ok(
        json!({ "revision": revision, "clean": clean, "qualification": r.qualification(), "note": "The runner tested itself. That is not an independent qualification." }),
    )
}

const SERVE: &str = "serve --state DIR --anchor DIR --policy FILE --tools FILE --repo DIR --runner DIR --disposable-vm NAME [--program /usr/bin/NAME[=FILE]...] [--leave-out FOLDER...]";
const SERVE_OPTIONS: [&str; 7] = ["state", "anchor", "policy", "tools", "repo", "runner", "disposable-vm"];

/// True when the reader of this pipe or socket is gone. A file never says so.
fn hung_up(out: BorrowedFd) -> bool {
    let mut fds = [PollFd::from_borrowed_fd(out, PollFlags::empty())];
    let now = Timespec { tv_sec: 0, tv_nsec: 0 };
    poll(&mut fds, Some(&now)).is_ok() && fds[0].revents().intersects(PollFlags::ERR | PollFlags::HUP | PollFlags::NVAL)
}

/// Runs `serve` until the input ends. `to` is what `out` writes to: when nobody reads it any more, a running job ends.
///
/// # Errors
/// The reason, with the kind that selects the exit code. It never holds the content of a file.
pub fn serve(argv: &[String], dir: &Path, input: &mut dyn BufRead, out: &mut dyn Write, to: BorrowedFd) -> Result<()> {
    let o = Options::new(argv.get(1..).unwrap_or_default(), &SERVE_OPTIONS, &["program", "leave-out"], dir, SERVE)?;
    let left_out: Vec<String> = o.all("leave-out").iter().map(|f| f.trim_end_matches('/').to_owned()).collect();
    if left_out.iter().any(|f| check_relative_path(f).is_some()) {
        return Err(DsiError::with(Kind::Usage, "command_usage", SERVE));
    }
    let trust = Trust::from_value(&o.json("policy")?)?;
    let tools = tools_from(&o.json("tools")?).ok_or_else(|| DsiError::new(Kind::Usage, "tools_malformed"))?;
    let a = Authority::open(&Dirs::new(o.path("state"), o.path("anchor")), authority_clock())?;
    let ledger = Ledger::open(&a, trust)?;
    let state_dir = o.path("runner");
    let runner = Runner::prepare(Setup {
        state_dir: &state_dir,
        disposable: Disposable { attested_by: o.get("disposable-vm").to_owned(), vm_is_disposable: true },
        image_digest: None,
        programs: programs_with(o.all("program"))?,
        facts: Facts::read(),
        now: system_clock(),
    })?;
    let (now, alone) = (system_clock(), || hung_up(to));
    let service = Service { broker: Service::broker(&ledger, tools), ledger: &ledger, runner, repo: o.path("repo"), left_out, now: &now, alone: &alone };
    dsi_contracts::process::serve(&mut &mut *input, &mut &mut *out, |m| service.answer(m))
}
