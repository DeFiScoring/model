//! The options of the programs that a host starts, and the files that they name. Shared with `dsi-review`.
use dsi_contracts::error::{DsiError, Kind, Result, fail};
use dsi_contracts::json::parse;
use rustix::fs::{FileType, Mode, OFlags, fstat, open};
use serde_json::Value;
use std::collections::BTreeMap;
use std::fs::File;
use std::io::Read;
use std::path::{Path, PathBuf};

const MAX_FILE: u64 = 1_048_576;

fn unreadable<E>(_: E) -> DsiError {
    DsiError::new(Kind::Unavailable, "file_unreadable")
}
fn text(f: File) -> Result<Vec<u8>> {
    let mut out = vec![];
    f.take(MAX_FILE + 1).read_to_end(&mut out).map_err(unreadable)?;
    if out.len() as u64 > MAX_FILE { fail(Kind::Usage, "file_too_large") } else { Ok(out) }
}
/// JSON out of a file that the host named.
///
/// # Errors
/// `file_is_not_json`, with the reason of the parser.
pub fn json_of(bytes: &[u8]) -> Result<Value> {
    parse(bytes).map_err(|e| DsiError::with(Kind::Usage, "file_is_not_json", e.code))
}
/// A file that nobody but this user can read, and no link to one.
///
/// # Errors
/// `file_not_private` if others could read it.
pub fn private(path: &Path) -> Result<Vec<u8>> {
    // Without waiting, or a pipe would hold this program.
    let fd = open(path, OFlags::RDONLY | OFlags::NOFOLLOW | OFlags::CLOEXEC | OFlags::NONBLOCK, Mode::empty()).map_err(unreadable)?;
    let st = fstat(&fd).map_err(unreadable)?;
    let own = st.st_uid == rustix::process::geteuid().as_raw() && st.st_nlink == 1;
    if FileType::from_raw_mode(st.st_mode) != FileType::RegularFile || !own || st.st_mode & 0o077 != 0 {
        return fail(Kind::Refused, "file_not_private");
    }
    text(File::from(fd))
}

/// `--name value` pairs.
pub struct Options<'a> {
    values: BTreeMap<&'static str, Vec<&'a str>>,
    dir: &'a Path,
}
impl<'a> Options<'a> {
    /// Exactly the options `once`, each one once, and those in `many` as often as wanted. Relative paths start at `dir`.
    ///
    /// # Errors
    /// `command_usage` with this text for anything else.
    pub fn new(argv: &'a [String], once: &[&'static str], many: &[&'static str], dir: &'a Path, usage: &str) -> Result<Self> {
        let usage = || DsiError::with(Kind::Usage, "command_usage", usage);
        let mut values: BTreeMap<_, Vec<_>> = BTreeMap::new();
        for pair in argv.chunks(2) {
            let [name, value] = pair else { return Err(usage()) };
            let name = name.strip_prefix("--").and_then(|n| once.iter().chain(many).find(|x| **x == n)).ok_or_else(usage)?;
            let all = values.entry(*name).or_default();
            if value.is_empty() || (once.contains(name) && !all.is_empty()) {
                return Err(usage());
            }
            all.push(value.as_str());
        }
        if once.iter().all(|n| values.contains_key(n)) { Ok(Self { values, dir }) } else { Err(usage()) }
    }
    /// Every value of an option that can come more than once.
    #[must_use]
    pub fn all(&self, name: &str) -> &[&'a str] {
        self.values.get(name).map_or(&[], Vec::as_slice)
    }
    /// The value of an option.
    #[must_use]
    pub fn get(&self, name: &str) -> &'a str {
        self.all(name).first().copied().unwrap_or_default()
    }
    /// The value as a path.
    #[must_use]
    pub fn path(&self, name: &str) -> PathBuf {
        self.dir.join(self.get(name))
    }
    /// The JSON in the file that this option names.
    ///
    /// # Errors
    /// `file_unreadable`, `file_too_large` or `file_is_not_json`.
    pub fn json(&self, name: &str) -> Result<Value> {
        json_of(&text(File::open(self.path(name)).map_err(unreadable)?)?)
    }
}
