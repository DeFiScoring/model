//! Folders of plain files: listing, copying and the last rename.
use crate::{no, refused};
use dsi_contracts::canonical::{compare, sha256};
use dsi_contracts::error::{DsiError, Kind, Result};
use dsi_policy::paths::check_relative_path;
use rustix::fs::{CWD, Mode, OFlags, RenameFlags, open, renameat_with};
use serde_json::{Value, json};
use std::fs::{self, DirBuilder, File, OpenOptions};
use std::io::{self, Read, Write};
use std::os::unix::fs::{DirBuilderExt, MetadataExt, OpenOptionsExt};
use std::path::{Component, Path, PathBuf};

/// A full disk is an ordinary outcome and not an internal error.
pub fn from_io(e: io::Error) -> DsiError {
    let full = matches!(e.kind(), io::ErrorKind::StorageFull | io::ErrorKind::QuotaExceeded);
    DsiError::new(Kind::Unavailable, if full { "disk_full" } else { "file_unavailable" })
}

/// One file of a store.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Listed {
    /// Relative to the store.
    pub path: String,
    /// The size.
    pub bytes: u64,
    /// SHA-256 of the content.
    pub digest: String,
}
impl Listed {
    /// The form in a manifest.
    pub fn to_value(&self) -> Value {
        json!({ "path": self.path, "bytes": self.bytes, "digest": self.digest })
    }
}
/// The form of a list in a manifest.
pub fn list_value(l: &[Listed]) -> Value {
    l.iter().map(Listed::to_value).collect()
}
fn read_plain(path: &Path) -> io::Result<Vec<u8>> {
    // A link that somebody put there after the check is not followed.
    let fd = open(path, OFlags::RDONLY | OFlags::NOFOLLOW | OFlags::CLOEXEC, Mode::empty())?;
    let mut out = vec![];
    File::from(fd).read_to_end(&mut out)?;
    Ok(out)
}
/// The names in a folder, in the order of a manifest.
pub fn names(dir: &Path) -> Result<Vec<String>> {
    let l = fs::read_dir(dir).map_err(from_io)?.map(|e| e.map_err(from_io)?.file_name().into_string().map_err(|_| refused("backup_path_refused")));
    let mut l = l.collect::<Result<Vec<_>>>()?;
    l.sort_by(|a, b| compare(a, b));
    Ok(l)
}
/// Every file below `dir`. Links, devices and files with a second name are refused.
pub fn list(dir: &Path) -> Result<Vec<Listed>> {
    fn walk(at: &Path, rel: &str, out: &mut Vec<Listed>) -> Result<()> {
        for name in names(at)? {
            let path = if rel.is_empty() { name.clone() } else { format!("{rel}/{name}") };
            let full = at.join(&name);
            let st = fs::symlink_metadata(&full).map_err(from_io)?;
            if check_relative_path(&path).is_some() {
                return no("backup_path_refused");
            }
            if st.is_dir() {
                walk(&full, &path, out)?;
            } else if st.is_file() && st.nlink() == 1 {
                let content = read_plain(&full).map_err(from_io)?;
                out.push(Listed { path, bytes: content.len() as u64, digest: sha256(&content) });
            } else {
                return no("backup_special_file");
            }
        }
        Ok(())
    }
    let mut out = vec![];
    walk(dir, "", &mut out)?;
    Ok(out)
}
/// Makes a folder and its parents, readable by nobody else.
pub fn private_folder(dir: &Path) -> Result<()> {
    DirBuilder::new().recursive(true).mode(0o700).create(dir).map_err(from_io)
}
/// Writes a new file and waits until it is on the disk.
pub fn write_new(path: &Path, content: &[u8]) -> Result<()> {
    let write = || {
        let mut f = OpenOptions::new().write(true).create_new(true).mode(0o600).open(path)?;
        f.write_all(content)?;
        f.sync_all()
    };
    write().map_err(from_io)
}
/// Copies these files into the empty folder `to`.
pub fn copy(from: &Path, to: &Path, files: &[Listed]) -> Result<()> {
    for f in files {
        let target = to.join(&f.path);
        private_folder(target.parent().unwrap_or(to))?;
        write_new(&target, &read_plain(&from.join(&f.path)).map_err(from_io)?)?;
    }
    Ok(())
}
/// Waits until every folder below `dir` is on the disk, and every file as well.
pub fn sync_all(dir: &Path) -> Result<()> {
    let sync = |p: &Path| File::open(p).and_then(|f| f.sync_all()).map_err(from_io);
    for e in fs::read_dir(dir).map_err(from_io)? {
        let e = e.map_err(from_io)?;
        if e.file_type().map_err(from_io)?.is_dir() { sync_all(&e.path())? } else { sync(&e.path())? }
    }
    sync(dir)
}

/// The place with every link on the way resolved. The end of it may not exist yet.
pub fn real(p: &Path) -> Result<PathBuf> {
    let full = std::path::absolute(p).map_err(from_io)?;
    let (mut at, mut rest) = (full.as_path(), vec![]);
    loop {
        if let Ok(r) = fs::canonicalize(at) {
            return Ok(rest.iter().rev().fold(r, |p, c| p.join(c)));
        }
        match (at.components().next_back(), at.parent()) {
            (Some(Component::Normal(c)), Some(parent)) => {
                rest.push(c.to_owned());
                at = parent;
            }
            _ => return no("path_invalid"),
        }
    }
}
/// Whether `child` is `parent` or lies in it.
pub fn inside(child: &Path, parent: &Path) -> Result<bool> {
    Ok(real(child)?.starts_with(real(parent)?))
}
/// Whether something with this name is there, also a link to nothing.
pub fn there(p: &Path) -> bool {
    fs::symlink_metadata(p).is_ok()
}

/// A folder that is not finished. It goes away unless it gets its last name.
pub struct Partial {
    /// Where it is now.
    pub path: PathBuf,
    done: bool,
}
impl Partial {
    /// A new folder beside `target`.
    pub fn new(target: &Path) -> Result<Self> {
        let mut b = [0; 6];
        getrandom::fill(&mut b).map_err(|_| DsiError::new(Kind::Unavailable, "randomness_unavailable"))?;
        let end: String = b.iter().map(|x| format!("{x:02x}")).collect();
        let name = target.file_name().and_then(|n| n.to_str()).ok_or_else(|| refused("path_invalid"))?;
        let path = target.with_file_name(format!("{name}.partial-{end}"));
        DirBuilder::new().mode(0o700).create(&path).map_err(from_io)?;
        Ok(Self { path, done: false })
    }
    /// Gives it the last name. Never replaces anything, also not something that appeared meanwhile.
    pub fn finish(mut self, target: &Path) -> Result<()> {
        renameat_with(CWD, &self.path, CWD, target, RenameFlags::NOREPLACE).map_err(|e| match e {
            rustix::io::Errno::EXIST => refused("target_exists"),
            e => from_io(e.into()),
        })?;
        self.done = true;
        File::open(real(target)?.parent().unwrap_or(Path::new("/"))).and_then(|f| f.sync_all()).map_err(from_io)
    }
}
impl Drop for Partial {
    fn drop(&mut self) {
        if !self.done {
            // What stays behind has a name that `remove_partials` knows.
            let _ = fs::remove_dir_all(&self.path);
        }
    }
}
/// Removes what interrupted work left beside `target`. Nothing with a final name is touched. Gives the number.
pub fn remove_partials(target: &Path) -> Result<usize> {
    let target = std::path::absolute(target).map_err(from_io)?;
    let (Some(parent), Some(name)) = (target.parent(), target.file_name().and_then(|n| n.to_str())) else { return no("path_invalid") };
    let start = format!("{name}.partial-");
    let mut n = 0;
    for e in fs::read_dir(parent).map_err(from_io)? {
        let e = e.map_err(from_io)?;
        let is = e.file_name().to_str().and_then(|x| x.strip_prefix(&start)).is_some_and(|x| x.len() == 12 && x.bytes().all(|b| b.is_ascii_hexdigit()));
        if is && e.file_type().map_err(from_io)?.is_dir() {
            fs::remove_dir_all(e.path()).map_err(from_io)?;
            n += 1;
        }
    }
    Ok(n)
}
