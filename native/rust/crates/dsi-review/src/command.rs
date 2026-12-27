//! `dsi-review serve`. The host names every file. A process that only builds drafts gets no key, plan or runner.
use crate::service::{Service, Verifier};
use dsi_authority::broker::{Tools, tools_from};
use dsi_authority::ledger::Ledger;
use dsi_authority::store::{Authority, Dirs};
use dsi_contracts::error::{DsiError, Kind, Result};
use dsi_contracts::process::serve;
use dsi_isolation::host::Facts;
use dsi_isolation::image::programs_with;
use dsi_isolation::options::{Options, json_of, private};
use dsi_isolation::runner::{Disposable, Runner, Setup, system_clock};
use dsi_policy::signing::{SigningKey, public_key_text};
use dsi_policy::trust::Trust;
use ed25519_dalek::pkcs8::DecodePrivateKey;
use serde_json::json;
use std::io::{BufRead, Write};
use std::path::Path;

/// One line about the command.
pub const SUMMARY: &str = "Check patches independently, and build drafts for a person";
const STORE: [&str; 3] = ["state", "anchor", "policy"];
const VERIFIER: [&str; 7] = ["tools", "key", "verifier", "plan", "repo", "runner", "disposable-vm"];
const USAGE: &str = "serve bundle --state DIR --anchor DIR --policy FILE | serve verify, with these and --tools FILE --key FILE --verifier NAME --plan FILE --repo DIR --runner DIR --disposable-vm NAME [--program /usr/bin/NAME[=FILE]...]";

fn signing_key(path: &Path) -> Result<SigningKey> {
    let bytes = private(path)?;
    let key = std::str::from_utf8(&bytes).ok().and_then(|t| SigningKey::from_pkcs8_pem(t).ok());
    key.ok_or_else(|| DsiError::new(Kind::Usage, "key_malformed"))
}

/// Everything cheap is checked before the runner is prepared.
fn verifier(o: &Options, trust: &Trust, now: i64) -> Result<(Tools, Verifier<Runner>)> {
    let unknown = || DsiError::new(Kind::Refused, "verifier_not_registered");
    let tools = tools_from(&o.json("tools")?).ok_or_else(|| DsiError::new(Kind::Usage, "tools_malformed"))?;
    let name = o.get("verifier");
    let p = trust.principal(name).filter(|p| p.active).ok_or_else(unknown)?;
    let [role] = p.roles.as_slice() else { return Err(unknown()) };
    let key = signing_key(&o.path("key"))?;
    let mark = public_key_text(&key.verifying_key());
    if !trust.direct_keys(name, now).any(|(_, k)| public_key_text(&k.key) == mark) {
        return Err(unknown());
    }
    let plan = json_of(&private(&o.path("plan"))?)?;
    crate::verify::Plan::from_value(&plan)?;
    let state_dir = o.path("runner");
    let setup = Setup {
        state_dir: &state_dir,
        disposable: Disposable { attested_by: o.get("disposable-vm").to_owned(), vm_is_disposable: true },
        image_digest: None,
        programs: programs_with(o.all("program"))?,
        facts: Facts::read(),
        now: system_clock(),
    };
    let actor = json!({ "id": name, "role": role, "kind": p.kind.name() });
    Ok((tools, Verifier { jail: Runner::prepare(setup)?, actor, key, plan, repo: o.path("repo") }))
}

/// Runs `serve` until the input ends.
///
/// # Errors
/// The reason, with the kind that selects the exit code. It never holds the content of a file.
pub fn run(argv: &[String], dir: &Path, input: &mut dyn BufRead, out: &mut dyn Write) -> Result<()> {
    let verifies = match argv {
        [a, b, ..] if a == "serve" && b == "verify" => true,
        [a, b, ..] if a == "serve" && b == "bundle" => false,
        _ => return Err(DsiError::with(Kind::Usage, "command_usage", USAGE)),
    };
    let names = if verifies { [&STORE[..], &VERIFIER].concat() } else { STORE.to_vec() };
    let o = Options::new(argv.get(2..).unwrap_or_default(), &names, if verifies { &["program"] } else { &[] }, dir, USAGE)?;
    let trust = Trust::from_value(&o.json("policy")?)?;
    let a = Authority::open(&Dirs::new(o.path("state"), o.path("anchor")), dsi_authority::store::system_clock())?;
    let ledger = Ledger::open(&a, trust)?;
    let now = system_clock();
    let (tools, verifier) = if verifies { verifier(&o, &ledger.trust(), now()).map(|(t, v)| (t, Some(v)))? } else { (Tools::new(), None) };
    let service = Service::new(&ledger, tools, &now, verifier);
    serve(&mut &mut *input, &mut &mut *out, |m| service.answer(m))
}
