//! A synthetic authority with a store of evidence beside it, and what a drill does with them.
#![allow(dead_code)]
#[path = "../../../dsi-authority/tests/common/mod.rs"]
pub mod people;
use dsi_authority::store::{Authority, Dirs};
use dsi_contracts::error::{DsiError, Result};
use dsi_recovery::backup::{Backup, Kind, Restore, Store, create, restore};
use dsi_recovery::evidence::{put, read};
use dsi_recovery::first_run::record;
use dsi_recovery::undisturbed;
use people::{Hands, State0, sha, with};
use serde_json::Value;
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

pub fn evidence(id: &str, over: Value) -> Value {
    with(record(id), over)
}
pub fn code<T>(r: Result<T>) -> String {
    r.err().map_or_else(|| "none".to_owned(), |e: DsiError| e.code)
}
pub fn ids(dir: &Path) -> Vec<String> {
    read(dir).unwrap().into_keys().collect()
}
/// Where things of one state are.
pub struct Around {
    pub root: PathBuf,
    pub dirs: Dirs,
    pub clock: Hands,
}
impl Around {
    pub fn of(s: &State0) -> Self {
        let a = Self { root: s.root.path().to_owned(), dirs: s.dirs.clone(), clock: s.clock.clone() };
        std::fs::create_dir(a.at("knowledge")).unwrap();
        a
    }
    pub fn at(&self, name: &str) -> PathBuf {
        self.root.join(name)
    }
    pub fn put(&self, id: &str, over: Value) {
        put(&self.at("knowledge"), &evidence(id, over)).unwrap();
    }
    pub fn stores(&self) -> Vec<Store> {
        let one = |name: &str, kind, dir: &Path| Store { name: name.to_owned(), kind, dir: dir.to_owned() };
        vec![one("authority", Kind::Authority, &self.dirs.dir), one("knowledge", Kind::Evidence, &self.at("knowledge"))]
    }
    pub fn backup_to(&self, stores: &[Store], out: &Path) -> Result<Value> {
        let b = Backup { stores, derived: &["code-index".to_owned()], out, anchor: &self.dirs.anchor, floors: &[], revision: &sha() };
        create(&b, &self.clock.clock(), &undisturbed)
    }
    pub fn backup(&self, name: &str) -> Value {
        self.backup_to(&self.stores(), &self.at(name)).unwrap()
    }
    pub fn restore_with(&self, backup: &Path, target: &Path, anchor: &Path, hook: &dyn Fn(&str)) -> Result<Value> {
        restore(&Restore { backup, target, anchor, checks: BTreeMap::new(), unchecked: &[] }, self.clock.clock(), hook)
    }
    pub fn restore(&self) -> Result<Value> {
        self.restore_from("backup")
    }
    pub fn restore_from(&self, name: &str) -> Result<Value> {
        self.restore_with(&self.at(name), &self.at("restored"), &self.dirs.anchor, &undisturbed)
    }
    pub fn restored(&self) -> Dirs {
        Dirs::new(self.at("restored/authority"), &self.dirs.anchor)
    }
    pub fn open(&self, d: &Dirs) -> std::result::Result<Authority, &'static str> {
        Authority::open(d, self.clock.clock()).map_err(|e| e.code())
    }
}
/// The example that kills itself at a step.
pub fn killed_at(job: &Value, root: &Path) -> std::process::ExitStatus {
    let file = root.join("job.json");
    std::fs::write(&file, job.to_string()).unwrap();
    let program = std::env::current_exe().unwrap().parent().unwrap().parent().unwrap().join("examples/interrupted");
    std::process::Command::new(program).arg(file).status().unwrap()
}
pub const STAGES: [&str; 4] = ["copied:authority", "copied:knowledge", "recovered", "before-switch"];
