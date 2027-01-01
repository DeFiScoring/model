//! Copies of the two files, and a comparison that looks at every row. Nothing here changes the files that it reads.
use crate::fault::{Fault, Result};
use crate::store::{ANCHOR_FILE, DB_FILE, Dirs};
use dsi_contracts::canonical::sha256;
use rusqlite::types::ValueRef;
use rusqlite::{Connection, OpenFlags};
use std::collections::{BTreeMap, BTreeSet};
use std::path::Path;
use std::time::Duration;

fn read_only(file: &Path) -> Result<Connection> {
    let db = Connection::open_with_flags(file, OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NO_MUTEX)?;
    db.busy_timeout(Duration::from_secs(10))?;
    db.execute_batch("PRAGMA trusted_schema = OFF")?;
    Ok(db)
}
fn copy(from: &Path, to: &Path) -> Result<()> {
    let to = to.to_str().ok_or(Fault::Authority("authority_unavailable"))?;
    // One read transaction, so running work cannot tear the copy.
    read_only(from).and_then(|db| Ok(db.execute("VACUUM INTO ?", [to]).map(|_| ())?)).map_err(Fault::while_opening)
}
/// Copies the state, without the anchor, into a folder that has none.
pub fn copy_state(dir: &Path, to: &Path) -> Result<()> {
    copy(&dir.join(DB_FILE), &to.join(DB_FILE))
}
/// Copies the anchor. Only for a migration: a backup never holds one.
pub fn copy_anchor(anchor: &Path, to: &Path) -> Result<()> {
    copy(&anchor.join(ANCHOR_FILE), &to.join(ANCHOR_FILE))
}

/// Every table of both files with a digest of each row. A table of the anchor is called `anchor.NAME`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Tables(pub BTreeMap<String, BTreeSet<String>>);
impl Tables {
    /// How many rows of `table` are here and not in the other.
    pub fn more_than(&self, other: &Self, table: &str) -> usize {
        let none = BTreeSet::new();
        self.0.get(table).unwrap_or(&none).difference(other.0.get(table).unwrap_or(&none)).count()
    }
    /// The number of rows and one digest for each table.
    pub fn summary(&self) -> BTreeMap<String, (usize, String)> {
        let one = |l: &BTreeSet<String>| (l.len(), sha256(l.iter().map(String::as_str).collect::<Vec<_>>().join("\n").as_bytes()));
        self.0.iter().map(|(k, l)| (k.clone(), one(l))).collect()
    }
}

fn row_digest(r: &rusqlite::Row, columns: usize) -> rusqlite::Result<String> {
    let mut bytes = vec![];
    for i in 0..columns {
        let (kind, b) = match r.get_ref(i)? {
            ValueRef::Null => (0, vec![]),
            ValueRef::Integer(n) => (1, n.to_be_bytes().to_vec()),
            ValueRef::Real(x) => (2, x.to_bits().to_be_bytes().to_vec()),
            ValueRef::Text(t) => (3, t.to_vec()),
            ValueRef::Blob(b) => (4, b.to_vec()),
        };
        bytes.push(kind);
        bytes.extend((b.len() as u64).to_be_bytes());
        bytes.extend(b);
    }
    Ok(sha256(&bytes))
}
type Schema = BTreeMap<String, String>;
/// Name and definition of everything in one file. White space does not count.
fn schema(db: &Connection, file: &str) -> Result<Schema> {
    let mut s = db.prepare(&format!("SELECT type, name, COALESCE(sql, '') FROM {file}.sqlite_master WHERE name NOT LIKE 'sqlite_autoindex_%'"))?;
    let l = s.query_map([], |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?, r.get::<_, String>(2)?)))?;
    l.map(|r| {
        let (kind, name, sql) = r?;
        Ok((format!("{kind} {name}"), sql.split_whitespace().collect::<Vec<_>>().join(" ")))
    })
    .collect()
}
/// What this version creates: the definitions of the state and of the anchor.
fn expected() -> Result<[Schema; 2]> {
    let db = Connection::open_in_memory()?;
    db.execute_batch("ATTACH DATABASE ':memory:' AS anchor")?;
    db.execute_batch(crate::store::DDL)?;
    db.execute_batch(crate::ledger::DDL)?;
    db.execute_batch(crate::ledger::SUBJECTS)?;
    Ok([schema(&db, "main")?, schema(&db, "anchor")?])
}

/// Reads every row of both files. Refuses a damaged file, and any table, index, view or trigger that this version does
/// not create itself. The files of the JavaScript version have the same definitions.
pub fn tables(dirs: &Dirs) -> Result<Tables> {
    let read = || {
        let mut out = BTreeMap::new();
        for ((file, prefix), want) in [(dirs.dir.join(DB_FILE), ""), (dirs.anchor.join(ANCHOR_FILE), "anchor.")].into_iter().zip(expected()?) {
            if !file.exists() {
                return Err(Fault::Authority(if prefix.is_empty() { "authority_missing" } else { "anchor_missing" }));
            }
            let db = read_only(&file)?;
            db.execute_batch("BEGIN")?;
            if db.query_row("PRAGMA integrity_check", [], |r| r.get::<_, String>(0))? != "ok" {
                return Err(Fault::Authority("authority_corrupt"));
            }
            for (name, sql) in schema(&db, "main")? {
                // Entries that a stop moved aside, see Authority::tx().
                let known = want.get(&name).is_some_and(|w| *w == sql) || (prefix.is_empty() && name == "table audit_foreign");
                if !known {
                    return Err(Fault::Authority("authority_schema"));
                }
                let Some(table) = name.strip_prefix("table ") else { continue };
                let mut s = db.prepare(&format!("SELECT * FROM {table}"))?;
                let n = s.column_count();
                out.insert(format!("{prefix}{table}"), s.query_map([], |r| row_digest(r, n))?.collect::<rusqlite::Result<_>>()?);
            }
        }
        Ok(Tables(out))
    };
    read().map_err(Fault::while_opening)
}
