//! Read-only access to the object database of one repository. It never checks out a tree, runs a hook, reads the Git
//! configuration of the user, or contacts a remote.
use std::collections::{BTreeMap, BTreeSet};
use std::io::{Read as _, Write as _};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::thread;

use dsi_contracts::error::fail;
use dsi_contracts::{DsiError, Kind, Result, compare};

const SAFE_ENV: [(&str, &str); 8] = [
    ("GIT_CONFIG_NOSYSTEM", "1"),
    ("GIT_CONFIG_GLOBAL", "/dev/null"),
    ("GIT_TERMINAL_PROMPT", "0"),
    ("GIT_OPTIONAL_LOCKS", "0"),
    ("GIT_NO_LAZY_FETCH", "1"),
    ("GIT_NO_REPLACE_OBJECTS", "1"),
    ("GIT_ALLOW_PROTOCOL", ""),
    ("LC_ALL", "C"),
];
const SAFE_CONFIG: [&str; 6] = ["-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "core.quotePath=false"];
/// Largest output of one Git process.
const MAX_OUTPUT: u64 = 1 << 30;

/// One entry of a tree.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Entry {
    /// The path. A path that is not valid UTF-8 has each byte as one character, and `valid_path` is false.
    pub path: String,
    /// The mode, such as `100644`.
    pub mode: String,
    /// The type, such as `blob`.
    pub kind: String,
    /// The object ID.
    pub oid: String,
    /// The size of a blob.
    pub bytes: Option<u64>,
    /// False when the path in Git is not UTF-8.
    pub valid_path: bool,
}

impl Entry {
    /// True for a regular file, so not for a link or a submodule.
    #[must_use]
    pub fn is_file(&self) -> bool {
        self.kind == "blob" && (self.mode == "100644" || self.mode == "100755")
    }
}

/// One changed path. A rename is a delete and an add.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Change {
    /// The first letter of the Git status.
    pub status: char,
    /// The path.
    pub path: String,
}

/// A file in the index.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Staged {
    /// The mode.
    pub mode: String,
    /// The object ID.
    pub oid: String,
    /// The path.
    pub path: String,
}

fn is_oid(s: &str) -> bool {
    s.len() == 40 && s.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
}

fn latin1(bytes: &[u8]) -> String {
    bytes.iter().map(|b| char::from(*b)).collect()
}

fn malformed() -> DsiError {
    DsiError::new(Kind::Failed, "git_output_malformed")
}

/// A repository on disk, bare or with a work tree.
#[derive(Clone, Debug)]
pub struct Git {
    repo: PathBuf,
}

impl Git {
    /// Names a repository. Nothing is read yet.
    #[must_use]
    pub fn new(repo: &Path) -> Self {
        Self { repo: repo.to_owned() }
    }

    /// Runs one plumbing command. Only `PATH` and `HOME` of this process are passed on.
    fn run(&self, args: &[&str], input: Option<String>, ok: &[i32]) -> Result<(i32, Vec<u8>)> {
        let unavailable = |_| DsiError::new(Kind::Unavailable, "git_unavailable");
        let mut command = Command::new("git");
        command.args(SAFE_CONFIG).arg("-C").arg(&self.repo).args(args).env_clear().envs(SAFE_ENV);
        for name in ["PATH", "HOME"] {
            if let Some(value) = std::env::var_os(name) {
                command.env(name, value);
            }
        }
        command.stdin(if input.is_some() { Stdio::piped() } else { Stdio::null() }).stdout(Stdio::piped()).stderr(Stdio::null());
        let mut child = command.spawn().map_err(unavailable)?;
        // Written by its own thread: Git answers before it has read everything, and two full pipes would block both.
        let writer = child.stdin.take().zip(input).map(|(mut pipe, text)| thread::spawn(move || pipe.write_all(text.as_bytes())));
        let mut out = Vec::new();
        let read = child.stdout.take().map(|pipe| pipe.take(MAX_OUTPUT + 1).read_to_end(&mut out));
        let complete = matches!(read, Some(Ok(n)) if n as u64 <= MAX_OUTPUT);
        if !complete {
            let _ = child.kill();
        }
        let status = child.wait().map_err(unavailable)?;
        let _ = writer.map(thread::JoinHandle::join);
        if !complete {
            return fail(Kind::Unavailable, "git_output_too_large");
        }
        match status.code().filter(|c| ok.contains(c)) {
            Some(code) => Ok((code, out)),
            None => {
                let end = status.code().map_or_else(|| "a signal".into(), |c| c.to_string());
                Err(DsiError::with(Kind::Failed, "git_failed", format!("{} exited {end}", args[0])))
            }
        }
    }

    /// The commit that a revision names.
    ///
    /// # Errors
    /// `usage` for a text that Git could read as an option, `drift` when there is no such commit.
    pub fn resolve_commit(&self, rev: &str) -> Result<String> {
        if rev.is_empty() || rev.starts_with('-') || rev.contains('\0') {
            return fail(Kind::Usage, "bad_revision");
        }
        let (code, out) = self.run(&["rev-parse", "--verify", "--quiet", "--end-of-options", &format!("{rev}^{{commit}}")], None, &[0, 1, 128])?;
        let sha = latin1(&out).trim().to_owned();
        if code == 0 && is_oid(&sha) { Ok(sha) } else { fail(Kind::Drift, "unknown_revision") }
    }

    /// Every entry of the tree of a commit, by path. A path that is not UTF-8 is reported and not guessed.
    ///
    /// # Errors
    /// `failed` when Git fails.
    pub fn list_tree(&self, commit: &str) -> Result<Vec<Entry>> {
        if !is_oid(commit) {
            return fail(Kind::Usage, "bad_object_id");
        }
        let (_, out) = self.run(&["ls-tree", "-r", "-z", "--long", "--full-tree", commit], None, &[0])?;
        let mut entries = Vec::new();
        for record in out.split(|b| *b == 0).filter(|r| !r.is_empty()) {
            let tab = record.iter().position(|b| *b == b'\t').ok_or_else(malformed)?;
            let meta = latin1(&record[..tab]);
            let [mode, kind, oid, size] = meta.split_ascii_whitespace().collect::<Vec<_>>()[..] else { return Err(malformed()) };
            if kind == "blob" && size == "BAD" && is_oid(oid) {
                return Err(DsiError::with(Kind::Drift, "object_missing", oid));
            }
            let bytes = if size == "-" { None } else { Some(size.parse().map_err(|_| malformed())?) };
            let name = &record[tab + 1..];
            let text = std::str::from_utf8(name);
            let (path, valid_path) = (text.map_or_else(|_| latin1(name), str::to_owned), text.is_ok());
            entries.push(Entry { path, mode: mode.into(), kind: kind.into(), oid: oid.into(), bytes, valid_path });
        }
        entries.sort_by(|a, b| compare(&a.path, &b.path));
        Ok(entries)
    }

    /// Reads many blobs in one process.
    ///
    /// # Errors
    /// `drift` for a missing object. It is never a silent gap.
    pub fn read_blobs<'a>(&self, oids: impl IntoIterator<Item = &'a str>) -> Result<BTreeMap<String, Vec<u8>>> {
        let want: BTreeSet<&str> = oids.into_iter().collect();
        if want.iter().any(|o| !is_oid(o)) {
            return fail(Kind::Usage, "bad_object_id");
        }
        let mut blobs = BTreeMap::new();
        if want.is_empty() {
            return Ok(blobs);
        }
        let lines = want.iter().flat_map(|o| [*o, "\n"]).collect();
        let (_, out) = self.run(&["cat-file", "--batch"], Some(lines), &[0])?;
        let mut rest = out.as_slice();
        for oid in want {
            let end = rest.iter().position(|b| *b == b'\n').ok_or_else(malformed)?;
            let head = latin1(&rest[..end]);
            let size = match head.split(' ').collect::<Vec<_>>()[..] {
                [id, "blob", size] if id == oid => size.parse::<usize>().map_err(|_| malformed())?,
                _ => return Err(DsiError::with(Kind::Drift, "object_missing", oid)),
            };
            let body = rest.get(end + 1..).and_then(|r| r.split_at_checked(size)).ok_or_else(malformed)?;
            blobs.insert(oid.to_owned(), body.0.to_vec());
            rest = body.1.strip_prefix(b"\n").ok_or_else(malformed)?;
        }
        Ok(blobs)
    }

    /// True when the first commit is an ancestor of the second one, or the same.
    ///
    /// # Errors
    /// `failed` when Git fails.
    pub fn is_ancestor(&self, ancestor: &str, descendant: &str) -> Result<bool> {
        self.pair(&["merge-base", "--is-ancestor"], ancestor, descendant, &[0, 1]).map(|(code, _)| code == 0)
    }

    /// The common ancestor of two commits, if there is one.
    ///
    /// # Errors
    /// `failed` when Git fails.
    pub fn merge_base(&self, a: &str, b: &str) -> Result<Option<String>> {
        let (code, out) = self.pair(&["merge-base"], a, b, &[0, 1])?;
        Ok((code == 0).then(|| latin1(&out).trim().to_owned()))
    }

    fn pair(&self, command: &[&str], a: &str, b: &str, ok: &[i32]) -> Result<(i32, Vec<u8>)> {
        if !is_oid(a) || !is_oid(b) {
            return fail(Kind::Usage, "bad_object_id");
        }
        self.run(&[command, &[a, b]].concat(), None, ok)
    }

    /// The paths that differ between two commits.
    ///
    /// # Errors
    /// `failed` when Git fails or a path is not UTF-8.
    pub fn changed_paths(&self, from: &str, to: &str) -> Result<Vec<Change>> {
        let (_, out) = self.pair(&["diff-tree", "-r", "-z", "--no-renames", "--name-status"], from, to, &[0])?;
        let text = String::from_utf8(out).map_err(|_| DsiError::new(Kind::Failed, "path_not_utf8"))?;
        let mut fields = text.split_terminator('\0');
        let mut changes = Vec::new();
        while let Some(status) = fields.next() {
            let (status, path) = status.chars().next().zip(fields.next()).ok_or_else(malformed)?;
            changes.push(Change { status, path: path.to_owned() });
        }
        changes.sort_by(|a, b| compare(&a.path, &b.path));
        Ok(changes)
    }

    /// The files in the index of a work tree, in the order of Git.
    ///
    /// # Errors
    /// `failed` when Git fails or a path is not UTF-8.
    pub fn staged(&self) -> Result<Vec<Staged>> {
        let (_, out) = self.run(&["ls-files", "-s", "-z"], None, &[0])?;
        let text = String::from_utf8(out).map_err(|_| DsiError::new(Kind::Failed, "path_not_utf8"))?;
        text.split_terminator('\0')
            .map(|record| {
                let (meta, path) = record.split_once('\t').ok_or_else(malformed)?;
                let [mode, oid, _stage] = meta.split(' ').collect::<Vec<_>>()[..] else { return Err(malformed()) };
                Ok(Staged { mode: mode.into(), oid: oid.into(), path: path.into() })
            })
            .collect()
    }
}
