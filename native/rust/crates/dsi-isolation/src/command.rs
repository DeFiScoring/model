//! `dsi-isolation probe`: qualifies this host and prints every probe, for a reviewer who repeats the run.
use crate::host::Facts;
use crate::image::programs_with;
use crate::runner::{Disposable, Runner, Setup, system_clock};
use dsi_contracts::error::Result;
use serde_json::{Value, json};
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
