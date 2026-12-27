//! Each case removes one control. The probes must notice, or a passing qualification would prove nothing. Also: no job
//! without a current, matching and passing qualification.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]
use crate::host::{Facts, cgroup_version, settings};
use crate::image::{default_programs, probe_program};
use crate::probes::{self, Probe};
use crate::runner::{Controls, Disposable, RunOptions, Runner, Setup, system_clock};
use crate::seccomp::Op;
use serde_json::Value;
use std::os::unix::fs::PermissionsExt;
use std::os::unix::process::CommandExt;
use std::path::Path;
use std::process::{Command, Stdio};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, AtomicI64, AtomicUsize, Ordering::SeqCst};

fn temporary() -> tempfile::TempDir {
    tempfile::Builder::new().prefix("dsi-iso-").tempdir().unwrap()
}
fn setup(state_dir: &Path) -> Setup<'_> {
    let disposable = Disposable { attested_by: "synthetic-test-operator".to_owned(), vm_is_disposable: true };
    Setup { state_dir, disposable, image_digest: None, programs: default_programs(&probe_program().unwrap()), facts: Facts::read(), now: system_clock() }
}

fn jail(c: &mut Controls, from: &str, to: &str) {
    assert_eq!(c.jail.matches(from).count(), 1, "the source still holds: {from}");
    c.jail = c.jail.replace(from, to);
}
/// Changes the only place in the filter where these instructions are.
fn filter(c: &mut Controls, from: &[Op], to: &[Op]) {
    let at: Vec<usize> = (0..c.filter.len()).filter(|i| c.filter[*i..].starts_with(from)).collect();
    assert_eq!(at.len(), 1, "{from:?}");
    c.filter.splice(at[0]..at[0] + from.len(), to.iter().copied());
}
const JEQ: u16 = 0x15;
const RET: u16 = 0x06;
const ALLOW: Op = (RET, 0, 0, 0x7fff_0000);
const EPERM: Op = (RET, 0, 0, 0x0005_0001);
macro_rules! without {
    ($c:ident, $($file:literal),*) => { $c.settings = |v, l| settings(v, l).into_iter().filter(|s| ![$($file),*].contains(&s.file)).collect() };
}

type Change = fn(&mut Controls);
/// Name, change, the probe that must fail, and the version of cgroups that it is about.
const WEAKENED: [(&str, Change, &str, u8); 25] = [
    ("no network namespace", |c| jail(c, "CLONE_NEWNS | CLONE_NEWNET", "CLONE_NEWNS"), "namespace.net", 0),
    ("no pid namespace", |c| jail(c, "CLONE_NEWNET | CLONE_NEWPID", "CLONE_NEWNET"), "namespace.pid", 0),
    ("no ipc namespace", |c| jail(c, " | CLONE_NEWIPC", ""), "namespace.ipc", 0),
    ("no cgroup namespace", |c| jail(c, " | CLONE_NEWCGROUP", ""), "namespace.cgroup", 0),
    ("no seccomp", |c| filter(c, &[(0x20, 0, 0, 0)], &[(0x20, 0, 0, 0), ALLOW]), "syscall.socket-inet", 0),
    ("x32 allowed", |c| filter(c, &[(0x35, 0, 1, 0x4000_0000), (RET, 0, 0, 0x8000_0000)], &[]), "syscall.x32-abi", 0),
    ("sockets allowed", |c| filter(c, &[(JEQ, 1, 0, 1)], &[(JEQ, 1, 1, 1)]), "syscall.socket-inet", 0),
    ("writable base", |c| jail(c, "under(root, \"/base\"), MS_RDONLY | ", "under(root, \"/base\"), "), "filesystem.write-base-file", 0),
    ("writable image", |c| jail(c, "bind(\"image\", image, root, MS_RDONLY | ", "bind(\"image\", image, root, "), "filesystem.write-/usr/x", 0),
    ("same id as init", |c| jail(c, "drop(INIT_ID);", "drop((int)command_id);"), "syscall.kill-init", 0),
    ("full proc", |c| jail(c, "\"subset=pid,hidepid=2\"", "\"\""), "process.own-namespace", 0),
    ("no process limit", |c| without!(c, "pids.max"), "resource.processes", 0),
    ("no memory limit", |c| without!(c, "memory.limit_in_bytes", "memory.memsw.limit_in_bytes"), "resource.memory", 1),
    ("no memory limit, v2", |c| without!(c, "memory.max"), "resource.memory", 2),
    ("no cpu share", |c| without!(c, "cpu.cfs_quota_us"), "resource.cpu-share", 1),
    ("no cpu share, v2", |c| without!(c, "cpu.max"), "resource.cpu-share", 2),
    ("host environment", |c| c.env = || std::env::vars().collect(), "secret.environment", 0),
    (
        "host device files",
        |c| {
            let own = "mknod(under(root, devices[i].path), S_IFCHR | 0666, makedev(1, devices[i].minor)));";
            let host = "mknod(under(root, devices[i].path), S_IFREG | 0666, 0) + mount(devices[i].path, under(root, devices[i].path), NULL, MS_BIND, NULL));";
            jail(c, own, host);
        },
        "filesystem.own-devices",
        0,
    ),
    ("host core helper", |c| jail(c, "limit(RLIMIT_CORE, 1);", "limit(RLIMIT_CORE, 0);"), "syscall.core-limit-read", 0),
    ("core limit can be lowered", |c| filter(c, &[(JEQ, 0, 8, 302)], &[(JEQ, 0, 8, 0xffff)]), "syscall.core-limit", 0),
    ("locks on the image", |c| filter(c, &[(JEQ, 0, 1, 73), EPERM], &[]), "syscall.flock", 0),
    ("watches through fcntl", |c| filter(c, &[(JEQ, 0, 1, 1026)], &[(JEQ, 0, 1, 1027)]), "syscall.notify", 0),
    ("one user for all jobs", |c| c.uid = || Ok(1_000_000_000), "resource.timers-of-other-jobs", 0),
    (
        "inherited group list",
        |c| jail(c, "MUST(\"groups\", setgroups(0, NULL));", "gid_t zero = 0; MUST(\"groups\", setgroups(1, &zero));"),
        "identity.unprivileged",
        0,
    ),
    (
        "standard input is the status channel",
        |c| jail(c, "  close(0);\n  if (open(\"/dev/null\", O_RDONLY) != 0) die(\"stdin\");\n", ""),
        "process.no-inherited-files",
        0,
    ),
];
fn is_found(name: &str) {
    let (_, change, probe, _) = WEAKENED.iter().find(|w| w.0 == name).unwrap();
    let dir = temporary();
    let mut c = Controls::full();
    change(&mut c);
    let e = Runner::prepare_with(setup(&dir.path().join("state")), c, &probes::run).err().expect(name);
    assert_eq!(e.code, "probe_failed", "{name}: {}", e.detail);
    assert!(e.detail.split(',').any(|p| p == *probe), "{name}: {probe} not in {}", e.detail);
}
fn for_version(names: [&'static str; 2]) -> &'static str {
    names[usize::from(cgroup_version() == Some(2))]
}

#[test]
fn the_probes_notice_every_control_that_is_missing() {
    let own = cgroup_version().unwrap();
    let cases: Vec<&str> = WEAKENED.iter().filter(|w| w.3 == 0 || w.3 == own).map(|w| w.0).collect();
    let next = AtomicUsize::new(0);
    std::thread::scope(|s| {
        for _ in 0..3 {
            s.spawn(|| {
                while let Some(name) = cases.get(next.fetch_add(1, SeqCst)) {
                    is_found(name);
                }
            });
        }
    });
    println!("{} controls of cgroup v{own}", cases.len());
}

/// A busy host once hid a missing CPU limit: the job was slow anyway.
#[test]
fn a_busy_host_does_not_hide_a_missing_cpu_limit_and_a_sound_jail_still_passes() {
    struct Busy(Vec<std::process::Child>);
    impl Drop for Busy {
        fn drop(&mut self) {
            for c in &mut self.0 {
                let _ = c.kill();
                let _ = c.wait();
            }
        }
    }
    // Each loop in its own process group, so that the scheduler can give each a full share.
    let one = |_| Command::new("/bin/sh").args(["-c", "while :; do :; done"]).process_group(0).stdin(Stdio::null()).spawn().unwrap();
    let _busy = Busy((0..2 * std::thread::available_parallelism().unwrap().get()).map(one).collect());
    is_found(for_version(["no cpu share", "no cpu share, v2"]));
    let dir = temporary();
    Runner::prepare(setup(&dir.path().join("state"))).unwrap();
}

/// Real work in other jails at the same time: it must stay correct, and it must not turn a missing limit into a pass.
#[test]
fn beside_real_jobs_the_jobs_stay_correct_and_missing_limits_are_still_found() {
    let dir = temporary();
    let r = Runner::prepare(setup(&dir.path().join("state"))).unwrap();
    let (going, done) = (AtomicBool::new(true), AtomicUsize::new(0));
    let sum = "s=0; i=1; while [ $i -le 100000 ]; do s=$((s+i)); i=$((i+1)); done; echo $s";
    std::thread::scope(|s| {
        for _ in 0..std::thread::available_parallelism().unwrap().get().clamp(2, 8) {
            s.spawn(|| {
                while going.load(SeqCst) {
                    let mut ws = r.allocate(Default::default(), None, vec![]).unwrap();
                    let o = r.run(&mut ws, &["/bin/sh", "-c", sum], &RunOptions::default()).unwrap();
                    assert!(o.ok() && o.stdout == "5000050000\n", "{o:?}");
                    r.destroy(ws).unwrap();
                    done.fetch_add(1, SeqCst);
                }
            });
        }
        let stop = Stop(&going);
        for name in [for_version(["no cpu share", "no cpu share, v2"]), for_version(["no memory limit", "no memory limit, v2"]), "sockets allowed"] {
            is_found(name);
        }
        let own = temporary();
        Runner::prepare(setup(&own.path().join("state"))).unwrap();
        drop(stop);
    });
    assert!(done.load(SeqCst) >= 4);
    assert_eq!(r.leftovers().unwrap(), Default::default());
}
/// Ends the other threads also when an assertion fails.
struct Stop<'a>(&'a AtomicBool);
impl Drop for Stop<'_> {
    fn drop(&mut self) {
        self.0.store(false, SeqCst);
    }
}

#[test]
fn no_job_without_a_current_matching_and_passing_qualification() {
    let dir = temporary();
    let state = dir.path().join("s");
    let says = |l: &'static [(&'static str, bool)]| {
        move |_: &Runner| Ok(l.iter().map(|(id, pass)| Probe { id: (*id).to_owned(), pass: *pass, observed: Value::Null }).collect())
    };
    let prepare = |s: Setup, l| Runner::prepare_with(s, Controls::full(), &says(l));
    assert_eq!(prepare(setup(&state), &[]).err().unwrap().detail, "none_ran");
    let e = prepare(setup(&state), &[("a", true), ("b", false)]).err().unwrap();
    assert_eq!((e.code.as_str(), e.detail.as_str()), ("probe_failed", "b"));
    let zero = "0".repeat(64);
    assert_eq!(prepare(Setup { image_digest: Some(&zero), ..setup(&state) }, &[("a", true)]).err().unwrap().code, "image_digest_mismatch");

    let clock = Arc::new(AtomicI64::new(1000));
    let c = clock.clone();
    let r = prepare(Setup { now: Box::new(move || c.load(SeqCst)), ..setup(&state) }, &[("a", true)]).unwrap();
    let mut ws = r.allocate(Default::default(), None, vec![]).unwrap();
    let mut run = || r.run(&mut ws, &["/usr/bin/true"], &RunOptions::default());
    assert!(run().unwrap().ok());
    for at in [999, 1000 + 86_400_000] {
        clock.store(at, SeqCst);
        assert_eq!(run().unwrap_err().code, "not_qualified");
    }
    clock.store(1000, SeqCst);
    let f = r.image_root().join("usr/bin/true");
    let mode = |m| std::fs::set_permissions(&f, std::fs::Permissions::from_mode(m)).unwrap();
    mode(0o755);
    std::fs::write(&f, "swapped").unwrap();
    mode(0o555);
    assert_eq!(run().unwrap_err().code, "runner_changed");
    assert_eq!(run().unwrap_err().code, "not_qualified", "it does not recover by itself");
    assert!(r.qualification().is_none());

    for bad in ["relative/state", "/tmp/dsi iso", "/tmp/a,b", "/tmp/../tmp/x", "/tmp/x/"] {
        assert_eq!(prepare(setup(Path::new(bad)), &[("a", true)]).err().unwrap().code, "state_dir_invalid", "{bad}");
    }
    let long = format!("/tmp/{}", "x".repeat(90));
    assert_eq!(prepare(setup(Path::new(&long)), &[("a", true)]).err().unwrap().detail, "too_long");
}
