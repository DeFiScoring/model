//! `dsi-review serve`. The host names every file. A process that only builds drafts gets no key, plan or runner.
use crate::service::{Service, Verifier};
use dsi_authority::broker::{Tools, tools_from};
use dsi_authority::ledger::Ledger;
use dsi_authority::store::{Authority, Dirs};
use dsi_contracts::error::{DsiError, Kind, Result, fail};
use dsi_contracts::json::parse;
use dsi_contracts::process::serve;
use dsi_isolation::host::Facts;
use dsi_isolation::image::programs_with;
use dsi_isolation::runner::{Disposable, Runner, Setup, system_clock};
use dsi_policy::signing::{SigningKey, public_key_text};
use dsi_policy::trust::Trust;
use ed25519_dalek::pkcs8::DecodePrivateKey;
use rustix::fs::{FileType, Mode, OFlags, fstat, open};
use serde_json::{Value, json};
use std::collections::BTreeMap;
use std::fs::File;
use std::io::{BufRead, Read, Write};
use std::path::Path;

/// One line about the command.
pub const SUMMARY: &str = "Check patches independently, and build drafts for a person";
const STORE: [&str; 3] = ["state", "anchor", "policy"];
const VERIFIER: [&str; 7] = ["tools", "key", "verifier", "plan", "repo", "runner", "disposable-vm"];
const USAGE: &str = "serve bundle --state DIR --anchor DIR --policy FILE | serve verify, with these and --tools FILE --key FILE --verifier NAME --plan FILE --repo DIR --runner DIR --disposable-vm NAME [--program /usr/bin/NAME[=FILE]...]";
const MAX_FILE: u64 = 1_048_576;

fn unreadable<E>(_: E) -> DsiError {
    DsiError::new(Kind::Unavailable, "file_unreadable")
}
fn text(f: File) -> Result<Vec<u8>> {
    let mut out = vec![];
    f.take(MAX_FILE + 1).read_to_end(&mut out).map_err(unreadable)?;
    if out.len() as u64 > MAX_FILE { fail(Kind::Usage, "file_too_large") } else { Ok(out) }
}
fn json_of(bytes: &[u8]) -> Result<Value> {
    parse(bytes).map_err(|e| DsiError::with(Kind::Usage, "file_is_not_json", e.code))
}
/// A file that nobody but this user can read, and no link to one. Whoever reads the plan can write a patch for it.
fn private(path: &Path) -> Result<Vec<u8>> {
    // Without waiting, or a pipe would hold this program.
    let fd = open(path, OFlags::RDONLY | OFlags::NOFOLLOW | OFlags::CLOEXEC | OFlags::NONBLOCK, Mode::empty()).map_err(unreadable)?;
    let st = fstat(&fd).map_err(unreadable)?;
    let own = st.st_uid == rustix::process::geteuid().as_raw() && st.st_nlink == 1;
    if FileType::from_raw_mode(st.st_mode) != FileType::RegularFile || !own || st.st_mode & 0o077 != 0 {
        return fail(Kind::Refused, "file_not_private");
    }
    text(File::from(fd))
}
fn signing_key(path: &Path) -> Result<SigningKey> {
    let bytes = private(path)?;
    let key = std::str::from_utf8(&bytes).ok().and_then(|t| SigningKey::from_pkcs8_pem(t).ok());
    key.ok_or_else(|| DsiError::new(Kind::Usage, "key_malformed"))
}

struct Options<'a> {
    values: BTreeMap<&'static str, &'a str>,
    /// What the image gets beside the default programs. The only option that can come more than once.
    programs: Vec<&'a str>,
    dir: &'a Path,
}
impl<'a> Options<'a> {
    /// Exactly these options, each one once. A verifier can also get programs.
    fn new(argv: &'a [String], names: &[&'static str], dir: &'a Path) -> Result<Self> {
        let usage = || DsiError::with(Kind::Usage, "command_usage", USAGE);
        let (mut values, mut programs) = (BTreeMap::new(), vec![]);
        for pair in argv.chunks(2) {
            let [name, value] = pair else { return Err(usage()) };
            if name == "--program" && names.contains(&"runner") {
                programs.push(value.as_str());
                continue;
            }
            let name = name.strip_prefix("--").and_then(|n| names.iter().find(|x| **x == n)).ok_or_else(usage)?;
            if value.is_empty() || values.insert(*name, value.as_str()).is_some() {
                return Err(usage());
            }
        }
        if values.len() == names.len() { Ok(Self { values, programs, dir }) } else { Err(usage()) }
    }
    fn get(&self, name: &str) -> &'a str {
        self.values.get(name).copied().unwrap_or_default()
    }
    fn path(&self, name: &str) -> std::path::PathBuf {
        self.dir.join(self.get(name))
    }
    fn json(&self, name: &str) -> Result<Value> {
        json_of(&text(File::open(self.path(name)).map_err(unreadable)?)?)
    }
    /// Everything cheap is checked before the runner is prepared.
    fn verifier(&self, trust: &Trust, now: i64) -> Result<(Tools, Verifier<Runner>)> {
        let unknown = || DsiError::new(Kind::Refused, "verifier_not_registered");
        let tools = tools_from(&self.json("tools")?).ok_or_else(|| DsiError::new(Kind::Usage, "tools_malformed"))?;
        let name = self.get("verifier");
        let p = trust.principal(name).filter(|p| p.active).ok_or_else(unknown)?;
        let [role] = p.roles.as_slice() else { return Err(unknown()) };
        let key = signing_key(&self.path("key"))?;
        let mark = public_key_text(&key.verifying_key());
        if !trust.direct_keys(name, now).any(|(_, k)| public_key_text(&k.key) == mark) {
            return Err(unknown());
        }
        let plan = json_of(&private(&self.path("plan"))?)?;
        crate::verify::Plan::from_value(&plan)?;
        let state_dir = self.path("runner");
        let setup = Setup {
            state_dir: &state_dir,
            disposable: Disposable { attested_by: self.get("disposable-vm").to_owned(), vm_is_disposable: true },
            image_digest: None,
            programs: programs_with(&self.programs)?,
            facts: Facts::read(),
            now: system_clock(),
        };
        let actor = json!({ "id": name, "role": role, "kind": p.kind.name() });
        Ok((tools, Verifier { jail: Runner::prepare(setup)?, actor, key, plan, repo: self.path("repo") }))
    }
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
    let o = Options::new(argv.get(2..).unwrap_or_default(), &names, dir)?;
    let trust = Trust::from_value(&o.json("policy")?)?;
    let a = Authority::open(&Dirs::new(o.path("state"), o.path("anchor")), dsi_authority::store::system_clock())?;
    let ledger = Ledger::open(&a, trust)?;
    let now = system_clock();
    let (tools, verifier) = if verifies { o.verifier(&ledger.trust(), now()).map(|(t, v)| (t, Some(v)))? } else { (Tools::new(), None) };
    let service = Service::new(&ledger, tools, &now, verifier);
    serve(&mut &mut *input, &mut &mut *out, |m| service.answer(m))
}
