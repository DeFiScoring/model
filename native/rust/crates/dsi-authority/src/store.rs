//! Durable state of the authority: sessions, grants, used approvals, budgets,
//! leases, revocations and the audit chain.
//!
//! Two SQLite files are committed in ONE transaction:
//! - `<dir>/authority.sqlite`: everything. It may be backed up and restored.
//! - `<anchor>/anchor.sqlite`: the floors that must never go backwards, which
//!   are generation, epoch, fencing token and revocations.
//!
//! Restoring an old `authority.sqlite` leaves its generation behind that of the
//! anchor, and [`Authority::open`] refuses it (`authority_rolled_back`).
//! Recovery is explicit ([`Authority::recover`]): it starts a new epoch, which
//! ends every session, grant, lease and unused approval of the restored copy,
//! and stays halted until a person resumes it. The anchor must not live in the
//! same backup set.
//!
//! The tables are those of the JavaScript authority, version 1. Either can open
//! what the other wrote. Both use the same locks and the same queue.
use crate::fault::{Fault, Result, sqlite_code};
use crate::side_files::{Queue, RefusalLog, pause, private_dir, random_hex};
use dsi_contracts::canonical;
use dsi_policy::shapes::hash;
use dsi_policy::shapes::{as_count, is_count};
use rusqlite::types::ToSql;
use rusqlite::{Connection, OpenFlags, OptionalExtension, Row};
use serde_json::{Value, json};
use std::cell::Cell;
use std::fs;
use std::os::unix::fs::{OpenOptionsExt, PermissionsExt};
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

/// The version of the tables.
pub const SCHEMA_VERSION: i64 = 1;
pub(crate) const ZERO: &str = "0000000000000000000000000000000000000000000000000000000000000000";
/// The file with the state.
pub const DB_FILE: &str = "authority.sqlite";
/// The file with the lowest state that is still believed. It belongs in another directory.
pub const ANCHOR_FILE: &str = "anchor.sqlite";
/// Exists only while somebody is stopping everything. A file needs no database lock, so it works at once however many
/// writers are waiting. Each request has its own file: finishing one stop must not end a later one.
const STOP_FILE: &str = "stopping";
const AUDIT_BATCH: usize = 500;
const BUSY: Duration = Duration::from_secs(10);

/// Between an authority and its migrated copy. No authority is stopped a million times.
const EPOCHS_APART: i64 = 1_000_000;

pub(crate) const DDL: &str = "
CREATE TABLE meta (id INTEGER PRIMARY KEY CHECK (id = 1), schema_version INTEGER NOT NULL, generation INTEGER NOT NULL, epoch INTEGER NOT NULL, halted INTEGER NOT NULL, last_seen_ms INTEGER NOT NULL);
CREATE TABLE sessions (token_hash TEXT PRIMARY KEY, session_ref TEXT NOT NULL UNIQUE, actor TEXT NOT NULL, role TEXT NOT NULL, duty TEXT NOT NULL, purpose TEXT NOT NULL, task_id TEXT NOT NULL, epoch INTEGER NOT NULL, expires_at INTEGER NOT NULL, revoked INTEGER NOT NULL DEFAULT 0, taint INTEGER NOT NULL DEFAULT 0, limits TEXT NOT NULL, used TEXT NOT NULL, reserved TEXT NOT NULL);
CREATE TABLE duties (task_id TEXT NOT NULL, actor TEXT NOT NULL, duty TEXT NOT NULL, PRIMARY KEY (task_id, actor, duty));
CREATE TABLE grants (grant_id TEXT PRIMARY KEY, session_ref TEXT NOT NULL, operation TEXT NOT NULL, tool_digest TEXT NOT NULL, binding TEXT NOT NULL, epoch INTEGER NOT NULL, expires_at INTEGER NOT NULL, state TEXT NOT NULL CHECK (state IN ('issued','redeemed','settled','revoked')), cost TEXT NOT NULL, lease_worktree TEXT, lease_token INTEGER);
CREATE TABLE approvals_used (approval_id TEXT PRIMARY KEY, binding TEXT NOT NULL, used_at INTEGER NOT NULL);
CREATE TABLE leases (worktree_id TEXT PRIMARY KEY, holder TEXT NOT NULL, session_ref TEXT NOT NULL, base_sha TEXT NOT NULL, fencing_token INTEGER NOT NULL, epoch INTEGER NOT NULL, expires_at INTEGER NOT NULL, state TEXT NOT NULL CHECK (state IN ('active','released')));
CREATE TABLE audit (seq INTEGER PRIMARY KEY, prev TEXT NOT NULL, body TEXT NOT NULL, hash TEXT NOT NULL);
CREATE TABLE anchor.floor (id INTEGER PRIMARY KEY CHECK (id = 1), generation INTEGER NOT NULL, epoch INTEGER NOT NULL, fence INTEGER NOT NULL, audit_seq INTEGER NOT NULL, audit_hash TEXT NOT NULL, last_seen_ms INTEGER NOT NULL);
CREATE TABLE anchor.revoked (kind TEXT NOT NULL, id TEXT NOT NULL, reason TEXT NOT NULL, revoked_at INTEGER NOT NULL, PRIMARY KEY (kind, id));
";
/// What can be withdrawn.
pub const REVOCABLE: [&str; 6] = ["actor", "signing-key", "tool-digest", "approval", "record", "record-digest"];

#[derive(Clone, Debug, PartialEq, Eq)]
/// The state of the authority.
pub struct Meta {
    /// Grows with every write.
    pub generation: i64,
    /// Grows with every halt and withdrawal. Older permissions end.
    pub epoch: i64,
    /// True while everything is stopped.
    pub halted: bool,
    /// The latest time that was seen.
    pub last_seen_ms: i64,
}
#[derive(Clone, Debug, PartialEq, Eq)]
/// What the anchor remembers.
pub struct Floor {
    /// Grows with every write.
    pub generation: i64,
    /// Grows with every halt and withdrawal. Older permissions end.
    pub epoch: i64,
    /// The highest fencing token.
    pub fence: i64,
    /// The number of the last entry.
    pub audit_seq: i64,
    /// The hash of the last entry.
    pub audit_hash: String,
    /// The latest time that was seen.
    pub last_seen_ms: i64,
}
#[derive(Clone, Debug)]
/// One entry of the audit.
pub struct Entry {
    /// Its number.
    pub seq: i64,
    /// The hash of the entry before.
    pub prev: String,
    /// Its text.
    pub body: String,
    /// The hash over the three above.
    pub hash: String,
}
impl Entry {
    fn read(r: &Row) -> rusqlite::Result<Self> {
        Ok(Self { seq: r.get("seq")?, prev: r.get("prev")?, body: r.get("body")?, hash: r.get("hash")? })
    }
    /// The body as a value.
    pub fn event(&self) -> Value {
        serde_json::from_str(&self.body).unwrap_or(Value::Null)
    }
    /// The name that answers refer to.
    pub fn id(&self) -> String {
        audit_id(self.seq, &self.hash)
    }
}
fn audit_id(seq: i64, hash: &str) -> String {
    format!("audit-{seq}-{}", hash.get(..12).unwrap_or(hash))
}
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
/// A place at which entries are missing.
pub struct Gap {
    /// The last entry before the gap.
    pub after: i64,
    /// How many are missing.
    pub lost: i64,
}
/// The result of a full check of the audit chain.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Chain {
    /// No entry was changed.
    Whole {
        /// The number of entries.
        length: i64,
        /// Places at which entries are missing, each with a record of the loss.
        gaps: Vec<Gap>,
    },
    /// The first entry that does not fit.
    BrokenAt(i64),
}
impl Chain {
    /// True when no entry is changed.
    pub fn ok(&self) -> bool {
        matches!(self, Chain::Whole { .. })
    }
    /// The form for reports.
    pub fn to_value(&self) -> Value {
        match self {
            Chain::Whole { length, gaps } => {
                json!({ "ok": true, "length": length, "gaps": gaps.iter().map(|g| json!({ "after": g.after, "lost": g.lost })).collect::<Vec<_>>() })
            }
            Chain::BrokenAt(at) => json!({ "ok": false, "at": at }),
        }
    }
}

/// How a write transaction treats a stop.
#[derive(Clone, Copy, Debug, Default)]
pub struct Mode {
    /// Only the halt itself, other withdrawals and records of what already happened go through while somebody is
    /// stopping everything.
    pub while_stopping: bool,
    /// The caller halts, so the halt is read back before the commit.
    pub halts: bool,
}
/// Refused while a stop is announced.
pub const NORMAL: Mode = Mode { while_stopping: false, halts: false };
/// Goes on during a stop, and ahead of others.
pub const URGENT: Mode = Mode { while_stopping: true, halts: false };
/// Stops everything, even when the tables are damaged.
pub const HALTS: Mode = Mode { while_stopping: true, halts: true };

/// Milliseconds since 1970, or None when the clock cannot be read.
pub type Clock = Box<dyn Fn() -> Option<i64> + Send>;
/// The clock of the host.
pub fn system_clock() -> Clock {
    Box::new(|| i64::try_from(std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).ok()?.as_millis()).ok())
}

#[derive(Clone, Debug)]
/// Where the two files are.
pub struct Dirs {
    /// The directory of the state.
    pub dir: PathBuf,
    /// The directory of the anchor.
    pub anchor: PathBuf,
}
impl Dirs {
    /// Both directories.
    pub fn new(dir: impl Into<PathBuf>, anchor: impl Into<PathBuf>) -> Self {
        Self { dir: dir.into(), anchor: anchor.into() }
    }
}

fn attach(d: &Dirs, create: bool) -> Result<Connection> {
    // No URI form: a folder name must never carry options.
    let mut flags = OpenFlags::SQLITE_OPEN_READ_WRITE | OpenFlags::SQLITE_OPEN_NO_MUTEX;
    if create {
        flags |= OpenFlags::SQLITE_OPEN_CREATE;
    }
    let db = Connection::open_with_flags(d.dir.join(DB_FILE), flags)?;
    db.set_prepared_statement_cache_capacity(128);
    db.busy_timeout(BUSY)?;
    // Rollback-journal mode, not WAL: SQLite commits attached files atomically only in rollback-journal mode.
    db.execute_batch("PRAGMA journal_mode = DELETE; PRAGMA synchronous = FULL; PRAGMA trusted_schema = OFF;")?;
    let anchor = d.anchor.join(ANCHOR_FILE);
    db.execute("ATTACH DATABASE ? AS anchor", [anchor.to_str().ok_or(Fault::Authority("anchor_missing"))?])?;
    db.execute_batch("PRAGMA anchor.journal_mode = DELETE; PRAGMA anchor.synchronous = FULL;")?;
    Ok(db)
}

/// Runs a statement without waiting for a lock. False when somebody holds it.
fn at_once(db: &Connection, f: impl FnOnce(&Connection) -> Result<()>) -> Result<bool> {
    db.busy_timeout(Duration::ZERO)?;
    let r = f(db);
    db.busy_timeout(BUSY)?;
    match r {
        Ok(()) => Ok(true),
        Err(Fault::Sql(e)) if sqlite_code(&e) == Some(5) => Ok(false),
        Err(e) => Err(e),
    }
}

/// Reads that belong together. Without this, another process can commit between two of them.
fn snapshot<T>(db: &Connection, f: impl FnOnce() -> Result<T>) -> Result<T> {
    // The lock is taken here, in short steps. SQLite's own waiting grows to 100 ms and then keeps missing its chance.
    let begin = Instant::now();
    let lock = |db: &Connection| {
        db.execute_batch("BEGIN")?;
        let r = db.query_row("SELECT 1 FROM main.meta, anchor.floor", [], |_| Ok(())).optional();
        if r.is_err() {
            db.execute_batch("ROLLBACK")?;
        }
        r?;
        Ok(())
    };
    while !at_once(db, lock)? {
        if begin.elapsed() >= BUSY {
            return Err(Fault::Authority("authority_busy"));
        }
        pause(1);
    }
    let out = f();
    // SQLite may have rolled back already.
    let _ = db.execute_batch("ROLLBACK");
    out
}

fn meta(db: &Connection) -> Result<Meta> {
    let read = |r: &Row| Ok(Meta { generation: r.get(0)?, epoch: r.get(1)?, halted: r.get::<_, i64>(2)? != 0, last_seen_ms: r.get(3)? });
    Ok(db.prepare_cached("SELECT generation, epoch, halted, last_seen_ms FROM main.meta")?.query_row([], read)?)
}
fn floor(db: &Connection) -> Result<Floor> {
    let read =
        |r: &Row| Ok(Floor { generation: r.get(0)?, epoch: r.get(1)?, fence: r.get(2)?, audit_seq: r.get(3)?, audit_hash: r.get(4)?, last_seen_ms: r.get(5)? });
    Ok(db.prepare_cached("SELECT generation, epoch, fence, audit_seq, audit_hash, last_seen_ms FROM anchor.floor")?.query_row([], read)?)
}

fn check_state(db: &Connection) -> Result<()> {
    for s in ["main", "anchor"] {
        let r: String = db.query_row(&format!("PRAGMA {s}.integrity_check"), [], |r| r.get(0))?;
        if r != "ok" {
            return Err(Fault::Authority("authority_corrupt"));
        }
    }
    let version: i64 = db.query_row("SELECT schema_version FROM main.meta", [], |r| r.get(0))?;
    let (m, f) = (meta(db)?, floor(db)?);
    if version != SCHEMA_VERSION {
        return Err(Fault::Authority("authority_schema"));
    }
    if m.generation < f.generation || m.epoch < f.epoch {
        return Err(Fault::Authority("authority_rolled_back"));
    }
    // Both files commit together, so the database can only be ahead when the anchor itself was replaced by an older copy.
    if m.generation > f.generation || m.epoch > f.epoch {
        return Err(Fault::Authority("anchor_rolled_back"));
    }
    Ok(())
}

/// One entry of the chain after `prev` and `seq`. Gives the lost entries before it, or None when it does not fit.
fn follows(r: &Entry, prev: &str, seq: i64) -> Option<i64> {
    if r.prev != prev || hash(&format!("{}\n{}\n{}", r.seq, r.prev, r.body)) != r.hash {
        return None;
    }
    let b = r.event();
    // Somebody changed the entries before `audit.broken`. Nothing after it makes that good.
    if !b.is_object() || b["event"] == "audit.broken" {
        return None;
    }
    if r.seq == seq + 1 {
        return Some(0);
    }
    // Only a recovery entry may follow a gap, and it states the size.
    let lost = r.seq.checked_sub(seq)?.checked_sub(1)?;
    (b["event"] == "recovered" && as_count(&b["lost_audit_entries"]) == Some(lost) && lost > 0).then_some(lost)
}

/// Entries outside the numbers that the anchor knows. This module never writes any. Compared inside SQL: a value that
/// somebody planted may not be a number here.
fn foreign_entries(db: &Connection) -> Result<i64> {
    let sql = "SELECT COUNT(*) FROM main.audit, anchor.floor f WHERE seq < 1 OR seq > f.audit_seq";
    Ok(db.prepare_cached(sql)?.query_row([], |r| r.get(0))?)
}
/// The newest entry is not the one that the anchor remembers. The next entry would hide that, so it is asked before.
fn audit_head_changed(db: &Connection) -> Result<bool> {
    let sql = "SELECT COALESCE((SELECT MAX(seq) FROM main.audit), 0) IS NOT f.audit_seq OR COALESCE((SELECT MIN(seq) FROM main.audit) < 1, 0)
        OR COALESCE((SELECT hash FROM main.audit ORDER BY seq DESC LIMIT 1), ?) IS NOT f.audit_hash FROM anchor.floor f";
    Ok(db.prepare_cached(sql)?.query_row([ZERO], |r| r.get(0))?)
}

/// Runs a write that no rule of this module can refuse. If a constraint does, somebody added it. Everywhere else such
/// an error can come from a request, and a request must never look like damage.
fn unruled<T>(r: Result<T>) -> Result<T> {
    r.map_err(|e| if e.is_constraint() { Fault::Tables } else { e })
}

fn append_audit(db: &Connection, event: &Value, force_seq: Option<i64>) -> Result<String> {
    let last = db
        .prepare_cached("SELECT seq, hash FROM main.audit ORDER BY seq DESC LIMIT 1")?
        .query_row([], |r| Ok((r.get::<_, i64>(0)?, r.get::<_, String>(1)?)))
        .optional()?;
    let (last_seq, prev) = last.unwrap_or((0, ZERO.to_owned()));
    let seq = force_seq.unwrap_or(last_seq + 1);
    let body = canonical(event)?;
    let hash = hash(&format!("{seq}\n{prev}\n{body}"));
    unruled((|| Ok(db.prepare_cached("INSERT INTO main.audit VALUES (?, ?, ?, ?)")?.execute((seq, &prev, &body, &hash))?))())?;
    db.prepare_cached("UPDATE anchor.floor SET audit_seq = ?, audit_hash = ?")?.execute((seq, &hash))?;
    Ok(audit_id(seq, &hash))
}

/// Writes one stop request. Needs no usable authority, only the folder of the anchor.
pub fn announce_stop(anchor: &Path) -> std::io::Result<()> {
    let f = anchor.join(format!("{STOP_FILE}-{}", random_hex(8)?));
    fs::OpenOptions::new().write(true).create_new(true).mode(0o600).open(f).map(|_| ())
}
/// The open stop requests. A folder that cannot be read counts as one.
pub fn stops(anchor: &Path) -> Vec<String> {
    let list = || -> std::io::Result<Vec<String>> {
        let mut out = vec![];
        for e in fs::read_dir(anchor)? {
            let name = e?.file_name().to_string_lossy().into_owned();
            if name.starts_with(STOP_FILE) {
                out.push(name);
            }
        }
        Ok(out)
    };
    list().unwrap_or_else(|_| vec!["unreadable".to_owned()])
}

/// The durable state. Every change is one transaction over both files.
pub struct Authority {
    db: Connection,
    clock: Clock,
    dirs: Dirs,
    queue: Queue,
    refused: RefusalLog,
    inside: Cell<bool>,
    reading: Cell<bool>,
    without_audit: Cell<bool>,
    /// A write that contains this text finds the disk full.
    #[cfg(test)]
    full: Cell<Option<&'static str>>,
    /// Happens once, right after the next transaction.
    #[cfg(test)]
    after: Cell<Option<fn(&Authority)>>,
}

/// Resets what a transaction has set, also when it ends early.
struct Inside<'a>(&'a Authority);
impl<'a> Inside<'a> {
    fn enter(a: &'a Authority, reading: bool, without_audit: bool) -> Self {
        a.inside.set(true);
        a.reading.set(reading);
        a.without_audit.set(without_audit);
        Self(a)
    }
}
impl Drop for Inside<'_> {
    fn drop(&mut self) {
        self.0.inside.set(false);
        self.0.reading.set(false);
        self.0.without_audit.set(false);
    }
}

impl Authority {
    fn with(db: Connection, dirs: &Dirs, clock: Clock) -> Self {
        Self {
            db,
            clock,
            queue: Queue(dirs.anchor.join("waiting")),
            refused: RefusalLog::new(&dirs.anchor, "refused"),
            dirs: dirs.clone(),
            inside: Cell::new(false),
            reading: Cell::new(false),
            without_audit: Cell::new(false),
            #[cfg(test)]
            full: Cell::new(None),
            #[cfg(test)]
            after: Cell::new(None),
        }
    }

    /// Makes a new authority. It never replaces one.
    pub fn create(dirs: &Dirs, clock: Clock) -> Result<Self> {
        for d in [&dirs.dir, &dirs.anchor] {
            private_dir(d)?;
        }
        if fs::canonicalize(&dirs.dir)? == fs::canonicalize(&dirs.anchor)? {
            return Err(Fault::Authority("anchor_not_separate"));
        }
        let there = |f: PathBuf| fs::symlink_metadata(f).is_ok();
        if there(dirs.dir.join(DB_FILE)) || there(dirs.anchor.join(ANCHOR_FILE)) {
            return Err(Fault::Authority("authority_exists"));
        }
        for d in [&dirs.dir, &dirs.anchor] {
            fs::set_permissions(d, fs::Permissions::from_mode(0o700))?;
        }
        let now = clock().filter(|t| is_count(*t)).ok_or(Fault::Authority("clock_invalid"))?;
        let db = attach(dirs, true)?;
        db.execute_batch("BEGIN IMMEDIATE")?;
        db.execute_batch(DDL)?;
        db.execute("INSERT INTO meta VALUES (1, ?, 1, 1, 0, ?)", [SCHEMA_VERSION, now])?;
        db.execute("INSERT INTO anchor.floor VALUES (1, 1, 1, 0, 0, ?, ?)", (ZERO, now))?;
        db.execute_batch("COMMIT")?;
        Ok(Self::with(db, dirs, clock))
    }

    fn files_there(dirs: &Dirs) -> Result<()> {
        if !dirs.dir.join(DB_FILE).exists() {
            return Err(Fault::Authority("authority_missing"));
        }
        if !dirs.anchor.join(ANCHOR_FILE).exists() {
            return Err(Fault::Authority("anchor_missing"));
        }
        Ok(())
    }

    /// Opens an existing authority. A missing or older file is refused.
    pub fn open(dirs: &Dirs, clock: Clock) -> Result<Self> {
        Self::files_there(dirs)?;
        for d in [&dirs.dir, &dirs.anchor] {
            if fs::metadata(d)?.permissions().mode() & 0o077 != 0 {
                return Err(Fault::Authority("authority_permissions"));
            }
        }
        let open = || {
            let db = attach(dirs, false)?;
            snapshot(&db, || check_state(&db))?;
            Ok(db)
        };
        // A held lock is no damage. The advice for a damaged file is to restore a backup.
        let db = open().map_err(Fault::while_opening)?;
        Ok(Self::with(db, dirs, clock))
    }

    /// Accepts a restored `authority.sqlite` under the surviving anchor. Everything that carried authority is dropped.
    /// The audit history and the record of used approvals stay. The result is halted. Gives the number of lost entries.
    pub fn recover(dirs: &Dirs, clock: Clock) -> Result<(Self, i64)> {
        Self::recover_after(dirs, clock, 1)
    }
    /// The same for a copy whose original stays where it is. The epoch goes so far ahead that a signature for one of the
    /// two never counts at the other.
    pub fn recover_apart(dirs: &Dirs, clock: Clock) -> Result<(Self, i64)> {
        Self::recover_after(dirs, clock, EPOCHS_APART)
    }
    fn recover_after(dirs: &Dirs, clock: Clock, epochs: i64) -> Result<(Self, i64)> {
        Self::files_there(dirs)?;
        for d in [&dirs.dir, &dirs.anchor] {
            fs::set_permissions(d, fs::Permissions::from_mode(0o700))?;
        }
        let (db, lost) = Self::recover_files(dirs, &clock, epochs).map_err(Fault::while_opening)?;
        Ok((Self::with(db, dirs, clock), lost))
    }
    fn recover_files(dirs: &Dirs, clock: &Clock, epochs: i64) -> Result<(Connection, i64)> {
        let broken = || Fault::Authority("audit_broken");
        let db = attach(dirs, false)?;
        match snapshot(&db, || check_state(&db)) {
            Ok(()) | Err(Fault::Authority("authority_rolled_back")) => {}
            Err(e) => return Err(e),
        }
        // Closing the connection rolls back whatever does not get to the commit.
        db.execute_batch("BEGIN IMMEDIATE")?;
        let (m, f) = (meta(&db)?, floor(&db)?);
        let generation = m.generation.max(f.generation) + 1;
        let epoch = m.epoch.max(f.epoch).checked_add(epochs).filter(|e| is_count(*e)).ok_or(Fault::Authority("authority_corrupt"))?;
        let seen = m.last_seen_ms.max(f.last_seen_ms);
        db.execute_batch(
            "UPDATE sessions SET revoked = 1; UPDATE grants SET state = 'revoked' WHERE state IN ('issued','redeemed'); UPDATE leases SET state = 'released';",
        )?;
        db.execute("UPDATE meta SET generation = ?, epoch = ?, halted = 1, last_seen_ms = ?", [generation, epoch, seen])?;
        db.execute("UPDATE anchor.floor SET generation = ?, epoch = ?, last_seen_ms = ?", [generation, epoch, seen])?;
        let (mut prev, mut seq) = (ZERO.to_owned(), 0);
        {
            let mut s = db.prepare("SELECT * FROM main.audit WHERE seq BETWEEN 1 AND ? ORDER BY seq")?;
            for r in s.query_map([f.audit_seq], Entry::read)? {
                let r = r?;
                follows(&r, &prev, seq).ok_or_else(broken)?;
                (prev, seq) = (r.hash, r.seq);
            }
        }
        // The same length with other entries, or more than the anchor knows, is no older copy.
        if foreign_entries(&db)? > 0 || (seq == f.audit_seq && prev != f.audit_hash) {
            return Err(broken());
        }
        let lost = f.audit_seq - seq;
        // Only an older copy may miss entries. This one is as new as the anchor, so somebody removed them.
        if lost > 0 && m.generation >= f.generation {
            return Err(broken());
        }
        let at = clock().filter(|t| is_count(*t)).unwrap_or(0).max(seen);
        let e = json!({ "at": at, "event": "recovered", "code": "recovered", "lost_audit_entries": lost, "prior_audit_hash": f.audit_hash });
        append_audit(&db, &e, Some(f.audit_seq + 1))?;
        if !meta(&db)?.halted {
            return Err(Fault::Authority("authority_corrupt"));
        }
        db.execute_batch("COMMIT")?;
        Ok((db, lost))
    }

    /// Where the files are.
    pub fn dirs(&self) -> &Dirs {
        &self.dirs
    }
    /// What an operator needs to see beside the status of the ledger. No payload, path or token.
    pub fn overview(&self) -> Result<Value> {
        let mut out = self.read(|| {
            let m = self.meta()?;
            let n = |sql: &str| Ok::<i64, Fault>(self.get(sql, &[&m.epoch, &m.last_seen_ms], |r| r.get(0))?.unwrap_or(0));
            let open = self.all("SELECT cost FROM grants WHERE state != 'settled'", &[], |r| r.get::<_, String>(0))?;
            // Work that never reported its use stays charged in full until a person looks at it.
            let mut unsettled = json!({ "grants": open.len(), "calls": 0, "bytes": 0, "tokens": 0, "wall_ms": 0 });
            for cost in &open {
                let cost = dsi_contracts::json::parse(cost.as_bytes())?;
                for k in ["calls", "bytes", "tokens", "wall_ms"] {
                    let sum = as_count(&unsettled[k]).zip(as_count(&cost[k])).and_then(|(a, b)| a.checked_add(b));
                    unsettled[k] = sum.ok_or(Fault::Tables)?.into();
                }
            }
            Ok(json!({
                "halted": m.halted, "epoch": m.epoch, "generation": m.generation,
                // More than a few seconds: the clock of this host ran ahead before, and everything is refused.
                "clock_ahead_ms": self.now().map(|t| m.last_seen_ms.saturating_sub(t).max(0)),
                "sessions": n("SELECT COUNT(*) FROM sessions WHERE revoked = 0 AND epoch = ? AND expires_at > ?")?,
                "leases": n("SELECT COUNT(*) FROM leases WHERE state = 'active' AND epoch = ? AND expires_at > ?")?,
                "unsettled": unsettled,
            }))
        })?;
        out["stopping"] = self.stopping().into();
        out["refusals_not_in_audit"] = self.refusals_pending().into();
        out["audit"] = self.verify_audit()?.to_value();
        Ok(out)
    }
    /// The time of this host, or None when it is no usable number.
    pub fn now(&self) -> Option<i64> {
        (self.clock)().filter(|t| is_count(*t))
    }

    // ------------------------------------------------------------- reads
    pub(crate) fn get<T>(&self, sql: &str, p: &[&dyn ToSql], f: impl FnOnce(&Row) -> rusqlite::Result<T>) -> Result<Option<T>> {
        Ok(self.db.prepare_cached(sql)?.query_row(p, f).optional()?)
    }
    pub(crate) fn all<T>(&self, sql: &str, p: &[&dyn ToSql], f: impl FnMut(&Row) -> rusqlite::Result<T>) -> Result<Vec<T>> {
        let mut s = self.db.prepare_cached(sql)?;
        let rows = s.query_map(p, f)?.collect::<rusqlite::Result<Vec<T>>>()?;
        Ok(rows)
    }
    pub(crate) fn exists(&self, sql: &str, p: &[&dyn ToSql]) -> Result<bool> {
        Ok(self.get(sql, p, |_| Ok(()))?.is_some())
    }
    /// The state now.
    pub fn meta(&self) -> Result<Meta> {
        meta(&self.db)
    }
    /// What the anchor says now.
    pub fn floor(&self) -> Result<Floor> {
        floor(&self.db)
    }
    /// Several reads of one moment. Inside a write transaction they already are.
    pub fn read<T>(&self, f: impl FnOnce() -> Result<T>) -> Result<T> {
        if self.inside.get() {
            return f();
        }
        snapshot(&self.db, || {
            let _g = Inside::enter(self, true, false);
            f()
        })
    }
    /// Both files belong to one moment. Another process may have replaced one since they were opened.
    pub(crate) fn same_moment(&self) -> Result<Meta> {
        let (m, f) = (self.meta()?, self.floor()?);
        if m.generation == f.generation && m.epoch == f.epoch { Ok(m) } else { Err(Fault::Authority("authority_rolled_back")) }
    }

    // ------------------------------------------------------------- stops
    /// True from the moment somebody asks for a stop until the halt is durable. A stop that died halfway leaves it true.
    pub fn stopping(&self) -> bool {
        !self.stops().is_empty()
    }
    /// The announced stops.
    pub fn stops(&self) -> Vec<String> {
        stops(&self.dirs.anchor)
    }
    /// Stops new work at once, without waiting for the lock.
    pub fn announce_stop(&self) -> std::io::Result<()> {
        announce_stop(&self.dirs.anchor)
    }
    /// Only after the halt has committed, and only for the requests that were there before it.
    pub(crate) fn end_stop(&self, stops: &[String]) {
        for n in stops {
            // One that stays keeps everything refused.
            let _ = fs::remove_file(self.dirs.anchor.join(n));
        }
    }

    /// Remembers a refusal that could not go into the audit, because a stop is announced and nothing may wait.
    pub(crate) fn note_refusal(&self, mut entry: Value) {
        entry["at"] = json!(self.now().unwrap_or(0));
        self.refused.note(&entry);
    }
    /// True when refusals wait to be put into the audit.
    pub fn refusals_pending(&self) -> bool {
        self.refused.pending()
    }
    /// Takes those refusals into the audit, each batch once, also after a crash halfway.
    pub fn record_refusals(&self) -> Result<()> {
        self.refused.take(|file, read| {
            self.tx(URGENT, |_, m| {
                // Asked in the same transaction, because another process can take over the same file. Its name is random.
                let bodies = self.all("SELECT body FROM main.audit WHERE instr(body, ?) > 0", &[&file], |r| r.get::<_, String>(0))?;
                let before = bodies.iter().filter_map(|b| serde_json::from_str::<Value>(b).ok());
                let before: Vec<i64> = before.filter(|b| b["event"] == "stop.refusals" && b["batch"] == file).filter_map(|b| as_count(&b["until"])).collect();
                let b = read(before.iter().copied().max().unwrap_or(0).unsigned_abs())?;
                if before.contains(&b.until.try_into().unwrap_or(-1)) {
                    return Ok(b.until);
                }
                // The lines come from a file that nothing protects. So each keeps its own name for the event and can never
                // pose as an entry of this module, such as a recovery.
                for e in &b.entries {
                    let mut own = e.clone();
                    own["refused_event"] = e["event"].as_str().unwrap_or_default().chars().take(64).collect::<String>().into();
                    own["refused_at"] = e["at"].clone();
                    own["event"] = "stop.refused".into();
                    own["at"] = m.last_seen_ms.into();
                    own["during_stop"] = true.into();
                    self.audit(own)?;
                }
                self.audit(json!({
                    "at": m.last_seen_ms, "event": "stop.refusals", "batch": file, "until": b.until, "entries": b.entries.len(),
                    "unreadable": b.unreadable, "only_counted": b.only_counted, "only_counted_is_exact": b.exact, "code": "recorded",
                }))?;
                Ok(b.until)
            })
        })
    }

    // ------------------------------------------------------------- writes
    /// One write transaction over both files. `f` receives the time of this host and the state before it. It can run
    /// twice, but only one run is ever committed.
    pub fn tx<T>(&self, mode: Mode, mut f: impl FnMut(Option<i64>, &Meta) -> Result<T>) -> Result<T> {
        match self.once(mode, false, &mut f) {
            // Somebody changed the tables themselves. A stop or withdrawal must not depend on that, so it goes on without them.
            Err(e) if mode.while_stopping && e.tables_unusable() => self.once(mode, true, &mut f),
            r => r,
        }
    }
    fn once<T>(&self, mode: Mode, without_audit: bool, f: &mut impl FnMut(Option<i64>, &Meta) -> Result<T>) -> Result<T> {
        if self.inside.get() {
            return Err(Fault::Authority("nested_transaction"));
        }
        if !mode.while_stopping && self.stopping() {
            return Err(Fault::Authority("halted"));
        }
        // Whoever stops, withdraws or records goes first.
        let lock = || at_once(&self.db, |db| Ok(db.execute_batch("BEGIN IMMEDIATE")?));
        if !self.queue.take(BUSY, mode.while_stopping, lock)? {
            return Err(Fault::Authority("authority_busy"));
        }
        let _g = Inside::enter(self, false, without_audit);
        let out = self.body(mode, without_audit, f).and_then(|x| {
            self.db.execute_batch("COMMIT")?;
            Ok(x)
        });
        if out.is_err() {
            // SQLite may have rolled back already.
            let _ = self.db.execute_batch("ROLLBACK");
        }
        #[cfg(test)]
        if let Some(f) = self.after.take() {
            f(self);
        }
        out
    }
    fn body<T>(&self, mode: Mode, without_audit: bool, f: &mut impl FnMut(Option<i64>, &Meta) -> Result<T>) -> Result<T> {
        let m = self.same_moment()?;
        // The wait for the lock can be long. Ask again.
        if !mode.while_stopping && self.stopping() {
            return Err(Fault::Authority("halted"));
        }
        if without_audit {
            // This module has no triggers. The anchor gets a digest that no entry has, so nobody can work or resume again
            // on this state. Only an older copy can be restored, and it will show a lost entry.
            for at in ["main", "anchor"] {
                let sql = format!("SELECT name FROM {at}.sqlite_master WHERE type = 'trigger'");
                for name in self.all(&sql, &[], |r| r.get::<_, String>(0))? {
                    self.db.execute_batch(&format!("DROP TRIGGER {at}.\"{}\"", name.replace('"', "\"\"")))?;
                }
            }
            self.run("UPDATE meta SET halted = 1", &[])?;
            self.run("UPDATE anchor.floor SET audit_seq = audit_seq + 1, audit_hash = 'audit-unusable'", &[])?;
        } else if self.head_changed(mode)? {
            if !mode.while_stopping {
                return Err(Fault::Authority("audit_broken"));
            }
            self.mark_broken(&m)?;
        }
        let out = f(self.now(), &m)?;
        self.run("UPDATE meta SET generation = generation + 1", &[])?;
        self.run("UPDATE anchor.floor SET generation = generation + 1", &[])?;
        // Read back, so that nobody reports a halt that a trigger has undone.
        if (mode.halts || without_audit) && !self.meta()?.halted {
            return Err(Fault::Tables);
        }
        Ok(out)
    }
    fn head_changed(&self, mode: Mode) -> Result<bool> {
        match audit_head_changed(&self.db) {
            Err(e) if !mode.while_stopping && e.tables_unusable() => Ok(true),
            r => r,
        }
    }
    /// Stopping and withdrawing still work on a changed audit. The damage is written down for good, and everything halts.
    fn mark_broken(&self, m: &Meta) -> Result<()> {
        let f = self.floor()?;
        let foreign = foreign_entries(&self.db)?;
        self.run("UPDATE meta SET halted = 1", &[])?;
        if foreign > 0 {
            // Entries that this module did not write move aside. They stay for whoever investigates, and block nothing.
            self.db.execute_batch("CREATE TABLE IF NOT EXISTS main.audit_foreign (seq, prev, body, hash)")?;
            self.run("INSERT INTO main.audit_foreign SELECT * FROM main.audit WHERE seq < 1 OR seq > ?", &[&f.audit_seq])?;
            self.run("DELETE FROM main.audit WHERE seq < 1 OR seq > ?", &[&f.audit_seq])?;
        }
        let found: Option<i64> = self.db.query_row("SELECT MAX(seq) FROM main.audit", [], |r| r.get(0))?;
        let e = json!({
            "at": m.last_seen_ms, "event": "audit.broken", "expected_entry": f.audit_seq, "expected_hash": f.audit_hash,
            "found_entry": found.unwrap_or(0), "foreign_entries": foreign, "code": "halted",
        });
        append_audit(&self.db, &e, Some(f.audit_seq + 1)).map(|_| ())
    }

    pub(crate) fn run(&self, sql: &str, p: &[&dyn ToSql]) -> Result<usize> {
        if !self.inside.get() || self.reading.get() {
            return Err(Fault::Authority("write_outside_transaction"));
        }
        #[cfg(test)]
        if self.full.get().is_some_and(|x| sql.contains(x)) {
            return Err(rusqlite::Error::SqliteFailure(rusqlite::ffi::Error::new(13), None).into());
        }
        Ok(self.db.prepare_cached(sql)?.execute(p)?)
    }
    pub(crate) fn create_tables(&self, sql: &str) -> Result<()> {
        Ok(self.db.execute_batch(sql)?)
    }
    /// A write that a halt can do without. On damaged tables it is left out, once the transaction goes on without them and halts.
    pub(crate) fn tidy(&self, sql: &str, p: &[&dyn ToSql]) -> Result<()> {
        match unruled(self.run(sql, p)) {
            Err(e) if self.without_audit.get() && e.tables_unusable() => Ok(()),
            r => r.map(|_| ()),
        }
    }
    /// Reads back that a withdrawal took effect. A trigger or a rule that somebody added can skip a write without an
    /// error. The first time this counts as damage. If it is still not there after the triggers are gone, the caller
    /// gets the error.
    pub(crate) fn must(&self, holds: bool) -> Result<()> {
        if holds { Ok(()) } else { Err(Fault::Tables) }
    }
    /// None when the audit itself is unusable and somebody stops or withdraws all the same.
    pub fn audit(&self, event: Value) -> Result<Option<String>> {
        if !self.inside.get() || self.reading.get() {
            return Err(Fault::Authority("write_outside_transaction"));
        }
        if self.without_audit.get() {
            return Ok(None);
        }
        append_audit(&self.db, &event, None).map(Some)
    }
    pub(crate) fn observe_time(&self, t: i64) -> Result<()> {
        self.run("UPDATE meta SET last_seen_ms = MAX(last_seen_ms, ?)", &[&t])?;
        self.run("UPDATE anchor.floor SET last_seen_ms = MAX(last_seen_ms, ?)", &[&t])?;
        Ok(())
    }
    pub(crate) fn has_ledger(&self, table: &str) -> Result<bool> {
        self.exists("SELECT 1 FROM anchor.sqlite_master WHERE type = 'table' AND name = ?", &[&table])
    }
    /// Turns the remembered time back to `t`. Only for a clock that ran ahead, only while halted, and always with a new
    /// epoch, so that nothing that had expired or was used counts again. The caller has checked the signature.
    pub(crate) fn turn_back(&self, t: i64) -> Result<()> {
        if !self.meta()?.halted {
            return Err(Fault::Authority("not_halted"));
        }
        self.run("UPDATE meta SET last_seen_ms = ?", &[&t])?;
        self.run("UPDATE anchor.floor SET last_seen_ms = ?", &[&t])?;
        // The ledger keeps its records here. An open one waits for its own running time, not for the wrong year.
        if self.has_ledger("operations")? {
            let sql = "UPDATE anchor.operations SET deadline = MIN(deadline, ? + MAX(0, deadline - started_at)) WHERE state IN ('started', 'unknown')";
            self.run(sql, &[&t])?;
        }
        self.bump_epoch()
    }
    pub(crate) fn bump_epoch(&self) -> Result<()> {
        self.run("UPDATE meta SET epoch = epoch + 1", &[])?;
        self.run("UPDATE anchor.floor SET epoch = epoch + 1", &[])?;
        Ok(())
    }
    pub(crate) fn next_fence(&self) -> Result<i64> {
        self.run("UPDATE anchor.floor SET fence = fence + 1", &[])?;
        Ok(self.floor()?.fence)
    }
    /// True when this name is withdrawn.
    pub fn is_revoked(&self, kind: &str, id: &str) -> Result<bool> {
        self.exists("SELECT 1 FROM anchor.revoked WHERE kind = ? AND id = ?", &[&kind, &id])
    }
    /// Everything of this kind that is withdrawn.
    pub fn revoked(&self, kind: &str) -> Result<Vec<String>> {
        self.all("SELECT id FROM anchor.revoked WHERE kind = ? ORDER BY id", &[&kind], |r| r.get(0))
    }

    /// Recomputes the audit chain and compares its head with the anchor. It reads in batches and lets writers in
    /// between: entries are only ever added, so a part that was checked stays checked. The last batch and the anchor
    /// are read together. `row` sees every entry; `last` runs in the same moment as the comparison with the anchor.
    pub fn verify_audit_with(&self, mut row: impl FnMut(&Entry), mut last: impl FnMut() -> Result<()>) -> Result<Chain> {
        let (mut prev, mut seq, mut gaps) = (ZERO.to_owned(), 0, vec![]);
        loop {
            let done = self.read(|| {
                let sql = "SELECT * FROM main.audit WHERE seq > ? AND seq <= ? ORDER BY seq LIMIT ?";
                let rows = self.all(sql, &[&seq, &self.floor()?.audit_seq, &(AUDIT_BATCH as i64)], Entry::read)?;
                let n = rows.len();
                for r in rows {
                    let Some(lost) = follows(&r, &prev, seq) else {
                        return Ok(Some(Chain::BrokenAt(r.seq)));
                    };
                    if lost > 0 {
                        gaps.push(Gap { after: seq, lost });
                    }
                    row(&r);
                    (prev, seq) = (r.hash, r.seq);
                }
                if n == AUDIT_BATCH {
                    return Ok(None);
                }
                let f = self.floor()?;
                last()?;
                Ok(Some(if f.audit_seq == seq && f.audit_hash == prev && foreign_entries(&self.db)? == 0 {
                    Chain::Whole { length: seq, gaps: std::mem::take(&mut gaps) }
                } else {
                    Chain::BrokenAt(seq + 1)
                }))
            })?;
            if let Some(chain) = done {
                return Ok(chain);
            }
        }
    }
    /// Reads the whole audit and checks it.
    pub fn verify_audit(&self) -> Result<Chain> {
        self.verify_audit_with(|_| (), || Ok(()))
    }
}

#[cfg(test)]
#[path = "store_tests.rs"]
#[allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]
mod tests;
