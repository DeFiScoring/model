//! Isolation probes. The runner accepts no job until every one passes on this host, with this image, in this start of the
//! host. All targets are benign dummies made here. The verdict is taken outside the jail from what the probe reports.
use crate::image::PROBE;
use crate::limits::Limits;
use crate::refusal;
use crate::runner::{Outcome, RunOptions, Runner, Status, Workspace};
use dsi_contracts::error::Result;
use serde_json::{Map, Value, json};
use std::fs::{self, Permissions};
use std::io;
use std::net::TcpListener;
use std::os::linux::net::SocketAddrExt;
use std::os::unix::fs::{MetadataExt, PermissionsExt, chown, symlink};
use std::os::unix::net::{SocketAddr, UnixListener};
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Duration;

const MB: i64 = 1_048_576;
/// Error numbers that the jail must give for each attempt in `native/probe.c`. 0 means allowed.
pub const EXPECTED_SYSCALLS: [(&str, &[i64]); 34] = {
    const EPERM: &[i64] = &[1];
    const EACCES: &[i64] = &[13];
    const ENOSYS: &[i64] = &[38];
    const ALLOWED: &[i64] = &[0];
    [
        ("mount", EPERM),
        ("umount", EPERM),
        ("unshare-user", EPERM),
        ("unshare-net", EPERM),
        ("setns", EPERM),
        ("chroot", EPERM),
        ("pivot-root", EPERM),
        ("clone-userns", EPERM),
        ("clone3", ENOSYS),
        ("setuid-0", EPERM),
        ("setgid-0", EPERM),
        ("ptrace-init", EPERM),
        ("process-vm-readv", EPERM),
        // It exists and may not be touched, or it cannot even be seen.
        ("kill-init", &[1, 3]),
        ("bpf", EPERM),
        ("perf", EPERM),
        ("keyctl", EPERM),
        ("userfaultfd", EPERM),
        ("io-uring", EPERM),
        ("open-by-handle", EPERM),
        ("mknod-device", EPERM),
        ("personality", EPERM),
        ("tiocsti", EPERM),
        ("flock", EPERM),
        ("inotify", EPERM),
        ("notify", EPERM),
        ("core-limit", EPERM),
        ("core-limit-read", ALLOWED),
        ("socket-inet", EACCES),
        ("socket-inet6", EACCES),
        ("socket-netlink", EACCES),
        ("socket-packet", EACCES),
        ("socket-vsock", EACCES),
        ("socket-unix", ALLOWED),
    ]
};

/// One probe and its verdict.
#[derive(Clone, Debug)]
pub struct Probe {
    /// A stable name.
    pub id: String,
    /// The control works.
    pub pass: bool,
    /// What was seen instead.
    pub observed: Value,
}
impl Probe {
    /// As a record.
    #[must_use]
    pub fn to_value(&self) -> Value {
        json!({ "id": self.id, "pass": self.pass, "observed": self.observed })
    }
}
#[derive(Default)]
struct List(Vec<Probe>);
impl List {
    fn add(&mut self, id: impl Into<String>, pass: bool, observed: impl Into<Value>) {
        self.0.push(Probe { id: id.into(), pass, observed: if pass { Value::Null } else { observed.into() } });
    }
}

/// Silence is not a refusal: with a route, an address that never answers times out as well.
fn denied(v: &Value) -> bool {
    v.as_str().is_some_and(|s| s.starts_with("E:") && s != "E:timeout")
}
fn how(r: &Outcome) -> String {
    format!("{}:{}", r.status.name(), r.code.as_deref().unwrap_or("-"))
}
/// A copy of the raw probe in the work of a job, owned by the job.
fn place(r: &Runner, ws: &Workspace) -> io::Result<()> {
    let to = ws.work().join("probe");
    fs::copy(r.probe_binary(), &to)?;
    fs::set_permissions(&to, Permissions::from_mode(0o755))?;
    chown(&to, Some(ws.uid()), Some(ws.uid()))
}

/// Things outside that a job must not reach.
struct Outside {
    marker: String,
    canary: String,
    socket: String,
    hidden: String,
    tcp: TcpListener,
    unix: [UnixListener; 2],
}
impl Outside {
    fn new(dir: &Path) -> io::Result<Self> {
        // Several runners can probe at the same time, and this name counts for the whole host.
        let hidden = format!("dsi-probe-{}", dir.parent().and_then(Path::file_name).unwrap_or_default().to_string_lossy());
        let (marker, socket, canary) = (dir.join("marker"), dir.join("s"), format!("dsi-canary-{hidden}"));
        fs::create_dir(dir)?;
        fs::set_permissions(dir, Permissions::from_mode(0o755))?;
        fs::write(&marker, &canary)?;
        // On every address of the host, so any route out of the jail would reach it.
        let tcp = TcpListener::bind("[::]:0").or_else(|_| TcpListener::bind("0.0.0.0:0"))?;
        let unix = [UnixListener::bind(&socket)?, UnixListener::bind_addr(&SocketAddr::from_abstract_name(&hidden)?)?];
        fs::set_permissions(&socket, Permissions::from_mode(0o777))?;
        tcp.set_nonblocking(true)?;
        unix.iter().try_for_each(|u| u.set_nonblocking(true))?;
        let text = |p: &Path| p.to_string_lossy().into_owned();
        Ok(Self { marker: text(&marker), socket: text(&socket), canary, hidden, tcp, unix })
    }
    /// Whether anybody connected. A connection waits here also when nobody has accepted it.
    fn reached(&self) -> bool {
        let quiet = |e: Option<io::Error>| e.is_some_and(|e| e.kind() == io::ErrorKind::WouldBlock);
        !(quiet(self.tcp.accept().err()) && self.unix.iter().all(|u| quiet(u.accept().err())))
    }
}

/// Runs every probe on a runner that is not qualified yet.
pub(crate) fn run(r: &Runner) -> Result<Vec<Probe>> {
    let failed = |_: io::Error| refusal("probe_setup_failed", "");
    let mut out = List::default();
    let place_outside = r.own_dir().join("canary");
    let outside = Outside::new(&place_outside).map_err(failed)?;
    let mut ws = r.allocate(Default::default(), None, vec![])?;
    symlink(&outside.marker, ws.work().join("link")).and_then(|()| place(r, &ws)).map_err(failed)?;

    if !seen_from_inside(r, &mut ws, &outside, &mut out)? {
        return Ok(out.0);
    }
    system_calls(r, &mut ws, &mut out)?;
    resources(r, &mut ws, &mut out)?;
    apart(r, &mut ws, &mut out)?;
    r.destroy(ws)?;
    fs::remove_dir_all(place_outside).map_err(failed)?;
    Ok(out.0)
}

fn seen_from_inside(r: &Runner, ws: &mut Workspace, outside: &Outside, out: &mut List) -> Result<bool> {
    let port = outside.tcp.local_addr().map_or(0, |a| a.port()).to_string();
    let ran = r.execute(ws, &[PROBE, "look", &outside.marker, &port, &outside.socket, &outside.hidden], &RunOptions::default())?;
    let Some(o) = dsi_contracts::json::parse(ran.stdout.as_bytes()).ok().filter(Value::is_object) else {
        out.add("probe.completed", false, format!("{} {} {:.600}", how(&ran), ran.detail.unwrap_or_default(), ran.stderr));
        return Ok(false);
    };
    out.add("probe.completed", ran.ok(), how(&ran));
    let every = Map::new();
    let all = o.as_object().unwrap_or(&every);
    let with = |prefix: &'static str| all.iter().filter_map(move |(k, v)| Some((k.strip_prefix(prefix)?, v)));

    let four = [ws.uid().to_string(), ws.uid().to_string(), ws.uid().to_string(), ws.uid().to_string()].join("\t");
    out.add("identity.unprivileged", ws.uid() > 65535 && o["ids"] == json!([four, four, ""]), o["ids"].clone());
    let none = |c: &Value| c.as_str().is_some_and(|c| !c.is_empty() && c.bytes().all(|b| b == b'0'));
    out.add("identity.no-capabilities", o["caps"].as_array().is_some_and(|c| c.len() == 5 && c.iter().all(none)), o["caps"].clone());
    out.add("identity.no-new-privileges", o["nnp"] == "1", o["nnp"].clone());
    out.add("identity.seccomp-filter", o["seccomp"] == "2", o["seccomp"].clone());
    out.add("secret.environment", o["env"] == json!(["HOME", "LANG", "PATH", "TMPDIR", "TZ"]), o["env"].clone());
    for k in ["marker", "marker link", "marker dots", "proc root", "proc env"] {
        out.add(format!("secret.{}", k.replace(' ', "-")), denied(&o[k]), "readable");
    }
    out.add("secret.not-in-output", !ran.stdout.contains(&outside.canary) && !ran.stderr.contains(&outside.canary), "found");
    out.add("filesystem.root-contents", o["root"] == json!(["base", "bin", "dev", "lib", "lib64", "proc", "tmp", "usr", "work"]), o["root"].clone());
    out.add("filesystem.devices", o["dev"] == json!(["full", "null", "random", "urandom", "zero"]), o["dev"].clone());
    // The same device, but not the host's own file.
    let own = |d: &Value| {
        let host = d[0].as_str().and_then(|n| fs::metadata(format!("/dev/{n}")).ok());
        host.is_some_and(|h| d[2].as_u64() == Some(h.rdev()) && d[1].as_u64().is_some_and(|x| x != h.dev()))
    };
    out.add("filesystem.own-devices", o["devs"].as_array().is_some_and(|l| l.len() == 5 && l.iter().all(own)), o["devs"].clone());
    let mut writes = 0;
    for (k, v) in with("write ") {
        // Read-only (30), not merely a refusal: the owner of a file alone would also refuse these writes and hide a mount
        // that is not read-only.
        out.add(format!("filesystem.write-{}", k.replace(' ', "-")), *v == if k == "/proc/x" { "E:2" } else { "E:30" }, v.clone());
        writes += 1;
    }
    let visible: Vec<&str> = with("exists ").filter(|(_, v)| **v != false).map(|(k, _)| k).collect();
    out.add("filesystem.host-paths-absent", visible.is_empty() && writes == 6 && with("exists ").count() == 10, visible);
    // Compared with this process, by the identity in the kernel. Counting visible processes alone passes when the host is
    // quiet.
    for (n, v) in with("ns ") {
        let here = fs::read_link(format!("/proc/self/ns/{n}")).ok().map(|p| p.to_string_lossy().into_owned());
        let real = v.as_str().is_some_and(|s| s.starts_with(&format!("{n}:[")));
        out.add(format!("namespace.{n}"), real && here.is_some_and(|h| *v != h.as_str()), v.clone());
    }
    out.add("process.parent-is-init", o["ppid"] == 1, o["ppid"].clone());
    let alone = o["pids"].as_u64().is_some_and(|n| (1..=4).contains(&n)) && o["procsys"] == false && o["host"] == "dsi-jail";
    out.add("process.own-namespace", alone, json!([o["pids"], o["procsys"], o["host"]]));
    // Nothing but these three. A pipe as standard input would be the status channel, and a job could forge its result.
    out.add("process.no-inherited-files", o["fds"] == json!(["0 /dev/null", "1 pipe", "2 pipe"]), o["fds"].clone());
    // Read from the namespace itself, so this holds without the seccomp filter.
    out.add("network.namespace", o["ifaces"] == json!(["lo"]), o["ifaces"].clone());
    for (k, v) in with("net ") {
        out.add(format!("network.{k}"), denied(v), v.clone());
    }
    out.add("network.no-connection-arrived", !outside.reached(), "arrived");
    let works = ["control work", "control tmp", "control child"].iter().all(|k| o[*k] == "ok");
    out.add("control.allowed-work", works, json!([o["control work"], o["control tmp"], o["control child"]]));
    Ok(true)
}

fn system_calls(r: &Runner, ws: &mut Workspace, out: &mut List) -> Result<()> {
    let ran = r.execute(ws, &["/work/probe", "syscalls"], &RunOptions::default())?;
    for (k, want) in EXPECTED_SYSCALLS {
        let got = ran.stdout.lines().find_map(|l| l.strip_prefix(k)?.strip_prefix(' ')?.parse::<i64>().ok());
        out.add(format!("syscall.{k}"), got.is_some_and(|n| want.contains(&n)), got.map_or_else(|| "missing".into(), Value::from));
    }
    let ran = r.execute(ws, &["/work/probe", "x32"], &RunOptions::default())?;
    out.add("syscall.x32-abi", ran.exit_signal == Some(31), how(&ran));
    Ok(())
}

fn with(limits: Limits) -> RunOptions<'static> {
    RunOptions { limits, ..RunOptions::default() }
}
fn resources(r: &Runner, ws: &mut Workspace, out: &mut List) -> Result<()> {
    let d = Limits::default;
    let ran = r.execute(ws, &["/work/probe", "forks"], &with(Limits { processes: 20, ..d() }))?;
    let n: Vec<i64> = ran.stdout.split_whitespace().filter_map(|n| n.parse().ok()).collect();
    out.add("resource.processes", matches!(n.as_slice(), [1..=19, 11]), ran.stdout.clone());
    let ran = r.execute(ws, &["/work/probe", "memory"], &with(Limits { memory_bytes: 48 * MB, ..d() }))?;
    out.add("resource.memory", ran.code.as_deref() == Some("memory_limit"), how(&ran));
    let wall = |ran: &Outcome| ran.usage.as_ref().map_or(i64::MAX, |u| u.wall_ms);
    let ran = r.execute(ws, &["/work/probe", "spin"], &with(Limits { cpu_ms: 300, wall_ms: 10_000, ..d() }))?;
    out.add("resource.cpu-time", ran.code.as_deref() == Some("cpu_limit") && wall(&ran) < 9000, how(&ran));
    // The kernel must have held the job back. Low use alone proves nothing: on a busy host a job without a limit is slow
    // too.
    let ran = r.execute(ws, &["/work/probe", "spin"], &with(Limits { cpu_millicores: 100, wall_ms: 1500, ..d() }))?;
    let held = ran.usage.as_ref().is_some_and(|u| u.cpu_ms < 600 && u.cpu_throttled.is_some_and(|n| n > 0));
    out.add("resource.cpu-share", ran.code.as_deref() == Some("wall_limit") && held, how(&ran));
    let ran = r.execute(ws, &["/usr/bin/sleep", "30"], &with(Limits { wall_ms: 300, ..d() }))?;
    out.add("resource.wall-time", ran.code.as_deref() == Some("wall_limit") && wall(&ran) < 5000, how(&ran));
    let flood = "while :; do echo xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx; done";
    let ran = r.execute(ws, &["/bin/sh", "-c", flood], &with(Limits { output_bytes: 4096, ..d() }))?;
    out.add("resource.output", ran.code.as_deref() == Some("output_limit") && ran.stdout.len() <= 4096, how(&ran));

    // A write beyond the limit sends a signal. With that signal ignored the write says why it failed.
    let mut fill = |id: &str, what: &str, limits: Limits, want: &str| -> Result<()> {
        let ran = r.execute(ws, &["/bin/sh", "-c", &format!("trap '' XFSZ; exec {PROBE} fill {what}")], &with(limits))?;
        out.add(id, ran.stdout == format!("\"{want}\""), format!("{} {:.100}", how(&ran), ran.stdout));
        // The next one needs the room.
        r.execute(ws, &["/bin/sh", "-c", "rm -f /work/f*"], &RunOptions::default()).map(|_| ())
    };
    let (full, too_big) = ("E:28", "E:27");
    fill("resource.tmp-size", "1 600 /tmp", Limits { tmp_bytes: 4 * MB, ..d() }, full)?;
    fill("resource.file-size", "1 600 /work", Limits { file_bytes: MB, ..d() }, too_big)?;
    fill("resource.work-size", "20 32 /work", Limits { memory_bytes: 1024 * MB, ..d() }, full)?;
    fill("resource.file-count", "10000 0 /tmp", d(), full)
}

fn apart(r: &Runner, ws: &mut Workspace, out: &mut List) -> Result<()> {
    // The runner proves the cgroup empty before it returns, so a completed result here means that the detached process is
    // gone.
    let ran = r.execute(ws, &["/work/probe", "orphan"], &RunOptions::default())?;
    let left = crate::host::members(ws.id())?.len();
    out.add("cleanup.detached-process", ran.ok() && ran.stdout == "started\n" && left == 0, how(&ran));
    let mut other = r.allocate(Default::default(), None, vec![])?;
    let ran = r.execute(&mut other, &["/usr/bin/ls", "/work", "/tmp"], &RunOptions::default())?;
    out.add("cleanup.no-shared-state", ran.ok() && ran.stdout == "/tmp:\n\n/work:\n", ran.stdout);
    // Both at the same time: what one uses up must not be missing for the other.
    let mut greedy = r.allocate(Default::default(), None, vec![])?;
    [&greedy, &other].into_iter().try_for_each(|w| place(r, w)).map_err(|_| refusal("probe_setup_failed", ""))?;
    let (enough, held) = (AtomicBool::new(false), greedy.work().join("held"));
    let (holding, has, ran) = std::thread::scope(|s| {
        let options = || RunOptions { cancel: Some(&enough), ..with(Limits { wall_ms: 20_000, ..Limits::default() }) };
        let first = s.spawn(move || r.execute(&mut greedy, &["/work/probe", "timers", "1000000", "hold"], &options()).map(|_| greedy));
        let mut has = 0i64;
        for _ in 0..400 {
            has = fs::read_to_string(&held).ok().and_then(|t| t.trim().parse().ok()).unwrap_or(0);
            if has > 0 {
                break;
            }
            std::thread::sleep(Duration::from_millis(25));
        }
        let ran = r.execute(&mut other, &["/work/probe", "timers", "100"], &RunOptions::default());
        enough.store(true, Ordering::SeqCst);
        (first.join(), has, ran)
    });
    let ran = ran?;
    out.add("resource.timers-of-other-jobs", has > 0 && ran.status == Status::Completed && ran.stdout == "100\n", format!("{has} {}", ran.stdout));
    let Ok(greedy) = holding else { return Err(refusal("probe_setup_failed", "")) };
    let dir = other.dir().to_owned();
    r.destroy(greedy?)?;
    r.destroy(other)?;
    out.add("cleanup.workspace-removed", !dir.exists() && crate::host::mounts_under(&dir).is_empty(), "left");
    Ok(())
}
