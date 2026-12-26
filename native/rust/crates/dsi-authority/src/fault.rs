//! What can go wrong inside the authority. Every fault is a refusal outside.
use dsi_contracts::error::{DsiError, Kind};
use rusqlite::Error as Sql;

#[derive(Debug)]
/// Why something did not work.
pub enum Fault {
    /// A rule said no.
    Deny(&'static str),
    /// The authority itself cannot or must not go on.
    Authority(&'static str),
    /// A write or a read-back shows that somebody changed the tables or their rules.
    Tables,
    /// The store reported an error.
    Sql(Sql),
    /// The file system reported an error.
    Io(std::io::Error),
}
/// The result of a step that can fail with a [`Fault`].
pub type Result<T> = std::result::Result<T, Fault>;

impl From<Sql> for Fault {
    fn from(e: Sql) -> Self {
        Fault::Sql(e)
    }
}
impl From<std::io::Error> for Fault {
    fn from(e: std::io::Error) -> Self {
        Fault::Io(e)
    }
}
impl From<DsiError> for Fault {
    fn from(e: DsiError) -> Self {
        Fault::Authority(dsi_policy::denials::known(&e.code).unwrap_or("authority_unavailable"))
    }
}

/// The extended result code of SQLite.
pub(crate) fn sqlite_code(e: &Sql) -> Option<i32> {
    e.sqlite_error().map(|x| x.extended_code)
}

impl Fault {
    fn sqlite(&self) -> Option<i32> {
        match self {
            Fault::Sql(e) => sqlite_code(e),
            _ => None,
        }
    }
    /// About the tables or their content, not about a lock, the disk or the permissions.
    pub(crate) fn tables_unusable(&self) -> bool {
        match self {
            Fault::Tables => true,
            Fault::Sql(Sql::FromSqlConversionFailure(..) | Sql::IntegralValueOutOfRange(..) | Sql::InvalidColumnType(..)) => true,
            _ => self.sqlite().is_some_and(|c| [1, 11, 20, 26].contains(&(c & 0xff)) || c == 1811),
        }
    }
    pub(crate) fn is_constraint(&self) -> bool {
        self.sqlite().is_some_and(|c| c & 0xff == 19)
    }
    /// A full or failing disk is not a damaged file, and the operator does something else about it.
    pub(crate) fn while_opening(self) -> Fault {
        let code = match &self {
            Fault::Authority(_) => return self,
            Fault::Io(e) if e.kind() == std::io::ErrorKind::StorageFull => "disk_full",
            Fault::Io(_) => "authority_unavailable",
            _ => match self.sqlite().map(|c| c & 0xff) {
                Some(5) => "authority_busy",
                Some(13) => "disk_full",
                Some(10 | 14) => "authority_unavailable",
                _ => "authority_corrupt",
            },
        };
        Fault::Authority(code)
    }
    /// A code that is safe to show. Everything without one is `authority_unavailable`.
    pub fn code(&self) -> &'static str {
        match self {
            Fault::Deny(c) | Fault::Authority(c) => c,
            _ => "authority_unavailable",
        }
    }
}

/// The kind follows from the code, so the exit code does too.
pub fn error(code: &'static str) -> DsiError {
    let has = |l: &[&str]| l.iter().any(|x| code.contains(x));
    let kind = if has(&["rolled_back", "schema", "not_current"]) {
        Kind::Drift
    } else if has(&["missing", "corrupt", "broken", "disk", "unavailable"]) {
        Kind::Unavailable
    } else {
        Kind::Refused
    };
    DsiError::new(kind, code)
}
impl From<Fault> for DsiError {
    fn from(f: Fault) -> Self {
        error(f.code())
    }
}
