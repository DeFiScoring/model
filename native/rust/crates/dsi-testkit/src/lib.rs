//! Synthetic Git repositories for tests. Identity and dates are fixed, so commit IDs are reproducible.
//! A failure here ends the test, so this crate may panic. No program depends on it.
use std::fs;
use std::os::unix::fs::symlink;
use std::path::{Path, PathBuf};
use std::process::Command;

/// What to do with one path in a commit.
pub enum Change<'a> {
    /// Write this content.
    Put(&'a [u8]),
    /// Make a link to this target.
    Link(&'a str),
    /// Remove the path.
    Delete,
}

/// A repository in a temporary directory, which is removed at the end.
pub struct Repo {
    dir: tempfile::TempDir,
}

impl Default for Repo {
    fn default() -> Self {
        Self::new()
    }
}

impl Repo {
    /// An empty repository on the branch `main`.
    pub fn new() -> Self {
        let repo = Self { dir: tempfile::Builder::new().prefix("dsi-repo-").tempdir().unwrap() };
        repo.git(&["init", "-q", "-b", "main"]);
        repo
    }

    /// Its work tree.
    pub fn path(&self) -> &Path {
        self.dir.path()
    }

    /// Runs Git and returns its output without the line break at the end.
    pub fn git(&self, args: &[&str]) -> String {
        let mut command = Command::new("git");
        command.arg("-C").arg(self.path()).args(args).env_clear();
        for (k, v) in [("HOME", "/nonexistent"), ("GIT_CONFIG_NOSYSTEM", "1"), ("GIT_CONFIG_GLOBAL", "/dev/null")] {
            command.env(k, v);
        }
        for who in ["AUTHOR", "COMMITTER"] {
            command.env(format!("GIT_{who}_NAME"), "Synthetic").env(format!("GIT_{who}_EMAIL"), "synthetic@example.invalid");
            command.env(format!("GIT_{who}_DATE"), "2026-01-01T00:00:00Z");
        }
        command.env("PATH", std::env::var_os("PATH").unwrap());
        let out = command.output().unwrap();
        assert!(out.status.success(), "git {args:?}: {}", String::from_utf8_lossy(&out.stderr));
        String::from_utf8(out.stdout).unwrap().trim_end().to_owned()
    }

    fn place(&self, path: &str) -> PathBuf {
        let full = self.path().join(path);
        fs::create_dir_all(full.parent().unwrap()).unwrap();
        full
    }

    /// Writes a file in the work tree only.
    pub fn put(&self, path: &str, content: &[u8]) {
        fs::write(self.place(path), content).unwrap();
    }

    /// Makes changes, commits them and returns the commit.
    pub fn change(&self, changes: &[(&str, Change)]) -> String {
        for (path, change) in changes {
            match change {
                Change::Put(content) => self.put(path, content),
                Change::Link(target) => symlink(target, self.place(path)).unwrap(),
                Change::Delete => fs::remove_file(self.path().join(path)).unwrap(),
            }
        }
        self.git(&["add", "-A"]);
        self.git(&["commit", "-q", "--allow-empty", "--no-verify", "-m", "change"]);
        self.git(&["rev-parse", "HEAD"])
    }

    /// Commits files with text.
    pub fn commit(&self, files: &[(&str, &str)]) -> String {
        let changes: Vec<_> = files.iter().map(|(p, c)| (*p, Change::Put(c.as_bytes()))).collect();
        self.change(&changes)
    }
}
