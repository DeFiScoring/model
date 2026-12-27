//! A synthetic repository and one qualified runner for each test file.
#![allow(dead_code)]
use dsi_isolation::host::Facts;
use dsi_isolation::image::{default_programs, probe_program};
use dsi_isolation::runner::{Disposable, Leftovers, Runner, Setup, system_clock};
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::OnceLock;
use tempfile::TempDir;

pub fn disposable() -> Disposable {
    Disposable { attested_by: "synthetic-test-operator".to_owned(), vm_is_disposable: true }
}
pub fn setup(state_dir: &Path) -> Setup<'_> {
    Setup {
        state_dir,
        disposable: disposable(),
        image_digest: None,
        programs: default_programs(&probe_program().unwrap()),
        facts: Facts::read(),
        now: system_clock(),
    }
}
/// Tests of one file share it, so none may expect that no other job exists. A test that counts them makes its own.
pub fn shared() -> &'static Runner {
    static R: OnceLock<(TempDir, Runner)> = OnceLock::new();
    &R.get_or_init(|| {
        let dir = temporary();
        let r = Runner::prepare(setup(&dir.path().join("state"))).unwrap();
        (dir, r)
    })
    .1
}
pub fn temporary() -> TempDir {
    tempfile::Builder::new().prefix("dsi-iso-").tempdir().unwrap()
}
pub fn clean(r: &Runner) -> bool {
    r.leftovers().unwrap() == Leftovers::default()
}

pub struct Repo {
    pub dir: TempDir,
    pub shas: Vec<String>,
}
impl Repo {
    /// One commit for each list. A file without content is removed.
    pub fn new(commits: &[&[(&str, Option<&str>)]]) -> Self {
        let mut r = Self { dir: temporary(), shas: vec![] };
        r.git(&["init", "-q", "-b", "main"]);
        for files in commits {
            for (p, c) in *files {
                let p = r.path().join(p);
                match c {
                    Some(c) => {
                        std::fs::create_dir_all(p.parent().unwrap()).unwrap();
                        std::fs::write(p, c).unwrap();
                    }
                    None => std::fs::remove_file(p).unwrap(),
                }
            }
            r.git(&["add", "-A", "-f"]);
            r.git(&["commit", "-q", "--allow-empty", "-m", "synthetic"]);
            let head = r.git(&["rev-parse", "HEAD"]);
            r.shas.push(head);
        }
        r
    }
    pub fn path(&self) -> PathBuf {
        self.dir.path().to_owned()
    }
    pub fn git(&self, args: &[&str]) -> String {
        let mut c = Command::new("git");
        c.args(["-c", "user.name=synthetic", "-c", "user.email=synthetic@example.com", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", "-C"]);
        let out = c.arg(self.dir.path()).args(args).output().unwrap();
        assert!(out.status.success(), "{args:?} {}", String::from_utf8_lossy(&out.stderr));
        String::from_utf8(out.stdout).unwrap().trim().to_owned()
    }
}
