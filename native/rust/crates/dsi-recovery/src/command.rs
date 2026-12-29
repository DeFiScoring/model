//! `dsi-recovery`, for the person who runs the host. It prints JSON and uses the shared exit codes. It takes every path
//! as an option, so it never guesses which state it works on.
use crate::backup::{Backup, Kind as Holds, Restore, Store, create, restore_inspected, verify};
use crate::emergency::{Stop, stop};
use crate::files::{remove_partials, there};
use crate::first_run::{compare as expected, first_run, temporary};
use crate::inspect::{self, Verifier};
use crate::migrate::{compare, migrate};
use crate::undisturbed;
use dsi_authority::store::{Authority, Dirs, system_clock};
use dsi_contracts::error::{DsiError, EXIT_OK, Kind, Result, fail};
use dsi_contracts::json::parse;
use dsi_isolation::runner::{Leftovers, leftovers, sweep};
use dsi_policy::shapes::is_id;
use dsi_policy::trust::Trust;
use serde_json::{Value, json};
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

/// The commands with their options. `...` marks an option that may repeat.
pub const COMMANDS: [(&str, &str); 9] = [
    ("stop", "--state DIR --anchor DIR --by NAME --reason TEXT [--runner DIR] [--switch FILE...]"),
    ("overview", "--state DIR --anchor DIR"),
    ("sweep", "--runner DIR"),
    ("backup", "--out DIR --anchor DIR --revision SHA --store NAME:KIND=DIR... [--rebuild NAME...] [--floor PATH...]"),
    ("verify", "--backup DIR"),
    (
        "restore",
        "--backup DIR --to DIR --anchor DIR [--unchecked NAME...] [--python-watermarks DIR --python-verifier BIN] [--task-anchor DIR --task-verifier BIN] [--metering-baseline DIR]",
    ),
    ("migrate", "--state DIR --anchor DIR --to-state DIR --to-anchor DIR [--policy FILE]"),
    ("compare", "--state DIR --anchor DIR --to-state DIR --to-anchor DIR"),
    ("first-run", "[--disposable-vm NAME]"),
];

fn usage(code: &str, detail: &str) -> DsiError {
    DsiError::with(Kind::Usage, code, detail)
}
struct Args<'a> {
    values: BTreeMap<String, Vec<String>>,
    dir: &'a Path,
}
impl<'a> Args<'a> {
    fn new(words: &[String], form: &str, dir: &'a Path) -> Result<Self> {
        let known: BTreeMap<&str, bool> = form.split("--").skip(1).filter_map(|o| Some((o.split_whitespace().next()?, o.contains("...")))).collect();
        let (mut values, mut rest) = (BTreeMap::<String, Vec<String>>::new(), words.iter());
        while let Some(w) = rest.next() {
            let Some((name, many)) = w.strip_prefix("--").and_then(|n| known.get_key_value(n)) else { return Err(usage("unknown_option", form)) };
            let value = rest.next().filter(|v| !v.is_empty()).ok_or_else(|| usage("option_without_value", form))?;
            let l = values.entry((*name).to_owned()).or_default();
            // Of two values one would be ignored without a word.
            if !l.is_empty() && !many {
                return Err(usage("option_repeated", form));
            }
            l.push(value.clone());
        }
        // Everything outside brackets is needed.
        let mut needed = form.to_owned();
        while let (Some(a), Some(b)) = (needed.find('['), needed.find(']')) {
            needed.replace_range(a..=b, "");
        }
        let gone = needed.split_whitespace().filter_map(|w| w.strip_prefix("--")).find(|n| !values.contains_key(*n)).map(|n| format!("--{n}"));
        match gone {
            Some(n) => Err(usage("option_required", &n)),
            None => Ok(Self { values, dir }),
        }
    }
    fn all(&self, name: &str) -> &[String] {
        self.values.get(name).map_or(&[], Vec::as_slice)
    }
    fn get(&self, name: &str) -> &str {
        self.all(name).first().map_or("", String::as_str)
    }
    fn path(&self, name: &str) -> PathBuf {
        self.dir.join(self.get(name))
    }
    fn paths(&self, name: &str) -> Vec<PathBuf> {
        self.all(name).iter().map(|p| self.dir.join(p)).collect()
    }
    fn dirs(&self, state: &str, anchor: &str) -> Dirs {
        Dirs::new(self.path(state), self.path(anchor))
    }
}
fn store(text: &str, dir: &Path) -> Result<Store> {
    let parts = text.split_once('=').and_then(|(l, d)| Some((l.split_once(':')?, d)));
    let ((name, kind), at) = parts.filter(|p| !p.1.is_empty()).ok_or_else(|| usage("store_malformed", "NAME:KIND=DIR"))?;
    let kind = Holds::from_name(kind).ok_or_else(|| usage("store_malformed", "KIND is authority, evidence or files"))?;
    Ok(Store { name: name.to_owned(), kind, dir: dir.join(at) })
}
fn trust(file: &Path) -> Result<Trust> {
    let unreadable = |_| DsiError::new(Kind::Unavailable, "file_unreadable");
    if std::fs::metadata(file).map_err(unreadable)?.len() > 1_048_576 {
        return fail(Kind::Usage, "file_too_large");
    }
    Trust::from_value(&parse(&std::fs::read(file).map_err(unreadable)?)?)
}

/// Runs one command. Gives the exit code and what to print.
pub fn run(argv: &[String], dir: &Path) -> Result<(u8, Value)> {
    let names = || usage("unknown_command", &COMMANDS.map(|c| c.0).join(", "));
    let (name, words) = argv.split_first().ok_or_else(names)?;
    let (name, form) = COMMANDS.iter().find(|c| c.0 == name).ok_or_else(names)?;
    let a = Args::new(words, form, dir)?;
    let ok = |v: Value| Ok((EXIT_OK, v));
    match *name {
        "stop" => {
            let switches = a.paths("switch");
            let runner = (!a.all("runner").is_empty()).then(|| a.path("runner"));
            // Stopping comes before a complaint about a name.
            let by = if is_id(a.get("by")) { a.get("by") } else { "unnamed-operator" };
            let dirs = a.dirs("state", "anchor");
            let s = stop(Stop { dirs: &dirs, clock: system_clock(), by, reason: a.get("reason"), switches: &switches, runner: runner.as_deref() });
            Ok((if s.ok() { EXIT_OK } else { Kind::Failed.exit() }, s.to_value()))
        }
        "overview" => {
            let v = Authority::open(&a.dirs("state", "anchor"), system_clock())?.overview()?;
            Ok((if v["audit"]["ok"] == true { EXIT_OK } else { Kind::Drift.exit() }, v))
        }
        "sweep" => {
            let at = a.path("runner");
            let s = sweep(&at)?;
            let l = leftovers(&at)?;
            let clean = l == Leftovers::default() || (s.kept == l.jobs);
            let v = json!({ "removed": s.removed, "kept": s.kept, "left": { "jobs": l.jobs, "mounts": l.mounts.len(), "cgroups": l.cgroups } });
            Ok((if clean { EXIT_OK } else { Kind::Failed.exit() }, v))
        }
        "backup" => {
            let stores = a.all("store").iter().map(|s| store(s, dir)).collect::<Result<Vec<_>>>()?;
            let (out, anchor, floors) = (a.path("out"), a.path("anchor"), a.paths("floor"));
            let b = Backup { stores: &stores, derived: a.all("rebuild"), out: &out, anchor: &anchor, floors: &floors, revision: a.get("revision") };
            ok(create(&b, &system_clock(), &undisturbed)?)
        }
        "verify" => {
            let v = verify(&a.path("backup"))?;
            let m = &v.manifest;
            ok(json!({ "digest": v.digest, "created_at": m["created_at"], "revision": m["revision"], "stores": v.stores(), "rebuild": m["rebuild"] }))
        }
        "restore" => {
            let (backup, target, anchor) = (a.path("backup"), a.path("to"), a.path("anchor"));
            let verifier = |program, floor| match (a.get(program).is_empty(), a.get(floor).is_empty()) {
                (true, true) => Ok(None),
                (false, false) => Verifier::new(&a.path(program), &a.path(floor), &backup, &target, &anchor).map(Some),
                _ => Err(usage("restore_verifier_options", form)),
            };
            let python = verifier("python-verifier", "python-watermarks")?;
            let tasks = verifier("task-verifier", "task-anchor")?;
            let metering = if a.get("metering-baseline").is_empty() {
                None
            } else {
                if python.is_none() {
                    return Err(usage("restore_verifier_options", form));
                }
                Some(inspect::separate_floor(&a.path("metering-baseline"), &backup, &target, &anchor)?)
            };
            let check = |copy: &Path, stores: &[&str]| inspect::run(copy, stores, python.as_ref(), tasks.as_ref(), metering.as_deref());
            let inspect = (python.is_some() || tasks.is_some()).then_some(&check as crate::backup::Inspect<'_>);
            let r = Restore { backup: &backup, target: &target, anchor: &anchor, checks: BTreeMap::new(), unchecked: a.all("unchecked") };
            ok(restore_inspected(&r, system_clock(), &undisturbed, inspect)?)
        }
        "migrate" => {
            let (from, to) = (a.dirs("state", "anchor"), a.dirs("to-state", "to-anchor"));
            let policy = if a.all("policy").is_empty() { None } else { Some(trust(&a.path("policy"))?) };
            for p in [&to.dir, &to.anchor] {
                if !there(p) {
                    remove_partials(p)?;
                }
            }
            ok(migrate(&from, &to, policy.as_ref(), system_clock(), &undisturbed)?)
        }
        "compare" => {
            let v = compare(&a.dirs("state", "anchor"), &a.dirs("to-state", "to-anchor"))?;
            Ok((if v["safe_to_go_back"] == true { EXIT_OK } else { Kind::Refused.exit() }, v))
        }
        _ => {
            let place = temporary()?;
            let mut got = first_run(place.path(), a.all("disposable-vm").first().map(String::as_str))?;
            let same = expected(&got)?;
            let kind = match (same["answer"] == true && same["denial"] == true, same["patch"] == true, got["patch"] == "not_run") {
                (true, true, _) => EXIT_OK,
                (true, _, true) => Kind::Unavailable.exit(),
                _ => Kind::Failed.exit(),
            };
            got["match"] = same;
            Ok((kind, got))
        }
    }
}
