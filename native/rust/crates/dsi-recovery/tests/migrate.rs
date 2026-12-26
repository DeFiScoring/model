//! The step from the JavaScript version to this one, on a state that the JavaScript version wrote.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]
mod common;
use common::code;
use common::people::{H, MINUTE, T0};
use dsi_authority::copy::tables;
use dsi_authority::ledger::Ledger;
use dsi_authority::store::{ANCHOR_FILE, Authority, Clock, DB_FILE, Dirs};
use dsi_policy::trust::Trust;
use dsi_recovery::migrate::{compare, migrate};
use dsi_recovery::undisturbed;
use rusqlite::Connection;
use rusqlite::types::Value as Cell;
use serde_json::{Value, json};
use std::fs;
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use tempfile::TempDir;

/// What the JavaScript version wrote, and the policy that it had adopted.
fn legacy() -> Value {
    serde_json::from_str(include_str!("data/legacy-state.v1.json")).unwrap()
}
fn build(file: &Path, content: &Value) {
    fs::create_dir(file.parent().unwrap()).unwrap();
    fs::set_permissions(file.parent().unwrap(), fs::Permissions::from_mode(0o700)).unwrap();
    let db = Connection::open(file).unwrap();
    for (name, t) in content.as_object().unwrap() {
        db.execute_batch(t["sql"].as_str().unwrap()).unwrap();
        for row in t["rows"].as_array().unwrap() {
            let cells: Vec<Cell> = row
                .as_array()
                .unwrap()
                .iter()
                .map(|c| match c {
                    Value::Null => Cell::Null,
                    Value::Number(n) => Cell::Integer(n.as_i64().unwrap()),
                    c => Cell::Text(c.as_str().unwrap().to_owned()),
                })
                .collect();
            let marks = vec!["?"; cells.len()].join(",");
            db.execute(&format!("INSERT INTO {name} VALUES ({marks})"), rusqlite::params_from_iter(cells)).unwrap();
        }
    }
}
type Change = Box<dyn Fn(&M)>;
struct M {
    dir: TempDir,
    from: Dirs,
    to: Dirs,
    trust: Trust,
}
fn clock() -> Clock {
    Box::new(|| Some(T0 + MINUTE))
}
impl M {
    fn new() -> Self {
        let v = legacy();
        let dir = tempfile::tempdir().unwrap();
        let at = |n: &str| dir.path().join(n);
        let (from, to) = (Dirs::new(at("old/state"), at("old/anchor")), Dirs::new(at("new-state"), at("new-anchor")));
        fs::create_dir(at("old")).unwrap();
        build(&from.dir.join(DB_FILE), &v["state"]);
        build(&from.anchor.join(ANCHOR_FILE), &v["anchor"]);
        Self { from, to, trust: Trust::from_value(&v["trust"]).unwrap(), dir }
    }
    fn at(&self, n: &str) -> PathBuf {
        self.dir.path().join(n)
    }
    fn go(&self) -> dsi_contracts::error::Result<Value> {
        migrate(&self.from, &self.to, Some(&self.trust), clock(), &undisturbed)
    }
    fn edit(&self, file: PathBuf, sql: &str) {
        Connection::open(file).unwrap().execute_batch(sql).unwrap();
    }
    fn nothing_new(&self) -> bool {
        fs::read_dir(self.dir.path()).unwrap().count() == 1
    }
}

#[test]
fn a_state_of_the_javascript_version_arrives_whole_and_the_original_is_untouched() {
    let m = M::new();
    let bytes = || [fs::read(m.from.dir.join(DB_FILE)).unwrap(), fs::read(m.from.anchor.join(ANCHOR_FILE)).unwrap()];
    let before = bytes();
    let r = m.go().unwrap();
    assert_eq!(bytes(), before);
    assert_eq!(
        (&r["halted"], &r["tables"]["audit"]["rows"], &r["tables"]["anchor.operations"]["rows"], &r["tables"]["approvals_used"]["rows"]),
        (&json!(true), &json!(12), &json!(2), &json!(1))
    );
    let a = Authority::open(&m.to, clock()).unwrap();
    let l = Ledger::open(&a, m.trust.clone()).unwrap();
    assert!(l.verify_audit().unwrap().ok());
    assert!(a.is_revoked("actor", "reader").unwrap() && a.is_revoked("record", "claim.gone").unwrap());
    let report = l.report().unwrap();
    assert_eq!((&report["counts"]["done"], report["open"].as_array().unwrap().len()), (&json!(1), 1), "the interrupted operation is still open");
    let o = a.overview().unwrap();
    assert_eq!(
        (&o["halted"], &o["sessions"], &o["leases"], &o["unsettled"]["grants"], &o["refusals_not_in_audit"]),
        (&json!(true), &json!(0), &json!(0), &json!(1), &json!(false))
    );
    assert!(a.meta().unwrap().epoch > r["original_epoch"].as_i64().unwrap() + 900_000, "a signature for one never counts at the other");
    drop(l);
    drop(a);
    assert_eq!(compare(&m.from, &m.to).unwrap()["safe_to_go_back"], true);
    assert_eq!(code(m.go()), "migration_target_exists");
}

#[test]
fn a_backup_of_the_original_can_be_restored_beside_the_new_anchor() {
    let m = M::new();
    let stores = [dsi_recovery::backup::Store { name: "authority".to_owned(), kind: dsi_recovery::backup::Kind::Authority, dir: m.from.dir.clone() }];
    let (backup, target) = (m.at("backup"), m.at("restored"));
    let b = dsi_recovery::backup::Backup { stores: &stores, derived: &[], out: &backup, anchor: &m.from.anchor, floors: &[], revision: &"a".repeat(40) };
    dsi_recovery::backup::create(&b, &clock(), &undisturbed).unwrap();
    m.go().unwrap();
    let r = dsi_recovery::backup::Restore { backup: &backup, target: &target, anchor: &m.to.anchor, checks: Default::default(), unchecked: &[] };
    dsi_recovery::backup::restore(&r, clock(), &undisturbed).unwrap();
    let a = Authority::open(&Dirs::new(target.join("authority"), &m.to.anchor), clock()).unwrap();
    assert!(a.meta().unwrap().halted && a.verify_audit().unwrap().ok());
}

#[test]
fn what_is_damaged_changed_or_still_in_use_is_refused() {
    let state = |m: &M, sql: &str| m.edit(m.from.dir.join(DB_FILE), sql);
    let anchor = |m: &M, sql: &str| m.edit(m.from.anchor.join(ANCHOR_FILE), sql);
    let cases: Vec<(&str, Change)> = vec![
        ("original_not_halted", Box::new(move |m| state(m, "UPDATE meta SET halted = 0"))),
        ("original_stop_unfinished", Box::new(|m| dsi_authority::store::announce_stop(&m.from.anchor).unwrap())),
        ("audit_broken", Box::new(move |m| state(m, "UPDATE audit SET body = replace(body, 'allowed', 'denied') WHERE seq = 5"))),
        ("audit_broken", Box::new(move |m| state(m, "DELETE FROM audit WHERE seq = 12"))),
        ("audit_broken", Box::new(move |m| anchor(m, "DELETE FROM operations WHERE state = 'done'"))),
        ("authority_rolled_back", Box::new(move |m| state(m, "UPDATE meta SET epoch = 1"))),
        ("anchor_rolled_back", Box::new(move |m| anchor(m, "UPDATE floor SET epoch = 1"))),
        ("authority_schema", Box::new(move |m| state(m, "CREATE TRIGGER t AFTER INSERT ON sessions BEGIN DELETE FROM approvals_used; END"))),
        ("authority_schema", Box::new(move |m| state(m, "CREATE TABLE more (x)"))),
        ("authority_schema", Box::new(move |m| state(m, "ALTER TABLE leases ADD COLUMN more TEXT"))),
        ("trust_policy_not_current", Box::new(move |m| anchor(m, "UPDATE trust SET epoch = 2"))),
        ("anchor_missing", Box::new(|m| fs::remove_file(m.from.anchor.join(ANCHOR_FILE)).unwrap())),
        ("authority_corrupt", Box::new(|m| fs::write(m.from.dir.join(DB_FILE), "no database at all, only some text").unwrap())),
        ("authority_permissions", Box::new(|m| fs::set_permissions(&m.from.anchor, fs::Permissions::from_mode(0o755)).unwrap())),
    ];
    for (want, change) in cases {
        let m = M::new();
        change(&m);
        assert_eq!(code(m.go()), want);
        assert!(m.nothing_new(), "{want}");
    }
    let m = M::new();
    assert_eq!(code(migrate(&m.from, &m.to, None, clock(), &undisturbed)), "trust_policy_required");
    let into = |d: &Path, a: &Path| code(migrate(&m.from, &Dirs::new(d, a), Some(&m.trust), clock(), &undisturbed));
    assert_eq!(into(&m.from.dir.join("x"), &m.at("y")), "migration_inside_original");
    assert_eq!(into(&m.at("x"), &m.at("x/y")), "anchor_not_separate");
    assert_eq!(into(&m.from.dir, &m.at("y")), "migration_target_exists");
    // Without a ledger there is no policy to give.
    let h = H::new();
    h.halt();
    let to = Dirs::new(h.path("s"), h.path("a"));
    assert_eq!(code(migrate(&h.dirs, &to, Some(&m.trust), h.clock.clock(), &undisturbed)), "ledger_missing");
    migrate(&h.dirs, &to, None, h.clock.clock(), &undisturbed).unwrap();
}

#[test]
fn a_change_of_the_original_during_the_copy_is_noticed() {
    for step in ["copied:state", "copied:anchor"] {
        let m = M::new();
        let hook = |s: &str| {
            if s == step {
                m.edit(m.from.anchor.join(ANCHOR_FILE), "INSERT INTO revoked VALUES ('actor', 'late', 'x', 1)");
            }
        };
        assert_eq!(code(migrate(&m.from, &m.to, Some(&m.trust), clock(), &hook)), "original_changed", "{step}");
        assert!(m.nothing_new());
    }
}

#[test]
fn a_migration_that_is_killed_leaves_nothing_that_opens_and_the_original_works() {
    for stage in ["copied:state", "copied:anchor", "recovered", "before-switch", "state-in-place"] {
        let m = M::new();
        let before = tables(&m.from).unwrap();
        let job = json!({ "state": m.from.dir, "anchor": m.from.anchor, "to_state": m.to.dir, "to_anchor": m.to.anchor, "trust": legacy()["trust"], "stage": stage, "now": T0 });
        assert!(!common::killed_at(&job, m.dir.path()).success(), "{stage}");
        assert!(Authority::open(&m.to, clock()).is_err(), "{stage}");
        assert_eq!(tables(&m.from).unwrap(), before);
        // The operator removes the new folders and runs it again.
        for p in [&m.to.dir, &m.to.anchor] {
            dsi_recovery::files::remove_partials(p).unwrap();
            let _ = fs::remove_dir_all(p);
        }
        m.go().unwrap();
    }
}

/// Going back would let the approval count a second time, and would forget the withdrawal.
#[test]
fn going_back_is_refused_once_the_copy_has_moved_on() {
    use common::people::W;
    let w = W::new();
    w.halt();
    let to = Dirs::new(w.path("s"), w.path("a"));
    migrate(&w.dirs, &to, Some(&w.trust()), w.clock.clock(), &undisturbed).unwrap();
    let look = || compare(&w.dirs, &to).unwrap();
    assert_eq!(look()["safe_to_go_back"], true);
    let a = Authority::open(&to, w.clock.clock()).unwrap();
    let l = w.ledger_on(&a);
    let b = w.broker(&l);
    let ask = |b: &dsi_authority::broker::Broker| w.resume_context.request("authority_resume", "authority", "permission", &b.resume_binding().unwrap().digest);
    // A signature for the original does not start the copy, and the other way round.
    let (lo, epoch) = (w.ledger(), a.meta().unwrap().epoch);
    let bo = w.broker(&lo);
    assert_ne!(b.resume(&w.approve(&ask(&bo))).code, "allowed");
    let signed = w.sign(&ask(&b), common::people::By { epoch: Some(epoch), ..Default::default() });
    assert_ne!(bo.resume(&signed).code, "allowed");
    assert_eq!(b.resume(&signed).code, "allowed");
    assert_eq!((&look()["safe_to_go_back"], &look()["copy_halted"]), (&json!(false), &json!(false)));
    b.halt("owner-1", "drill").unwrap();
    // The restart itself used an approval, and that is recorded.
    let seen = look();
    assert_eq!((&seen["safe_to_go_back"], &seen["original_halted"], &seen["copy_halted"]), (&json!(false), &json!(true), &json!(true)));
    b.revoke("record", "claim.x", "owner-1", "withdrawn").unwrap();
    assert_eq!(look()["only_in_copy"]["anchor.revoked"], 1);
}
