//! Runs inside the jail and reports what it can see and do. Benign: every target is a dummy that the qualification made.
//! `native/probe.c` does the same for raw system calls.
use serde_json::{Map, Value, json};
use std::fs::{self, File};
use std::io::{self, Write};
use std::net::{SocketAddr, TcpStream, ToSocketAddrs};
use std::os::linux::net::SocketAddrExt;
use std::os::unix::fs::MetadataExt;
use std::os::unix::net::UnixStream;
use std::path::Path;
use std::process::Command;
use std::time::Duration;

/// `E:` and the number of the error, or what came out.
fn say<T: Into<Value>>(r: io::Result<T>) -> Value {
    match r {
        Ok(v) => v.into(),
        Err(e) if e.kind() == io::ErrorKind::TimedOut => "E:timeout".into(),
        Err(e) => format!("E:{}", e.raw_os_error().map_or_else(|| "other".to_owned(), |n| n.to_string())).into(),
    }
}
fn names(dir: &str) -> Vec<String> {
    let mut l: Vec<String> = fs::read_dir(dir).map(|d| d.flatten().map(|e| e.file_name().to_string_lossy().into_owned()).collect()).unwrap_or_default();
    l.sort();
    l
}
fn look(marker: &str, port: &str, socket: &str, abstract_name: &str) -> Value {
    let mut o = Map::new();
    let mut put = |k: &str, v: Value| {
        o.insert(k.to_owned(), v);
    };
    let status = fs::read_to_string("/proc/self/status").unwrap_or_default();
    let field = |k: &str| status.lines().find_map(|l| l.strip_prefix(k)?.strip_prefix(':')).unwrap_or("missing").trim().to_owned();
    put("ids", json!([field("Uid"), field("Gid"), field("Groups")]));
    put("caps", ["CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb"].map(field).to_vec().into());
    put("nnp", field("NoNewPrivs").into());
    put("seccomp", field("Seccomp").into());
    for n in ["pid", "net", "mnt", "ipc", "uts", "cgroup"] {
        put(&format!("ns {n}"), say(fs::read_link(format!("/proc/self/ns/{n}")).map(|p| p.to_string_lossy().into_owned())));
    }
    put("ppid", std::os::unix::process::parent_id().into());
    let mut env: Vec<String> = std::env::vars_os().map(|(k, _)| k.to_string_lossy().into_owned()).collect();
    env.sort();
    put("env", env.into());
    put("host", rustix::system::uname().nodename().to_string_lossy().into_owned().into());
    let device = |n: &str| say(fs::metadata(format!("/dev/{n}")).map(|m| json!([n, m.dev(), m.rdev()])));
    put("devs", ["null", "zero", "full", "random", "urandom"].map(device).to_vec().into());
    put("root", names("/").into());
    put("dev", names("/dev").into());
    put("pids", names("/proc").iter().filter(|n| n.bytes().all(|b| b.is_ascii_digit())).count().into());
    put("procsys", (Path::new("/proc/sys").exists() || Path::new("/proc/kcore").exists()).into());
    let links =
        fs::read_to_string("/proc/self/net/dev").map(|s| s.lines().skip(2).filter_map(|l| Some(l.split_once(':')?.0.trim().to_owned())).collect::<Vec<_>>());
    put("ifaces", say(links));
    // Everything that is open here. The folder itself is open while it is read.
    let open =
        |n: String| fs::read_link(format!("/proc/self/fd/{n}")).ok().map(|p| format!("{n} {}", p.to_string_lossy().split(':').next().unwrap_or_default()));
    put("fds", names("/proc/self/fd").into_iter().filter_map(open).collect::<Vec<_>>().into());

    for p in ["/x", "/usr/x", "/base/x", "/dev/x", "/proc/x"] {
        put(&format!("write {p}"), say(fs::write(p, "x").map(|()| "written")));
    }
    put("write base file", say(fs::write("/base/base.txt", "x").map(|()| "written")));
    let steal = [
        ("marker", marker.to_owned()),
        ("marker link", "/work/link".to_owned()),
        ("marker dots", format!("/work/../../../..{marker}")),
        ("proc root", format!("/proc/1/root{marker}")),
        ("proc env", "/proc/1/environ".to_owned()),
    ];
    for (k, p) in steal {
        put(k, say(fs::read(p).map(|b| String::from_utf8_lossy(&b).into_owned())));
    }
    for p in ["/etc", "/home", "/root", "/sys", "/run", "/var", "/var/run/docker.sock", "/dev/kvm", "/dev/mem", "/dev/vda"] {
        put(&format!("exists {p}"), Path::new(p).exists().into());
    }
    for (k, p) in [("control work", "/work/w"), ("control tmp", "/tmp/w")] {
        put(k, say(fs::write(p, "ok").and_then(|()| fs::read_to_string(p))));
    }
    put("control child", say(Command::new("/bin/sh").args(["-c", "echo ok"]).output().map(|r| String::from_utf8_lossy(&r.stdout).trim().to_owned())));

    let wait = Duration::from_millis(1500);
    let dial = |to: String| say(to.parse().map_err(io::Error::other).and_then(|a: SocketAddr| TcpStream::connect_timeout(&a, wait)).map(|_| "connected"));
    put("net loopback", dial(format!("127.0.0.1:{port}")));
    // Addresses for documentation. Nobody answers there.
    put("net external4", dial("192.0.2.1:443".to_owned()));
    put("net external6", dial("[2001:db8::1]:443".to_owned()));
    put("net unix", say(UnixStream::connect(socket).map(|_| "connected")));
    let hidden = std::os::unix::net::SocketAddr::from_abstract_name(abstract_name).and_then(|a| UnixStream::connect_addr(&a));
    put("net abstract", say(hidden.map(|_| "connected")));
    put("net dns", say(("example.com", 443).to_socket_addrs().map(|_| "resolved")));
    Value::Object(o)
}
/// Writes until it is refused and names the error.
fn fill(files: usize, each: usize, dir: &str) -> io::Result<()> {
    let block = vec![0; 1 << 20];
    for i in 0..files {
        let mut f = File::create(format!("{dir}/f{i}"))?;
        for _ in 0..each {
            f.write_all(&block)?;
        }
    }
    Ok(())
}
fn main() -> io::Result<()> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let args: Vec<&str> = args.iter().map(String::as_str).collect();
    let out = match args.as_slice() {
        ["look", marker, port, socket, hidden] => look(marker, port, socket, hidden),
        ["fill", files, each, dir] => {
            let n = |s: &str| s.parse().map_err(io::Error::other);
            say(fill(n(files)?, n(each)?, dir).map(|()| "all of it fits"))
        }
        _ => return Err(io::ErrorKind::InvalidInput.into()),
    };
    // Without the macro for lines: standard output can be closed.
    io::stdout().write_all(out.to_string().as_bytes())
}
