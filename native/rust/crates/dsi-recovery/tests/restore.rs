//! What an old backup must not bring back, and what an interruption must not turn into a pass.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]
mod common;
use common::people::{ANALYST, H, HOUR, MINUTE, SUBMITTER, T0, W, WRITER, YEAR, act, by, copy_dir, request_on, say, sha, start, utc, with, with_approval};
use common::{Around, STAGES, code, evidence, ids, killed_at};
use dsi_authority::broker::Held;
use dsi_authority::ledger::Ledger;
use dsi_authority::store::{Authority, Dirs, NORMAL};
use dsi_contracts::canonical::canonical;
use dsi_policy::approval::sign_decision;
use dsi_policy::trust::Trust;
use dsi_recovery::backup::{Backup, Kind, Restore, Store, create, restore, verify};
use dsi_recovery::evidence::{Records, Withheld, answer, put, withheld};
use dsi_recovery::files::remove_partials;
use dsi_recovery::undisturbed;
use serde_json::{Value, json};
use std::collections::BTreeMap;
use std::fs;
use std::os::unix::fs::{PermissionsExt, symlink};
use std::path::{Path, PathBuf};
use std::process::ExitStatus;

type Damage = fn(&Path);
fn world() -> (H, Around) {
    let h = H::new();
    let p = Around::of(&h);
    p.put("claim.kept", json!({}));
    p.put("claim.gone", json!({}));
    (h, p)
}

#[test]
fn a_second_restore_cannot_discard_the_first_staged_copy() {
    let (_h, p) = world();
    p.backup("backup");
    let target = p.at("restored");
    let lock = std::fs::File::open(target.parent().unwrap()).unwrap();
    rustix::fs::flock(&lock, rustix::fs::FlockOperation::NonBlockingLockExclusive).unwrap();
    let before = p.open(&p.dirs).unwrap().meta().unwrap().epoch;
    assert_eq!(code(p.restore()), "restore_in_progress");
    assert_eq!(p.open(&p.dirs).unwrap().meta().unwrap().epoch, before);
    assert!(!target.exists());
    drop(lock);
    assert_eq!(p.restore().unwrap()["halted"], true);
}

#[test]
fn rights_that_were_withdrawn_after_the_backup_stay_withdrawn() {
    let (mut h, p) = world();
    p.put("claim.derived", json!({ "parents": ["claim.gone"] }));
    p.put("claim.second", json!({ "parents": ["claim.derived"] }));
    p.put("claim.same-text", json!({ "summary": "Withdrawn by content.", "content_digest": "d".repeat(64) }));
    let editor = h.session_of("agent-b", SUBMITTER, "task-2");
    let r = with(h.submit(&editor), json!({ "permission.actor.id": "agent-b" }));
    let pending = with_approval(&r, &h.approve(&r, json!({})));
    let writer = h.session(WRITER);
    let old = h.broker().acquire_lease(&writer.session, "wt-1", &sha(), 10 * MINUTE).value.unwrap();
    p.backup("backup");
    let b = h.broker();
    for (kind, id) in [("record", "claim.gone"), ("record-digest", &"d".repeat(64)), ("actor", "agent-narrow")] {
        b.revoke(kind, id, "owner-1", "withdrawn").unwrap();
    }
    drop(b);
    p.put("claim.after-backup", json!({}));
    h.close();
    fs::remove_dir_all(&p.dirs.dir).unwrap();
    fs::remove_dir_all(p.at("knowledge")).unwrap();

    let back = p.restore().unwrap();
    assert_eq!(
        (&back["withheld"], &back["lost_audit_entries"], &back["halted"], &back["rebuild"]),
        (&json!({ "knowledge": 4 }), &json!(3), &json!(true), &json!(["code-index"]))
    );
    let store = p.at("restored/knowledge");
    assert_eq!(ids(&store), ["claim.kept"], "withdrawn records, and all that rest on them, are gone from the disk");
    let a = p.open(&p.restored()).unwrap();
    let b = h.broker_on(&a);
    let ask = |r: &Value| b.authorize(r).0.code;
    assert_eq!(ask(&pending), "halted");
    assert_eq!(h.resume_on(&b, "approval.resume"), "allowed");
    assert_eq!(ask(&pending), "session_revoked");
    let again = h.open_on(&b, "agent-b", SUBMITTER, "task-2", HOUR).unwrap();
    assert_eq!(ask(&with(pending.clone(), json!({ "session": again.token }))), "approval_stale_epoch", "a pending approval does not survive");
    let take = |session: &str| {
        b.accept_output(Held { session, worktree_id: "wt-1", fencing_token: old.fencing_token }, || -> dsi_authority::fault::Result<()> { panic!("accepted") })
            .code
    };
    assert_ne!(take(&writer.session), "allowed");
    let w2 = h.open_on(&b, "agent-a", WRITER, "task-1", HOUR).unwrap().token;
    assert_eq!(take(&w2), "lease_not_current");
    assert!(b.acquire_lease(&w2, "wt-1", &sha(), MINUTE).value.unwrap().fencing_token > old.fencing_token);
    assert_eq!(h.open_on(&b, "agent-narrow", ANALYST, "task-3", HOUR).unwrap_err(), "actor_revoked");
    assert_eq!(code(answer(&store, "claim.gone", &a)), "evidence_missing");
    assert_eq!(answer(&store, "claim.kept", &a).unwrap()["evidence_id"], "claim.kept");
    assert!(a.verify_audit().unwrap().ok());
    // A withdrawal after the restore works on the next read.
    b.revoke("record", "claim.kept", "owner-1", "withdrawn").unwrap();
    assert_eq!(code(answer(&store, "claim.kept", &a)), "evidence_withdrawn");
}

#[test]
fn a_damaged_or_forged_backup_is_refused_and_the_state_in_use_is_untouched() {
    let (h, p) = world();
    p.backup("backup");
    let damage: [(&str, Damage); 7] = [
        ("one byte", |d| {
            let f = d.join("stores/authority/authority.sqlite");
            let mut b = fs::read(&f).unwrap();
            let half = b.len() / 2;
            b[half] ^= 1;
            fs::write(f, b).unwrap();
        }),
        ("missing file", |d| fs::remove_file(fs::read_dir(d.join("stores/knowledge")).unwrap().next().unwrap().unwrap().path()).unwrap()),
        ("extra file", |d| fs::write(d.join("stores/knowledge/extra.json"), "{}").unwrap()),
        ("extra store", |d| fs::create_dir(d.join("stores/other")).unwrap()),
        ("a file beside the stores", |d| fs::write(d.join("note"), "").unwrap()),
        ("a link", |d| {
            let f = fs::read_dir(d.join("stores/knowledge")).unwrap().next().unwrap().unwrap().path();
            fs::rename(&f, d.with_extension("moved")).unwrap();
            symlink(d.with_extension("moved"), f).unwrap();
        }),
        ("cut manifest", |d| {
            let t = fs::read(d.join("manifest.json")).unwrap();
            fs::write(d.join("manifest.json"), &t[..t.len() - 5]).unwrap();
        }),
    ];
    let copy = |name: &str| {
        let to = p.at(name);
        fs::create_dir_all(to.join("stores")).unwrap();
        fs::copy(p.at("backup/manifest.json"), to.join("manifest.json")).unwrap();
        for s in ["authority", "knowledge"] {
            copy_dir(&p.at("backup/stores").join(s), &to.join("stores").join(s));
        }
        to
    };
    for (i, (what, f)) in damage.into_iter().enumerate() {
        let name = format!("damaged-{i}");
        f(&copy(&name));
        assert_eq!(code(p.restore_from(&name)), "backup_corrupt", "{what}");
    }
    // Files and manifest agree, but it was never registered.
    let edit = |name: &str, over: Value| {
        let f = copy(name).join("manifest.json");
        let m: Value = serde_json::from_slice(&fs::read(&f).unwrap()).unwrap();
        fs::write(f, canonical(&with(m, over)).unwrap()).unwrap();
    };
    edit("forged", json!({ "created_at": "2026-01-01T00:00:00.000Z" }));
    assert!(verify(&p.at("forged")).is_ok());
    assert_eq!(code(p.restore_from("forged")), "backup_not_registered");
    // A path that leaves the store never gets as far as a copy.
    edit("escape", json!({ "stores": [{ "name": "../x", "kind": "files", "files": [] }] }));
    assert_eq!(code(p.restore_from("escape")), "backup_corrupt");
    assert!(!p.at("restored").exists());
    assert_eq!(h.state(), (false, false), "the state in use is untouched");
}

#[test]
fn old_code_refuses_new_state_and_the_backup_from_before_the_update_is_the_way_back() {
    let (mut h, p) = world();
    p.backup("backup");
    h.close();
    h.edit("UPDATE meta SET schema_version = 2");
    assert_eq!(p.open(&p.dirs).err(), Some("authority_schema"));
    p.backup("newer");
    assert_eq!(code(p.restore_from("newer")), "authority_schema");
    let f = p.at("newer/manifest.json");
    let m: Value = serde_json::from_slice(&fs::read(&f).unwrap()).unwrap();
    fs::write(f, canonical(&with(m, json!({ "authority_schema": 2 }))).unwrap()).unwrap();
    assert_eq!(code(p.restore_from("newer")), "backup_schema_unsupported");
    p.restore().unwrap();
}

#[test]
fn an_old_or_missing_anchor_is_refused() {
    let (mut h, p) = world();
    p.backup("backup");
    let old = p.at("old-anchor");
    copy_dir(&p.dirs.anchor, &old);
    fs::set_permissions(&old, fs::Permissions::from_mode(0o700)).unwrap();
    h.halt();
    h.close();
    p.backup("later");
    fs::copy(p.dirs.anchor.join("backups.jsonl"), old.join("backups.jsonl")).unwrap();
    assert_eq!(p.open(&Dirs::new(&p.dirs.dir, &old)).err(), Some("anchor_rolled_back"));
    let on = |backup: &str, anchor: &Path| code(p.restore_with(&p.at(backup), &p.at("restored"), anchor, &undisturbed));
    assert_eq!(on("later", &old), "anchor_rolled_back");
    assert_eq!(on("backup", &p.at("no-anchor")), "anchor_missing");
    assert!(!p.at("restored").exists());
}

fn killed(s: ExitStatus) -> bool {
    use std::os::unix::process::ExitStatusExt;
    s.signal() == Some(9)
}
#[test]
fn a_restore_that_is_killed_leaves_nothing_in_use_and_can_be_repeated() {
    let (mut h, p) = world();
    p.backup("backup");
    h.broker().revoke("record", "claim.gone", "owner-1", "withdrawn").unwrap();
    h.close();
    for stage in STAGES {
        let job = json!({ "backup": p.at("backup"), "target": p.at("restored"), "anchor": p.dirs.anchor, "stage": stage, "now": T0 });
        assert!(killed(killed_at(&job, &p.root)), "{stage}");
        assert!(!p.at("restored").exists(), "{stage}");
    }
    // Since the anchor has moved on, the old state is refused.
    assert_eq!(p.open(&p.dirs).err(), Some("authority_rolled_back"));
    // Every retry removes the previous abandoned stage while it holds the restore lock.
    assert_eq!(remove_partials(&p.at("restored")).unwrap(), 1);
    p.restore().unwrap();
    assert_eq!(ids(&p.at("restored/knowledge")), ["claim.kept"]);
    let a = p.open(&p.restored()).unwrap();
    assert!(a.meta().unwrap().halted && a.verify_audit().unwrap().ok());
}

#[test]
fn partial_folders_are_removed_by_exact_name_only() {
    let dir = tempfile::tempdir().unwrap();
    let at = |n: &str| dir.path().join(n);
    let stay = ["r.partial-notes", "r", "rr.partial-0123456789ab", "r.partial-0123456789ab-x"];
    for n in stay.iter().chain(&["r.partial-0123456789ab"]) {
        fs::create_dir(at(n)).unwrap();
    }
    assert_eq!(remove_partials(&at("r")).unwrap(), 1);
    for n in stay {
        assert!(at(n).exists(), "{n}");
    }
}

/// It is honoured, or the person is told that it did not count. Never neither.
#[test]
fn a_withdrawal_in_the_middle_of_a_restore_is_honoured_or_refused() {
    let mut seen = vec![];
    for stage in STAGES {
        let (h, p) = world();
        p.backup("backup");
        let told = std::cell::Cell::new(None);
        let hook = |s: &str| {
            if s == stage {
                told.set(Some(h.broker().revoke("record", "claim.gone", "owner-1", "withdrawn").map_err(|e| e.code())));
            }
        };
        p.restore_with(&p.at("backup"), &p.at("restored"), &p.dirs.anchor, &hook).unwrap();
        let honoured = match told.take().unwrap() {
            Ok(_) => true,
            Err(c) => {
                assert_eq!(c, "authority_rolled_back", "{stage}");
                false
            }
        };
        assert_eq!(ids(&p.at("restored/knowledge")).len(), if honoured { 1 } else { 2 }, "{stage}");
        let a = p.open(&p.restored()).unwrap();
        assert_eq!((a.is_revoked("record", "claim.gone").unwrap(), a.meta().unwrap().halted, a.verify_audit().unwrap().ok()), (honoured, true, true));
        seen.push(honoured);
    }
    assert_eq!(seen, [true, true, false, false]);
}

#[test]
fn a_backup_from_a_time_a_year_ahead_comes_back_after_two_signatures() {
    let mut h = H::at(T0 + YEAR).may_reset_clock();
    let p = Around::of(&h);
    p.put("claim.kept", json!({}));
    h.session(ANALYST);
    p.backup("backup");
    h.broker().revoke("actor", "agent-narrow", "owner-1", "left").unwrap();
    h.close();
    h.clock.set(T0 + 1000);
    p.restore().unwrap();
    let a = p.open(&p.restored()).unwrap();
    let b = h.broker_on(&a);
    let ahead = || a.overview().unwrap()["clock_ahead_ms"].as_i64().unwrap();
    assert!(ahead() > YEAR - MINUTE);
    assert_eq!(h.resume_on(&b, "approval.early"), "clock_invalid", "the restore does not hide the wrong time");
    let to = utc(h.clock.t());
    let e = b.clock_binding(&to).unwrap();
    assert_eq!(b.reset_clock(&sign_decision(h.decision(&e.digest, json!({ "id": "approval.clock" })), e.epoch, &h.owner).unwrap(), &to).code, "allowed");
    assert_eq!((ahead(), a.meta().unwrap().halted), (0, true));
    assert_eq!(h.resume_on(&b, "approval.resume"), "allowed");
    assert_eq!(h.open_on(&b, "agent-narrow", ANALYST, "task-9", HOUR).unwrap_err(), "actor_revoked");
    assert!(h.open_on(&b, "agent-a", WRITER, "task-9", HOUR).is_ok());
    assert!(a.verify_audit().unwrap().ok());
}

/// The backup is older than every change of rights.
#[test]
fn used_approvals_a_withdrawn_reviewer_and_an_old_policy_do_not_come_back() {
    let mut w = W::new();
    let p = Around::of(&w);
    let effects = std::cell::Cell::new(0);
    let run = |l: &Ledger, e: &Value, name: &str| {
        let mut effect = act(|_| {
            effects.set(effects.get() + 1);
            Ok(json!({ "n": effects.get() }))
        });
        say(&l.run(e, Some(&request_on(name)), &mut effect))
    };
    let sign = |w: &W, name: &str| w.approve(&request_on(name));
    let (unused, early) = (sign(&w, "unused"), sign(&w, "early"));
    assert_eq!(run(&w.ledger(), &early, "early"), "done");
    p.backup("backup");
    // After the backup: an approval is used, a reviewer leaves, a new policy withdraws a key, an operation is cut off.
    let late = sign(&w, "late");
    assert_eq!(run(&w.ledger(), &late, "late"), "done");
    w.revoke("actor", "owner-2");
    let first = w.trust();
    let second = with(w.policy.clone(), json!({ "epoch": 2, "issuers.issuer-model.audiences": ["review"] }));
    let c = common::people::context("task.policy");
    let next = Trust::from_value(&second).unwrap();
    let e = w.approve(&Ledger::policy_update(&next, &c));
    w.ledger().adopt_policy(next, &e, &c).unwrap();
    w.policy = second;
    let cut = sign(&w, "cut");
    assert_eq!(start(&w.ledger(), &cut, &request_on("cut")), "started");
    w.close();

    p.restore().unwrap();
    let a = p.open(&p.restored()).unwrap();
    w.dirs = p.restored();
    w.set(a);
    assert_eq!(Ledger::open(w.a(), first).err().unwrap().code, "trust_policy_not_current", "the policy from the time of the backup");
    assert_eq!(run(&w.ledger(), &unused, "unused"), "refused:halted");
    assert_eq!(w.resume(), "allowed");
    let old = [(&unused, "unused"), (&early, "early"), (&late, "late"), (&cut, "cut")].map(|(e, n)| run(&w.ledger(), e, n));
    assert_eq!(old, ["refused:trust_policy_changed", "refused:trust_policy_changed", "refused:trust_policy_changed", "refused:authority_epoch_changed"]);
    assert_eq!(run(&w.ledger(), &w.sign(&request_on("new"), by("owner-2")), "new"), "refused:reviewer_withdrawn");
    // New signatures for old effects find the records, which the backup never held.
    let again = ["early", "late", "cut"].map(|n| run(&w.ledger(), &sign(&w, n), n));
    assert_eq!(again, ["already_done", "already_done", "in_progress"]);
    assert_eq!(effects.get(), 2, "nothing ran again");
    assert!(w.ledger().verify_audit().unwrap().ok());
}

/// The restored audit ends before the mark of the anchor. The gap is counted, and nobody can shrink or hide it.
#[test]
fn lost_audit_entries_are_counted_and_the_count_cannot_be_changed() {
    let (mut h, p) = world();
    let write = |a: &Authority, n: usize| {
        a.tx(NORMAL, |_, _| (0..n).try_for_each(|_| a.audit(json!({ "at": T0, "event": "synthetic", "code": "allowed" })).map(|_| ()))).unwrap();
    };
    write(h.a(), 700);
    p.backup("backup");
    write(h.a(), 41);
    h.close();
    // Putting the old file back by hand is refused.
    let by_hand = p.at("by-hand");
    copy_dir(&p.at("backup/stores/authority"), &by_hand);
    fs::set_permissions(&by_hand, fs::Permissions::from_mode(0o700)).unwrap();
    assert_eq!(p.open(&Dirs::new(by_hand, &p.dirs.anchor)).err(), Some("authority_rolled_back"));
    assert_eq!(p.restore().unwrap()["lost_audit_entries"], 41);
    let look = || p.open(&p.restored()).unwrap().verify_audit().unwrap();
    assert_eq!(look().to_value(), json!({ "ok": true, "length": 742, "gaps": [{ "after": 700, "lost": 41 }] }));
    let edit = |sql: &str| common::people::raw(&p.restored().dir).execute_batch(sql).unwrap();
    edit("CREATE TABLE keep AS SELECT * FROM audit");
    for sql in [
        "UPDATE audit SET body = replace(body, ':41,', ':40,') WHERE seq = 742",
        "DELETE FROM audit WHERE seq = 742",
        "UPDATE audit SET seq = 701 WHERE seq = 742",
        "DELETE FROM audit WHERE seq = 700",
    ] {
        edit(sql);
        assert!(!look().ok(), "{sql}");
        edit("DELETE FROM audit; INSERT INTO audit SELECT * FROM keep");
    }
    assert!(look().ok());
}

#[test]
fn a_backup_never_takes_an_anchor_a_key_store_a_link_or_itself() {
    let (_h, p) = world();
    let files = p.at("files");
    fs::create_dir(&files).unwrap();
    fs::write(files.join("a"), "a").unwrap();
    let one = |name: &str, dir: &Path| vec![Store { name: name.to_owned(), kind: Kind::Files, dir: dir.to_owned() }];
    let out = p.at("b");
    let make = |stores: &[Store], out: &Path, floors: &[PathBuf], revision: &str| {
        code(create(&Backup { stores, derived: &[], out, anchor: &p.dirs.anchor, floors, revision }, &p.clock.clock(), &undisturbed))
    };
    let store = one("files", &files);
    let plain = |s: &[Store]| make(s, &out, &[], &sha());
    assert_eq!(plain(&one("files", &p.root)), "floor_inside_store");
    // The same place through a link, and a folder of the anchor itself.
    symlink(&p.root, p.at("link")).unwrap();
    assert_eq!(plain(&one("files", &p.at("link"))), "floor_inside_store");
    assert_eq!(plain(&one("files", &p.dirs.anchor)), "floor_inside_store");
    fs::remove_file(p.at("link")).unwrap();
    assert_eq!(make(&store, &out, &[files.join("watermark.json")], &sha()), "floor_inside_store");
    for n in ["tasks.anchor.json", "WaterMark.json"] {
        fs::create_dir(files.join("sub")).unwrap();
        fs::write(files.join("sub").join(n), "{}").unwrap();
        assert_eq!(plain(&store), "floor_inside_store");
        fs::remove_dir_all(files.join("sub")).unwrap();
    }
    for name in ["anchor", "release-keys", "blind", "watermarks", "secrets-1", "heldout", "key"] {
        assert_eq!(plain(&one(name, &files)), "store_must_not_be_backed_up");
    }
    for name in ["Files", "a/b", "..", ""] {
        assert_eq!(plain(&one(name, &files)), "store_must_not_be_backed_up");
    }
    assert_eq!(make(&store, &p.dirs.anchor.join("b"), &[], &sha()), "backup_beside_anchor");
    assert_eq!(make(&store, &files.join("b"), &[], &sha()), "backup_inside_store");
    assert_eq!(make(&store, &out, &[], "main"), "revision_not_pinned");
    assert_eq!(plain(&[]), "backup_stores_invalid");
    assert_eq!(plain(&[store.clone(), store.clone()].concat()), "backup_stores_invalid");
    symlink("/etc/passwd", files.join("l")).unwrap();
    assert_eq!(plain(&store), "backup_special_file");
    fs::remove_file(files.join("l")).unwrap();
    fs::hard_link(files.join("a"), files.join("h")).unwrap();
    assert_eq!(plain(&store), "backup_special_file");
    fs::remove_file(files.join("h")).unwrap();
    fs::write(files.join(".env"), "x").unwrap();
    assert_eq!(plain(&store), "backup_path_refused");
    fs::remove_file(files.join(".env")).unwrap();
    assert!(!out.exists());
    assert_eq!(plain(&store), "none");
    assert_eq!(plain(&store), "backup_exists");
}

#[test]
fn plain_files_need_a_check_or_a_word_and_unfinished_writes_do_not_come_back() {
    let (_h, p) = world();
    fs::create_dir(p.at("notes")).unwrap();
    fs::write(p.at("notes/a"), "a").unwrap();
    fs::write(p.at("knowledge/.tmp-0011"), "withdrawn text").unwrap();
    assert_eq!(code(put(&p.at("knowledge"), &evidence("claim.kept", json!({ "admission": "revoked" })))), "withdraw_with_revoke");
    let stores = [p.stores(), vec![Store { name: "notes".to_owned(), kind: Kind::Files, dir: p.at("notes") }]].concat();
    p.backup_to(&stores, &p.at("backup")).unwrap();
    let again = |checks: BTreeMap<&str, dsi_recovery::backup::Check>, unchecked: &[String]| {
        restore(&Restore { backup: &p.at("backup"), target: &p.at("restored"), anchor: &p.dirs.anchor, checks, unchecked }, p.clock.clock(), &undisturbed)
    };
    assert_eq!(code(again(BTreeMap::new(), &[])), "store_needs_a_check");
    assert_eq!(code(again(BTreeMap::new(), &["notes".to_owned(), "nodes".to_owned()])), "store_unknown");
    let no =
        |_: &Path, _: &Authority| -> dsi_contracts::error::Result<()> { Err(dsi_contracts::DsiError::new(dsi_contracts::Kind::Refused, "notes_withdrawn")) };
    assert_eq!(code(again(BTreeMap::from([("notes", &no as _)]), &[])), "notes_withdrawn");
    assert!(!p.at("restored").exists());
    assert_eq!(again(BTreeMap::new(), &["notes".to_owned()]).unwrap()["unchecked"], json!(["notes"]));
    assert!(p.at("restored/notes/a").exists() && !p.at("restored/knowledge/.tmp-0011").exists());
}

#[test]
fn a_permission_for_inference_does_not_come_back() {
    let (_h, p) = world();
    fs::create_dir_all(p.at("home/attempts")).unwrap();
    for (f, text) in [("home/attempts/inference.switch", "enabled\n"), ("home/attempts/journal.jsonl", "")] {
        fs::write(p.at(f), text).unwrap();
    }
    let of = |name: &str, dir: &str| Store { name: name.to_owned(), kind: Kind::Files, dir: p.at(dir) };
    p.backup_to(&[p.stores(), vec![of("attempts", "home/attempts"), of("home", "home")]].concat(), &p.at("backup")).unwrap();
    let names = ["attempts".to_owned(), "home".to_owned()];
    let r = Restore { backup: &p.at("backup"), target: &p.at("restored"), anchor: &p.dirs.anchor, checks: BTreeMap::new(), unchecked: &names };
    // The folder has its final name only after the last step, so no command ever sees the permission.
    let told = restore(&r, p.clock.clock(), &|at: &str| {
        if at.starts_with("copied:") {
            assert!(!p.at("restored").exists());
        }
    });
    assert_eq!(told.unwrap()["inference_stopped"], json!(["attempts/inference.switch", "home/attempts/inference.switch"]));
    for f in ["attempts", "home/attempts"] {
        assert!(p.at("restored").join(f).join("journal.jsonl").exists() && !p.at("restored").join(f).join("inference.switch").exists());
    }
    assert!(p.at("home/attempts/inference.switch").exists());
}

#[test]
fn records_with_missing_parents_cycles_and_candidates_are_withheld() {
    let all: Records = [
        ("a.one", json!({})),
        ("a.two", json!({ "parents": ["a.lost"] })),
        ("a.three", json!({ "parents": ["a.four"] })),
        ("a.four", json!({ "parents": ["a.three", "a.five"] })),
        ("a.five", json!({ "admission": "candidate" })),
    ]
    .map(|(id, over)| (id.to_owned(), evidence(id, over)))
    .into();
    let gone = withheld(&all, |_, _| Ok(false)).unwrap();
    assert!(!gone.contains_key("a.one") && gone.len() == 4);
    assert_eq!((gone["a.three"], gone["a.five"]), (Withheld::DependsOnWithheld, Withheld::NotAdmitted));
}

/// A tenth of the records is withdrawn after the backup. Every other one comes back.
#[test]
fn a_larger_store_comes_back_complete() {
    let h = H::new();
    let p = Around::of(&h);
    for i in 0..200 {
        p.put(&format!("claim.n{i}"), json!({}));
    }
    p.backup("backup");
    for i in 0..20 {
        h.broker().revoke("record", &format!("claim.n{i}"), "owner-1", "withdrawn").unwrap();
    }
    assert_eq!(p.restore().unwrap()["withheld"]["knowledge"], 20);
    let got = ids(&p.at("restored/knowledge"));
    assert_eq!(got.len(), 180);
    assert!(got.iter().all(|id| id["claim.n".len()..].parse::<u32>().unwrap() >= 20));
}
