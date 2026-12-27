//! Disposable checkouts: writes a pinned commit out without running anything from the repository, and turns the finished
//! work folder into a screened list of changes.
use crate::image::folder;
use crate::{no, refusal};
use dsi_contracts::error::{DsiError, Result};
use dsi_contracts::{compare, digest, sha256};
use dsi_policy::paths::check_relative_path;
use dsi_policy::shapes::is_revision;
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet};
use std::fs::{self, OpenOptions, Permissions};
use std::io::{self, Read, Write};
use std::os::unix::fs::{MetadataExt, OpenOptionsExt, PermissionsExt, chown};
use std::path::Path;
use std::process::{Command, Stdio};

/// Files and bytes of the largest commit.
pub const TREE_LIMITS: (usize, u64) = (20_000, 256 * 1_048_576);

/// One plain file.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Entry {
    /// `0o644` or `0o755`.
    pub mode: u32,
    /// Of the content.
    pub digest: String,
    /// The bytes.
    pub content: Vec<u8>,
}
impl Entry {
    /// With its digest.
    #[must_use]
    pub fn new(content: Vec<u8>, executable: bool) -> Self {
        Self { mode: if executable { 0o755 } else { 0o644 }, digest: sha256(&content), content }
    }
}
/// Path and file.
pub type Files = BTreeMap<String, Entry>;
/// The files of one commit.
#[derive(Debug)]
pub struct Revision {
    /// Everything that may be shown.
    pub files: Files,
    /// Files whose name says that they hold credentials. They are left out.
    pub masked: Vec<String>,
}

/// Git as a pure reader of objects: no hooks, filters, replacement objects, lazy fetches, configuration of the host or
/// network.
pub(crate) fn git(repo: &Path, args: &[&str], input: Vec<u8>) -> Result<Vec<u8>> {
    let run = || -> io::Result<Option<Vec<u8>>> {
        let mut safe = std::ffi::OsString::from("safe.directory=");
        safe.push(repo);
        let mut c = Command::new("/usr/bin/git");
        c.args(["--no-replace-objects", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c"]).arg(safe).arg("-C").arg(repo).args(args);
        c.env_clear().envs([
            ("PATH", "/usr/bin:/bin"),
            ("LC_ALL", "C"),
            ("HOME", "/nonexistent"),
            ("GIT_CONFIG_NOSYSTEM", "1"),
            ("GIT_CONFIG_GLOBAL", "/dev/null"),
        ]);
        c.envs([("GIT_NO_LAZY_FETCH", "1"), ("GIT_ALLOW_PROTOCOL", ""), ("GIT_TERMINAL_PROMPT", "0"), ("GIT_OPTIONAL_LOCKS", "0")]);
        let mut child = c.stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::null()).spawn()?;
        let (stdin, stdout) = (child.stdin.take(), child.stdout.take());
        let most = TREE_LIMITS.1 * 2;
        let mut out = vec![];
        // Both at once, or each side could wait for the other.
        let read = std::thread::scope(|s| {
            s.spawn(move || stdin.map(|mut i| i.write_all(&input)));
            stdout.map_or(Ok(0), |o| o.take(most + 1).read_to_end(&mut out))
        });
        if read.is_err() || out.len() as u64 > most {
            child.kill()?;
        }
        Ok((child.wait()?.success() && read.is_ok()).then_some(out))
    };
    run().ok().flatten().ok_or_else(|| refusal("git_read_failed", ""))
}

/// The files of a commit.
pub fn read_revision(repo: &Path, sha: &str) -> Result<Revision> {
    if !is_revision(sha) {
        return no("revision_not_pinned");
    }
    if git(repo, &["cat-file", "-t", sha], vec![])? != b"commit\n" {
        return no("revision_not_commit");
    }
    let (mut entries, mut masked, mut bytes) = (vec![], vec![], 0u64);
    let list = git(repo, &["ls-tree", "-r", "-z", "--long", "--full-tree", sha], vec![])?;
    for row in list.split(|b| *b == 0).filter(|r| !r.is_empty()) {
        let row = std::str::from_utf8(row).map_err(|_| refusal("tree_path_unsupported", ""))?;
        let Some((head, path)) = row.split_once('\t') else { return no("git_read_failed") };
        match check_relative_path(path) {
            Some("path_credential") => {
                masked.push(path.to_owned());
                continue;
            }
            Some(_) => return no("tree_path_unsupported"),
            None => {}
        }
        let head: Vec<&str> = head.split_whitespace().collect();
        let [mode @ ("100644" | "100755"), "blob", oid, size] = head.as_slice() else { return Err(refusal("tree_entry_unsupported", path)) };
        let size: u64 = size.parse().map_err(|_| refusal("git_read_failed", ""))?;
        bytes = bytes.saturating_add(size);
        entries.push((path.to_owned(), *mode == "100755", (*oid).to_owned(), size));
    }
    if entries.len() > TREE_LIMITS.0 || bytes > TREE_LIMITS.1 {
        return no("tree_too_large");
    }
    let mut files = Files::new();
    if !entries.is_empty() {
        let wanted: String = entries.iter().map(|(_, _, oid, _)| format!("{oid}\n")).collect();
        let out = git(repo, &["cat-file", "--batch"], wanted.into_bytes())?;
        let mut rest = out.as_slice();
        for (path, executable, oid, size) in entries {
            let head = format!("{oid} blob {size}\n");
            let content = rest.strip_prefix(head.as_bytes()).and_then(|r| r.split_at_checked(usize::try_from(size).ok()?));
            let Some((content, [b'\n', after @ ..])) = content else { return no("git_read_failed") };
            files.insert(path, Entry::new(content.to_vec(), executable));
            rest = after;
        }
    }
    masked.sort_by(|a, b| compare(a, b));
    Ok(Revision { files, masked })
}

/// One digest over every path, mode and content.
pub fn tree_digest(files: &Files) -> Result<String> {
    let mut l: Vec<(&String, &Entry)> = files.iter().collect();
    l.sort_by(|a, b| compare(a.0, b.0));
    digest(&Value::Array(l.into_iter().map(|(path, f)| json!({ "path": path, "mode": f.mode, "digest": f.digest })).collect()))
}

/// Writes files below `root` for the user `uid`.
pub fn write_tree(root: &Path, files: &Files, uid: u32) -> io::Result<()> {
    let own = |p: &Path| chown(p, Some(uid), Some(uid));
    let mut made = BTreeSet::new();
    for (path, f) in files {
        let rel = Path::new(path);
        let mut above: Vec<&Path> = rel.ancestors().skip(1).filter(|a| !a.as_os_str().is_empty()).collect();
        above.reverse();
        for a in above {
            if made.insert(a) {
                folder(&root.join(a), 0o755)?;
                own(&root.join(a))?;
            }
        }
        let p = root.join(rel);
        let mut file = OpenOptions::new().write(true).create_new(true).mode(f.mode).open(&p)?;
        file.write_all(&f.content)?;
        file.set_permissions(Permissions::from_mode(f.mode))?;
        own(&p)?;
    }
    Ok(())
}

/// One changed file. Without content it is deleted.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Change {
    /// Below the root of the repository.
    pub path: String,
    /// The new content, and whether it is executable.
    pub now: Option<(String, bool)>,
}
impl Change {
    /// As the record that a candidate is made of.
    #[must_use]
    pub fn to_value(&self) -> Value {
        let mode = self.now.as_ref().map(|(_, x)| if *x { "100755" } else { "100644" });
        json!({ "path": self.path, "mode": mode, "content": self.now.as_ref().map(|(c, _)| c) })
    }
}
/// Bounds for the output of a job.
#[derive(Clone, Copy, Debug)]
pub struct ChangeLimits {
    /// Changed files.
    pub files: usize,
    /// Bytes of all changed files.
    pub bytes: u64,
    /// Entries that are looked at.
    pub visited: usize,
}
impl Default for ChangeLimits {
    fn default() -> Self {
        Self { files: 50, bytes: 524_288, visited: 50_000 }
    }
}

/// The difference between a finished work folder and its base. Call it only when no process can write there. Refuses
/// anything that is not a small set of plain UTF-8 files: links, devices, setuid bits, odd names, binary data.
pub fn harvest(root: &Path, base: &Files, ignore: &[&str], limits: ChangeLimits) -> Result<Vec<Change>> {
    struct Walk<'a> {
        base: &'a Files,
        ignore: &'a [&'a str],
        limits: ChangeLimits,
        changes: Vec<Change>,
        seen: BTreeSet<String>,
        bytes: u64,
        visited: usize,
    }
    fn gone(_: io::Error) -> DsiError {
        refusal("output_unreadable", "")
    }
    impl Walk<'_> {
        fn dir(&mut self, dir: &Path, rel: &str) -> Result<()> {
            // Not collected first: the number of entries belongs to the job.
            for e in fs::read_dir(dir).map_err(gone)? {
                self.visited += 1;
                if self.visited > self.limits.visited {
                    return no("output_too_large");
                }
                let Ok(name) = e.map_err(gone)?.file_name().into_string() else { return no("output_path_refused") };
                let path = if rel.is_empty() { name.clone() } else { format!("{rel}/{name}") };
                if self.ignore.contains(&path.as_str()) {
                    continue;
                }
                if check_relative_path(&path).is_some() {
                    return no("output_path_refused");
                }
                let p = dir.join(&name);
                let m = fs::symlink_metadata(&p).map_err(gone)?;
                if m.is_dir() {
                    self.dir(&p, &path)?;
                } else if m.is_symlink() {
                    return Err(refusal("output_symlink", path));
                } else if !m.is_file() || m.nlink() != 1 || m.mode() & 0o7000 != 0 {
                    return Err(refusal("output_special_file", path));
                } else {
                    self.file(&p, path, &m)?;
                }
            }
            Ok(())
        }
        fn file(&mut self, p: &Path, path: String, m: &fs::Metadata) -> Result<()> {
            let (executable, was) = (m.mode() & 0o100 != 0, self.base.get(&path));
            if m.len() > self.limits.bytes && was.is_none_or(|w| w.content.len() as u64 != m.len()) {
                return no("output_too_large");
            }
            let content = fs::read(p).map_err(gone)?;
            self.seen.insert(path.clone());
            if was.is_some_and(|w| (w.mode == 0o755) == executable && w.content == content) {
                return Ok(());
            }
            self.bytes += content.len() as u64;
            match String::from_utf8(content) {
                Ok(text) if !text.contains('\0') => self.changes.push(Change { path, now: Some((text, executable)) }),
                _ => return Err(refusal("output_binary", path)),
            }
            Ok(())
        }
    }
    let mut w = Walk { base, ignore, limits, changes: vec![], seen: BTreeSet::new(), bytes: 0, visited: 0 };
    w.dir(root, "")?;
    let deleted = base.keys().filter(|p| !w.seen.contains(*p) && !ignore.contains(&p.as_str()));
    let mut all: Vec<Change> = deleted.map(|p| Change { path: p.clone(), now: None }).collect();
    all.append(&mut w.changes);
    if all.len() > limits.files || w.bytes > limits.bytes {
        return no("output_too_large");
    }
    all.sort_by(|a, b| compare(&a.path, &b.path));
    Ok(all)
}
