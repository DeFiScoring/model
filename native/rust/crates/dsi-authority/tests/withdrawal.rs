//! Ports of `test/capabilities/revocation.test.mjs`, `stop.test.mjs` and
//! `tamper.test.mjs`. What needs a second process is in `processes.rs`, and what
//! needs a failing disk in `src/store_tests.rs`.
mod common;
use common::*;
use dsi_authority::broker::Held;
use dsi_authority::fault::Fault;
use dsi_authority::store::{Authority, Dirs, ANCHOR_FILE, DB_FILE, NORMAL};
use dsi_policy::canonical::sha256_hex;
use rusqlite::Connection;
use serde_json::json;
use std::fs;

const WHERE_LAST: &str = "WHERE seq = (SELECT MAX(seq) FROM audit)";
/// Changes one entry and builds a chain that is right in itself.
fn rewrite(db: &Connection) {
    let mut s = db.prepare("SELECT seq, body FROM audit ORDER BY seq").unwrap();
    let all: Vec<(i64, String)> = s.query_map([], |r| Ok((r.get(0)?, r.get(1)?))).unwrap().map(Result::unwrap).collect();
    let mut prev = "0".repeat(64);
    for (seq, body) in all {
        let body = if seq == 2 { body.replace("agent-a", "agent-z") } else { body };
        let hash = sha256_hex(format!("{seq}\n{prev}\n{body}"));
        db.execute("UPDATE audit SET prev = ?, body = ?, hash = ? WHERE seq = ?", (&prev, &body, &hash, seq))
            .unwrap();
        prev = hash;
    }
}
fn restored(h: &H, copy: &std::path::Path) -> (Authority, i64) {
    Authority::recover(&Dirs::new(copy, &h.dirs.anchor), h.clock.clock()).unwrap()
}

#[test]
fn a_halt_stops_new_calls_issued_grants_running_work_and_leases() {
    let h = H::new();
    let b = h.broker();
    let (_, r, g) = h.running();
    let pending = b.authorize(&r).0.value.unwrap().grant_id;
    let w = h.session_of("agent-b", WRITER, "task-1");
    let l = b.acquire_lease(&w.session, "wt-1", &sha(), 5000).value.unwrap();
    h.halt();
    assert_eq!(
        (h.ask(&r), b.redeem(&pending, &r).code, b.check(&g)),
        ("halted", "halted", Some("halted"))
    );
    let held = Held {
        session: &w.session,
        worktree_id: "wt-1",
        fencing_token: l.fencing_token,
    };
    assert_eq!(
        b.accept_output(held, || -> Result<(), Fault> { panic!("no output after a halt") }).code,
        "halted"
    );
    // Usage of the stopped work can still be recorded.
    assert_eq!(b.settle(&g, &usage(1, 1, 0, 1)).code, "allowed");
}

#[test]
fn a_restart_needs_a_signature_for_this_halt_and_nothing_old_comes_back() {
    let h = H::new();
    let b = h.broker();
    let (_, r, g) = h.running();
    let req = h.submit(&h.session_of("agent-a", SUBMITTER, "t2"));
    let unused = h.approve(&req, json!({}));
    h.halt();
    assert_eq!(b.resume(&json!(null)).code, "approval_required");
    let early = b.resume_binding().unwrap();
    assert_eq!(h.resume("resume.one"), "allowed");
    assert_eq!((h.ask(&r), b.check(&g)), ("session_revoked", Some("grant_revoked")));
    let again = h.submit(&h.session_of("agent-a", SUBMITTER, "t2"));
    assert_eq!(h.ask(&with_approval(&again, &unused)), "approval_stale_epoch");
    h.halt();
    assert_ne!(b.resume_binding().unwrap().digest, early.digest);
}

#[test]
fn a_withdrawn_actor_tool_or_approval_applies_to_the_next_call_and_to_running_work() {
    let h = H::new();
    let b = h.broker();
    let (_, r, g) = h.running();
    b.revoke("tool-digest", &h.tools["repo-reader"].digest, "owner-1", "compromised").unwrap();
    assert_eq!((b.check(&g), h.ask(&r)), (Some("tool_revoked"), "tool_revoked"));
    let r = h.submit(&h.session_of("agent-a", SUBMITTER, "t2"));
    b.revoke("approval", "approval.one", "owner-1", "withdrawn").unwrap();
    assert_eq!(h.ask(&with_approval(&r, &h.approve(&r, json!({})))), "approval_revoked");
    b.revoke("actor", "agent-a", "owner-1", "x").unwrap();
    assert_eq!(h.ask(&r), "actor_revoked");
    for (kind, id) in [("anything", "x"), ("actor", "")] {
        assert_eq!(b.revoke(kind, id, "owner-1", "x").unwrap_err().code(), "revocation_invalid");
    }
}

#[test]
fn an_old_copy_is_refused_and_then_recovered_without_old_rights() {
    let mut h = H::new();
    let r = h.submit(&h.session(SUBMITTER));
    let a = h.approve(&r, json!({}));
    let r = with_approval(&r, &a);
    let w = h.session_of("agent-b", WRITER, "task-1");
    let old = h.broker().acquire_lease(&w.session, "wt-1", &sha(), 500_000).value.unwrap();
    let copy = h.copy_to("copy"); // approval not yet used, lease active
    assert_eq!(h.ask(&r), "allowed");
    h.broker().revoke("actor", "agent-narrow", "o", "x").unwrap();
    h.close();
    copy_dir(&copy, &h.dirs.dir);
    assert_eq!(h.try_open().err().unwrap().code(), "authority_rolled_back");
    let (a2, lost) = h.recover().unwrap();
    assert!(lost > 0);
    h.set(a2);
    assert_eq!(h.ask(&r), "halted");
    assert!(
        h.a().is_revoked("actor", "agent-narrow").unwrap(),
        "the withdrawal is newer than the copy"
    );
    assert_eq!(h.number("SELECT COUNT(*) FROM leases WHERE state = 'active'"), 0);
    assert!(h.a().meta().unwrap().epoch > old.epoch);
    // After a person has restarted it, the old approval and session still do not work.
    assert_eq!((h.resume("resume.one"), h.ask(&r)), ("allowed", "session_revoked"));
    let again = h.session(SUBMITTER);
    assert_eq!(h.ask(&with(r, json!({ "session": again.session }))), "approval_stale_epoch");
    let v = h.a().verify_audit().unwrap().to_value();
    assert_eq!((v["ok"].as_bool(), v["gaps"].as_array().unwrap().len()), (Some(true), 1));
}

#[test]
fn missing_swapped_damaged_or_shared_state_is_refused() {
    use std::os::unix::fs::PermissionsExt;
    let mut h = H::new();
    let (file, anchor) = (h.dirs.dir.join(DB_FILE), h.dirs.anchor.join(ANCHOR_FILE));
    let refused = |h: &H, code: &str, both: bool| {
        assert_eq!(h.try_open().err().unwrap().code(), code);
        if both {
            assert_eq!(h.recover().err().unwrap(), code);
        }
    };
    fs::copy(&anchor, h.path("old-anchor")).unwrap();
    h.session(ANALYST);
    h.close();
    fs::copy(&anchor, h.path("anchor-copy")).unwrap();
    fs::copy(h.path("old-anchor"), &anchor).unwrap();
    refused(&h, "anchor_rolled_back", true);
    fs::remove_file(&anchor).unwrap();
    refused(&h, "anchor_missing", true);
    assert!(!anchor.exists(), "nobody made a new one");
    fs::copy(h.path("anchor-copy"), &anchor).unwrap();
    fs::copy(&file, h.path("good")).unwrap();
    fs::write(&file, "not a database").unwrap();
    refused(&h, "authority_corrupt", true);
    fs::remove_file(&file).unwrap();
    refused(&h, "authority_missing", true);
    fs::copy(h.path("good"), &file).unwrap();
    fs::set_permissions(&h.dirs.dir, fs::Permissions::from_mode(0o750)).unwrap();
    refused(&h, "authority_permissions", false);
    fs::set_permissions(&h.dirs.dir, fs::Permissions::from_mode(0o700)).unwrap();
    h.try_open().unwrap();
    h.edit("UPDATE meta SET schema_version = 2");
    refused(&h, "authority_schema", true);
    // An existing authority is never replaced, and both files never share a folder.
    let code = |d: &Dirs| Authority::create(d, h.clock.clock()).err().unwrap().code();
    assert_eq!(code(&h.dirs), "authority_exists");
    assert_eq!(code(&Dirs::new(h.path("one"), h.path("one"))), "anchor_not_separate");
}

#[test]
fn edits_deletions_and_truncation_of_the_audit_are_found_and_it_holds_no_path_or_secret() {
    let h = H::new();
    let s = h.session(ANALYST);
    h.ask(&h.request(ANALYST, &s, json!({ "permission.paths": ["product-snapshot/very/private/name.js"] })));
    h.ask(&h.request(
        ANALYST,
        &s,
        json!({ "permission.operation": "canaryvalue_op", "permission.actor.id": "canaryvalue" }),
    ));
    let text = format!("{:?}", h.bodies());
    for x in ["very/private", "canaryvalue", &s.session] {
        assert!(!text.contains(x), "{x}");
    }
    // Through the middle of a batch of the check as well as at its borders.
    h.a()
        .tx(NORMAL, |_, _| {
            (0..1300).try_for_each(|_| h.a().audit(json!({ "at": 1, "event": "synthetic", "code": "allowed" })).map(|_| ()))
        })
        .unwrap();
    assert!(h.whole());
    let last = h.a().floor().unwrap().audit_seq;
    let db = h.db();
    for seq in [1, 2, 500, 501, 750, 1000, 1001, last] {
        for sql in [
            format!("UPDATE audit SET body = replace(body, 'allowed', 'denied') WHERE seq = {seq}"),
            format!("DELETE FROM audit WHERE seq = {seq}"),
        ] {
            let row = db.query_row("SELECT prev, body, hash FROM audit WHERE seq = ?", [seq], |r| {
                Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?, r.get::<_, String>(2)?))
            });
            let row = row.unwrap();
            db.execute_batch(&sql).unwrap();
            assert!(!h.whole(), "{sql}");
            db.execute("INSERT OR REPLACE INTO audit VALUES (?, ?, ?, ?)", (seq, row.0, row.1, row.2))
                .unwrap();
        }
    }
    assert_eq!(
        h.a().verify_audit().unwrap().to_value(),
        json!({ "ok": true, "length": last, "gaps": [] })
    );
}

// ------------------------------------------------------------------ stop
#[test]
fn a_stop_that_died_halfway_keeps_everything_refused_until_it_is_repeated() {
    let mut h = H::new();
    let (_, r, g) = h.running();
    h.a().announce_stop().unwrap();
    h.close();
    let a = h.open();
    h.set(a);
    let b = h.broker();
    assert!(!h.a().meta().unwrap().halted, "nothing durable happened yet");
    assert_eq!(h.open_as("agent-a", ANALYST, "task-2"), Err("halted"));
    assert_eq!(
        (b.check(&g), b.redeem(&g, &r).code, h.resume("resume.early")),
        (Some("halted"), "halted", "halted")
    );
    // Withdrawing and accounting still work: they only take rights away or record the past.
    b.revoke("actor", "agent-b", "owner-1", "withdrawn").unwrap();
    assert_eq!(b.settle(&g, &usage(1, 1, 0, 1)).code, "allowed");
    assert!(h.a().stopping(), "neither of them ends the stop");
    h.halt();
    assert_eq!((b.check(&g), h.resume("resume.later")), (Some("halted"), "allowed"));
    assert!(b.check(&g).is_some(), "a restart does not revive old work");
}

#[test]
fn a_halt_that_cannot_be_recorded_leaves_everything_refused_for_everybody() {
    let h = H::new();
    let (_, r, g) = h.running();
    let second = h.open();
    let b = h.broker_on(&second);
    assert_eq!(b.check(&g), None);
    // Stands for a file that cannot be written any more: somebody holds its lock for longer than a halt waits.
    let blocker = h.db();
    blocker.execute_batch("BEGIN EXCLUSIVE").unwrap();
    assert_eq!(h.broker().halt("owner-1", "drill").unwrap_err().code(), "authority_busy");
    assert_eq!((b.check(&g), b.authorize(&r).0.code), (Some("halted"), "halted"));
    blocker.execute_batch("ROLLBACK").unwrap();
    assert_eq!((b.check(&g), h.state()), (Some("halted"), (false, true)));
}

#[test]
fn a_folder_of_the_anchor_that_cannot_be_read_counts_as_a_stop() {
    let h = H::new();
    let (_, r, _) = h.running();
    let away = h.path("away");
    fs::rename(&h.dirs.anchor, &away).unwrap();
    assert_eq!(h.ask(&r), "halted");
    fs::rename(&away, &h.dirs.anchor).unwrap();
    assert_eq!(h.ask(&r), "allowed");
}

// ------------------------------------------------------------------ changed files
#[test]
fn a_changed_audit_cannot_be_hidden_and_only_an_older_copy_is_a_way_out() {
    let last = format!("DELETE FROM audit {WHERE_LAST}");
    for damage in [last.as_str(), "DELETE FROM audit WHERE seq > 2", "rewrite"] {
        let mut h = H::new();
        let s = h.session(ANALYST);
        h.session(ANALYST);
        h.broker().revoke("actor", "agent-b", "owner-1", "left").unwrap();
        let before = h.copy_to("copy"); // an older honest copy
        h.session(ANALYST);
        if damage == "rewrite" {
            rewrite(&h.db());
        } else {
            h.edit(damage);
        }
        assert!(!h.whole());
        let d = h.broker().authorize(&h.read(&s)).0;
        assert_eq!((d.allowed(), d.code), (false, "authority_unavailable"));
        // Taking rights away still works. It writes the damage down for good and halts.
        h.broker().revoke("actor", "agent-c", "owner-1", "left").unwrap();
        assert_eq!(
            (h.a().is_revoked("actor", "agent-c").unwrap(), h.a().meta().unwrap().halted, h.whole()),
            (true, true, false)
        );
        h.halt();
        assert!(!h.whole());
        assert_eq!(h.resume("resume.one"), "audit_broken");
        h.close();
        assert_eq!(h.recover().err(), Some("audit_broken"));
        let (a, lost) = restored(&h, &before);
        assert!(lost > 0 && a.verify_audit().unwrap().ok());
        assert_eq!(h.resume_on(&h.broker_on(&a), "resume.restored"), "allowed");
    }
}

#[test]
fn a_planted_entry_with_any_number_blocks_neither_a_withdrawal_nor_a_stop() {
    for seq in ["1152921504606846976", "9007199254740991", "900", "-1", "0", "-9223372036854775808"] {
        let mut h = H::new();
        let (_, _, g) = h.running();
        assert_eq!(h.broker().check(&g), None);
        h.edit(&format!("INSERT INTO audit VALUES ({seq}, 'x', '{{}}', 'y')"));
        assert!(!h.whole());
        h.broker().revoke("actor", "agent-a", "owner-1", "left").unwrap();
        assert!(h.a().is_revoked("actor", "agent-a").unwrap());
        assert!(h.broker().check(&g).is_some());
        h.halt();
        assert!(h.a().meta().unwrap().halted);
        assert_eq!(h.number("SELECT COUNT(*) FROM audit_foreign"), 1, "kept for the investigation");
        assert!(!h.whole());
        h.close();
        assert_eq!(h.recover().err(), Some("audit_broken"), "{seq}");
    }
}

#[test]
fn changed_tables_block_neither_a_withdrawal_nor_a_stop_and_nothing_works_afterwards() {
    let abort = "BEGIN SELECT RAISE(ABORT, 'no'); END";
    let hostile = [
        format!("CREATE TRIGGER \"a\"\"b\" BEFORE INSERT ON audit {abort}"),
        format!("CREATE TRIGGER x BEFORE UPDATE ON meta {abort}"),
        "ALTER TABLE audit ADD COLUMN more TEXT".into(),
        "DROP TABLE audit".into(),
        // A rule that the audit cannot meet.
        "ALTER TABLE audit RENAME TO a2; CREATE TABLE audit (seq INTEGER PRIMARY KEY, prev TEXT NOT NULL, body TEXT NOT NULL CHECK (instr(body, '\"by\"') = 0), hash TEXT NOT NULL); INSERT INTO audit SELECT * FROM a2".into(),
        "CREATE TRIGGER z AFTER UPDATE OF halted ON meta WHEN NEW.halted = 1 BEGIN UPDATE meta SET halted = 0; END".into(),
        "CREATE TABLE audit_foreign (a); INSERT INTO audit VALUES (900, 'x', '{}', 'y')".into(),
        "CREATE VIEW audit_foreign AS SELECT 1 a; INSERT INTO audit VALUES (900, 'x', '{}', 'y')".into(),
        // Values of another type than this module ever writes.
        "UPDATE audit SET body = x'ff00' WHERE seq = 1".into(),
    ];
    for sql in hostile {
        for revoke_first in [true, false] {
            let mut h = H::new();
            let (_, r, g) = h.running();
            let before = h.copy_to("copy");
            h.session(ANALYST);
            h.edit(&sql);
            if revoke_first {
                h.broker().revoke("actor", "agent-a", "owner-1", "left").unwrap();
                assert!(h.a().is_revoked("actor", "agent-a").unwrap(), "{sql}");
                assert!(h.broker().check(&g).is_some(), "{sql}");
            }
            h.halt();
            assert_eq!(h.state(), (true, false), "{sql}");
            assert_ne!(h.resume("resume.one"), "allowed", "{sql}");
            assert_ne!(h.ask(&r), "allowed", "{sql}");
            h.close();
            let code = h.recover().err().unwrap();
            assert!(
                ["audit_broken", "authority_corrupt", "authority_unavailable"].contains(&code),
                "{sql}: {code}"
            );
            let (a, _) = restored(&h, &before);
            assert!(a.verify_audit().unwrap().ok());
            assert_eq!(a.is_revoked("actor", "agent-a").unwrap(), revoke_first);
            assert_eq!(h.resume_on(&h.broker_on(&a), "resume.restored"), "allowed", "{sql}");
        }
    }
}

#[test]
fn an_audit_entry_that_is_no_object_is_reported() {
    for body in ["null", "5", "no json"] {
        let h = H::new();
        h.session(ANALYST);
        let db = h.db();
        let (seq, prev): (i64, String) = db
            .query_row(&format!("SELECT seq, prev FROM audit {WHERE_LAST}"), [], |r| Ok((r.get(0)?, r.get(1)?)))
            .unwrap();
        db.execute(
            "UPDATE audit SET body = ?, hash = ? WHERE seq = ?",
            (body, sha256_hex(format!("{seq}\n{prev}\n{body}")), seq),
        )
        .unwrap();
        assert!(!h.whole(), "{body}");
        h.halt();
        assert_eq!(h.resume("resume.one"), "audit_broken");
    }
}

#[test]
fn a_copy_as_new_as_the_anchor_that_misses_or_changes_entries_is_no_ordinary_loss() {
    for remove in [true, false] {
        let mut h = H::new();
        h.session(ANALYST);
        h.session(ANALYST);
        h.close();
        if remove {
            h.edit(&format!("DELETE FROM audit {WHERE_LAST}"));
        } else {
            rewrite(&h.db());
        }
        assert_eq!(h.recover().err(), Some("audit_broken"));
    }
}

#[test]
fn identity_covers_every_name_of_a_person_or_model() {
    let mut h = H::new();
    let mut p = h.principals["agent-a"].clone();
    p["names"] = json!(["agent-a", "agent-a2"]);
    h.principals["agent-a"] = p.clone();
    h.principals["agent-a2"] = p;
    let ask = |actor, role, task| h.open_as(actor, role, task).map_or_else(|c| c, |_| "allowed");
    assert_eq!(ask("agent-a", WRITER, "task-1"), "allowed");
    assert_eq!(ask("agent-a2", REVIEWER, "task-1"), "separation_of_duties");
    h.broker().revoke("actor", "agent-a", "owner-1", "left").unwrap();
    assert_eq!(ask("agent-a2", ANALYST, "task-2"), "actor_revoked");
    assert!(h.broker().withdrawn("agent-a2", None).unwrap());
}

#[test]
fn a_stop_becomes_durable_without_the_tables_that_it_only_tidies_up() {
    for sql in [
        "DROP TABLE sessions",
        "DROP TABLE grants",
        "DROP TABLE leases",
        "CREATE UNIQUE INDEX one ON sessions(revoked) WHERE revoked = 1",
    ] {
        let h = H::new();
        h.session(ANALYST);
        h.session(ANALYST);
        h.edit(sql);
        h.halt();
        assert_eq!(h.state(), (true, false), "{sql}");
        assert_ne!(h.resume("resume.one"), "allowed", "{sql}");
    }
}

#[test]
fn withdrawing_a_session_works_on_damaged_tables_too_and_then_halts_everything() {
    for sql in ["DROP TABLE leases", "CREATE UNIQUE INDEX one ON sessions(revoked) WHERE revoked = 1"] {
        let h = H::new();
        let other = h.session(ANALYST);
        h.broker().revoke_session(&other.session_ref, "owner-1").unwrap();
        let (s, _, g) = h.running();
        h.edit(sql);
        h.broker().revoke_session(&s.session_ref, "owner-1").unwrap();
        assert!(h.broker().check(&g).is_some() && h.a().meta().unwrap().halted, "{sql}");
    }
}

#[test]
fn a_withdrawal_that_a_trigger_skips_without_an_error_is_noticed() {
    let skip = |on: &str, table: &str| format!("CREATE TRIGGER skip BEFORE {on} ON {table} BEGIN SELECT RAISE(IGNORE); END");
    let halted = |h: &H| h.a().meta().unwrap().halted;
    for table in ["sessions", "grants"] {
        let h = H::new();
        let (s, _, g) = h.running();
        h.edit(&skip("UPDATE", table));
        h.broker().revoke_session(&s.session_ref, "owner-1").unwrap();
        assert!(h.broker().check(&g).is_some() && halted(&h), "{table}");
    }
    for sql in [
        skip("INSERT", "revoked"),
        "CREATE TRIGGER no BEFORE INSERT ON revoked BEGIN SELECT RAISE(ABORT, 'no'); END".into(),
    ] {
        let h = H::new();
        h.edit_anchor(&sql);
        h.broker().revoke("actor", "agent-a", "owner-1", "left").unwrap();
        assert!(h.a().is_revoked("actor", "agent-a").unwrap() && halted(&h), "{sql}");
    }
    // Leases and grants too: one is skipped, the other breaks a rule.
    let h = H::new();
    let s = h.session(ANALYST);
    h.edit(&format!(
        "INSERT INTO leases VALUES ('wt', 'agent-a', '{}', 'b', 1, 1, 9999999999999, 'active')",
        s.session_ref
    ));
    h.edit(&skip("UPDATE", "leases"));
    h.broker().revoke_session(&s.session_ref, "owner-1").unwrap();
    assert_eq!((h.text("SELECT state FROM leases").as_str(), halted(&h)), ("released", true));
    let h = H::new();
    let s = h.session(ANALYST);
    for _ in 0..2 {
        assert_eq!(h.ask(&h.read(&s)), "allowed");
    }
    h.edit("CREATE UNIQUE INDEX one ON grants(state) WHERE state = 'revoked'");
    h.broker().revoke_session(&s.session_ref, "owner-1").unwrap();
    assert!(halted(&h));
    // A rule in the table stays. Then nobody hears that the withdrawal worked.
    let h = H::new();
    h.edit_anchor("ALTER TABLE revoked RENAME TO r2; CREATE TABLE revoked (kind TEXT NOT NULL CHECK (kind <> 'actor'), id TEXT NOT NULL, reason TEXT NOT NULL, revoked_at INTEGER NOT NULL, PRIMARY KEY (kind, id))");
    assert_eq!(
        h.broker().revoke("actor", "agent-a", "owner-1", "left").unwrap_err().code(),
        "authority_unavailable"
    );
    assert!(!h.a().is_revoked("actor", "agent-a").unwrap());
}

#[test]
fn a_withdrawal_on_damaged_tables_that_cannot_halt_says_so() {
    let h = H::new();
    h.session(ANALYST);
    // The update of the halt breaks a rule that tells SQLite to skip it silently.
    h.edit(
        "DROP TABLE audit; CREATE TABLE m2 (id INTEGER PRIMARY KEY, schema_version INTEGER, generation INTEGER, epoch INTEGER, halted INTEGER UNIQUE ON CONFLICT IGNORE, last_seen_ms INTEGER);
        INSERT INTO m2 SELECT * FROM meta; INSERT INTO m2 SELECT 2, schema_version, generation, epoch, 1, last_seen_ms FROM meta; DROP TABLE meta; ALTER TABLE m2 RENAME TO meta",
    );
    assert_eq!(
        h.broker().revoke("actor", "agent-a", "owner-1", "left").unwrap_err().code(),
        "authority_unavailable"
    );
    assert_eq!(
        h.open_as("agent-a", ANALYST, "task-1"),
        Err("authority_unavailable"),
        "nothing works on such tables"
    );
}
