//! Two small helpers beside the anchor that need no database lock. Neither can
//! allow anything: if they fail, order or a log line is lost, never a refusal.
use dsi_policy::canonical::canonical;
use rustix::fs::OFlags;
use rustix::time::{clock_gettime, ClockId};
use serde_json::Value;
use std::fs::{self, DirBuilder, File, OpenOptions};
use std::io::{self, ErrorKind, Read, Write};
use std::os::unix::fs::{DirBuilderExt, FileExt, OpenOptionsExt};
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

pub(crate) fn random_hex(bytes: usize) -> io::Result<String> {
    let mut b = vec![0; bytes];
    getrandom::fill(&mut b).map_err(|_| io::Error::other("no randomness"))?;
    Ok(b.iter().map(|x| format!("{x:02x}")).collect())
}
pub(crate) fn pause(ms: u64) {
    std::thread::sleep(Duration::from_millis(ms));
}
pub(crate) fn private_dir(d: &Path) -> io::Result<()> {
    DirBuilder::new().recursive(true).mode(0o700).create(d)
}
fn names(dir: &Path) -> Vec<String> {
    let mut l: Vec<_> = fs::read_dir(dir)
        .into_iter()
        .flatten()
        .filter_map(|e| e.ok()?.file_name().into_string().ok())
        .collect();
    l.sort();
    l
}
fn remove(f: &Path) -> io::Result<()> {
    match fs::remove_file(f) {
        Err(e) if e.kind() != ErrorKind::NotFound => Err(e),
        _ => Ok(()),
    }
}

/// A waiter that has not shown up for this long loses its place, so a crashed or stopped process holds up nobody.
const STALE: Duration = Duration::from_millis(400);
const BEAT: Duration = Duration::from_millis(50);
const PATIENCE_URGENT: Duration = Duration::from_secs(1);
const PATIENCE: Duration = Duration::from_secs(4);

/// `^[01]-\d{15}-\d{20,}-[0-9a-f]{8}$`
fn is_ticket(n: &str) -> bool {
    let p: Vec<&str> = n.split('-').collect();
    let digits = |s: &str| s.bytes().all(|b| b.is_ascii_digit());
    p.len() == 4
        && matches!(p[0], "0" | "1")
        && p[1].len() == 15
        && digits(p[1])
        && p[2].len() >= 20
        && digits(p[2])
        && p[3].len() == 8
        && p[3].bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
}

/// Who asks for the write lock next. SQLite lets waiters sleep longer and
/// longer, so a process that writes without a pause always wins. Here a waiter
/// leaves a ticket, and nobody goes ahead of an older one.
pub(crate) struct Queue(pub PathBuf);

impl Queue {
    /// A link instead of the folder is no queue.
    fn usable(&self) -> bool {
        fs::symlink_metadata(&self.0).is_ok_and(|m| m.is_dir())
    }
    /// The waiters, first one first. Only names in the form of a ticket count or are ever removed.
    fn waiting(&self) -> Vec<String> {
        if !self.usable() {
            return vec![];
        }
        let mut l = names(&self.0);
        l.retain(|n| is_ticket(n));
        l
    }
    /// A time in the future is stale too: the clock was ahead and its owner may be gone. One who still waits renews it.
    fn live(&self, name: &str) -> bool {
        let Ok(at) = fs::metadata(self.0.join(name)).and_then(|m| m.modified()) else {
            return false;
        };
        let now = SystemTime::now();
        now.duration_since(at).unwrap_or_else(|e| e.duration()) < STALE
    }
    fn keep(&self, file: &Path) -> io::Result<()> {
        match OpenOptions::new().write(true).custom_flags(OFlags::NOFOLLOW.bits() as i32).open(file) {
            Ok(f) => f.set_modified(SystemTime::now()),
            Err(_) => {
                private_dir(&self.0)?;
                if self.usable() {
                    OpenOptions::new().write(true).create_new(true).mode(0o600).open(file)?;
                }
                Ok(())
            }
        }
    }

    /// Calls `attempt` until it returns true, in turn. Returns false when `limit` has passed. The clock for the wait is
    /// monotonic: the wall clock may be what is broken.
    ///
    /// The order is a courtesy. After its patience a waiter tries for the lock whatever tickets there are, so neither a
    /// forged ticket nor a stream of urgent ones can keep out a withdrawal or anybody else.
    pub fn take<E>(&self, limit: Duration, urgent: bool, mut attempt: impl FnMut() -> Result<bool, E>) -> Result<bool, E> {
        if self.waiting().is_empty() && attempt()? {
            return Ok(true);
        }
        let begin = Instant::now();
        let wall = SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_millis();
        let t = clock_gettime(ClockId::Monotonic);
        // Without randomness two waiters of one nanosecond would share a place. They still both get the lock in turn.
        let salt = random_hex(4).unwrap_or_else(|_| format!("{:08x}", std::process::id()));
        let mine = format!(
            "{}-{wall:015}-{:020}-{salt}",
            u8::from(!urgent),
            i128::from(t.tv_sec) * 1_000_000_000 + i128::from(t.tv_nsec)
        );
        let file = self.0.join(&mine);
        struct Gone<'a>(&'a Path);
        impl Drop for Gone<'_> {
            fn drop(&mut self) {
                // If this fails, the ticket goes stale.
                let _ = fs::remove_file(self.0);
            }
        }
        let _gone = Gone(&file);
        let mut kept: Option<Instant> = None;
        loop {
            let now = Instant::now();
            if kept.is_none_or(|k| now - k > BEAT) {
                // Without a ticket this one waits as before, only without a place.
                let _ = self.keep(&file);
                kept = Some(now);
            }
            let mut first = true;
            if now - begin < if urgent { PATIENCE_URGENT } else { PATIENCE } {
                for name in self.waiting() {
                    if name >= mine {
                        break;
                    }
                    if self.live(&name) {
                        first = false;
                        break;
                    }
                    let _ = fs::remove_file(self.0.join(name));
                }
            }
            if first && attempt()? {
                return Ok(true);
            }
            if begin.elapsed() >= limit {
                return Ok(false);
            }
            pause(1);
        }
    }
}

/// The writers look at the size first, so their log ends just behind `MAX_LOG`. Whatever lies behind `MAX_READ` is not from them.
const MAX_LOG: u64 = 262_144;
const MAX_READ: u64 = 2 * MAX_LOG;
const MAX_MORE: u64 = 1_048_576;

/// Never through a link: it could lead to any other file. What was opened is what gets checked, because the path could
/// lead elsewhere a moment later. A pipe never makes anybody wait.
fn open_plain(o: &mut OpenOptions, file: &Path) -> io::Result<(File, u64)> {
    let f = o
        .mode(0o600)
        .custom_flags((OFlags::NOFOLLOW | OFlags::NONBLOCK).bits() as i32)
        .open(file)?;
    let m = f.metadata()?;
    if m.is_file() {
        Ok((f, m.len()))
    } else {
        Err(io::Error::other("not a log file"))
    }
}
/// The audit takes any value that has a canonical form and is not deep. One odd line must not keep the others out.
fn plain(v: &Value, depth: u8) -> bool {
    match v {
        Value::Array(l) => depth < 8 && l.iter().all(|x| plain(x, depth + 1)),
        Value::Object(m) => depth < 8 && m.values().all(|x| plain(x, depth + 1)),
        _ => true,
    }
}

/// What one file of refusals held.
pub(crate) struct Batch {
    pub entries: Vec<Value>,
    pub unreadable: u64,
    pub only_counted: u64,
    pub exact: bool,
    /// The place up to which the file was read.
    pub until: u64,
}

/// Refusals while a stop is announced. They must not wait for the database, so they go to a file first. The next
/// transaction that may write takes them into the audit. Beyond a limit only their number is kept.
pub(crate) struct RefusalLog {
    dir: PathBuf,
    name: &'static str,
}

impl RefusalLog {
    pub fn new(dir: &Path, name: &'static str) -> Self {
        Self { dir: dir.to_owned(), name }
    }
    fn files(&self) -> [String; 2] {
        [self.name.to_owned(), format!("{}.more", self.name)]
    }
    pub fn note(&self, entry: &Value) {
        let [log, more] = self.files().map(|n| self.dir.join(n));
        let size = |f: &Path| fs::metadata(f).map_or(0, |m| m.len());
        let append =
            |f: &Path, text: &str| open_plain(OpenOptions::new().append(true).create(true), f).and_then(|(mut x, _)| x.write_all(text.as_bytes()));
        // If this fails, it is still a refusal.
        let _ = if size(&log) < MAX_LOG {
            append(&log, &format!("{entry}\n"))
        } else if size(&more) < MAX_MORE {
            append(&more, ".")
        } else {
            Ok(())
        };
    }
    fn taken(&self) -> Vec<String> {
        let prefixes = self.files().map(|n| format!("{n}.taken-"));
        let mut l = names(&self.dir);
        l.retain(|n| prefixes.iter().any(|p| n.starts_with(p)));
        l
    }
    pub fn pending(&self) -> bool {
        self.files().iter().any(|n| self.dir.join(n).exists()) || !self.taken().is_empty()
    }
    /// Takes both files over, each by itself, so that a crash in between loses neither. `record(name, read)` has to be
    /// durable when it returns. It calls `read(from)` with the place up to which it already has this file.
    pub fn take<E: From<io::Error>>(&self, mut record: impl FnMut(&str, &dyn Fn(u64) -> io::Result<Batch>) -> Result<u64, E>) -> Result<(), E> {
        for n in self.files() {
            match fs::rename(self.dir.join(&n), self.dir.join(format!("{n}.taken-{}", random_hex(12)?))) {
                // Nothing there, or another process was faster.
                Err(e) if e.kind() == ErrorKind::NotFound => {}
                other => other?,
            }
        }
        let mut failed = None;
        for name in self.taken() {
            // One odd file does not keep the others out.
            if let Err(e) = self.one(&name, &mut record) {
                failed.get_or_insert(e);
            }
        }
        failed.map_or(Ok(()), Err)
    }
    fn one<E: From<io::Error>>(
        &self,
        name: &str,
        record: &mut impl FnMut(&str, &dyn Fn(u64) -> io::Result<Batch>) -> Result<u64, E>,
    ) -> Result<(), E> {
        let file = self.dir.join(name);
        let counted = name.starts_with(&format!("{}.more.", self.name));
        let read = |from: u64| Self::read(&file, counted, from);
        loop {
            let gone = || matches!(fs::symlink_metadata(&file), Err(e) if e.kind() == ErrorKind::NotFound);
            let until = match record(name, &read) {
                // Another process has finished it. A file goes only after its content is durable.
                Err(_) if gone() => return Ok(()),
                r => r?,
            };
            // Somebody may have opened the file before it was renamed and write to it only now. So look again before it goes.
            match fs::symlink_metadata(&file) {
                Err(e) if e.kind() == ErrorKind::NotFound => return Ok(()),
                Err(e) => return Err(e.into()),
                Ok(m) if m.len() == until => return Ok(remove(&file)?),
                Ok(_) => {}
            }
        }
    }
    fn read(file: &Path, counted: bool, from: u64) -> io::Result<Batch> {
        let (f, size) = open_plain(OpenOptions::new().read(true), file)?;
        if counted {
            return Ok(Batch {
                entries: vec![],
                unreadable: 0,
                only_counted: size.saturating_sub(from),
                exact: size < MAX_MORE,
                until: size,
            });
        }
        let mut raw = vec![0; size.min(MAX_READ).saturating_sub(from) as usize];
        let mut n = 0;
        while n < raw.len() {
            match f.read_at(&mut raw[n..], from + n as u64)? {
                0 => break,
                got => n += got,
            }
        }
        let mut out = Batch {
            entries: vec![],
            unreadable: u64::from(size > MAX_READ),
            only_counted: 0,
            exact: size <= MAX_READ,
            until: size,
        };
        for line in raw[..n].split(|b| *b == b'\n').filter(|l| !l.is_empty()) {
            let v: Option<Value> = serde_json::from_slice(line).ok();
            let good = |v: &Value| {
                v.is_object() && dsi_policy::shapes::as_integer(&v["at"]).is_some() && v["event"].is_string() && plain(v, 0) && canonical(v).is_ok()
            };
            match v.filter(good) {
                Some(v) => out.entries.push(v),
                None => out.unreadable += 1,
            }
        }
        Ok(out)
    }
}

/// A file from outside, read once and whole, up to `max` bytes.
pub fn read_bounded(file: &Path, max: u64) -> io::Result<Vec<u8>> {
    let (f, _) = open_plain(OpenOptions::new().read(true), file)?;
    let mut out = Vec::new();
    f.take(max + 1).read_to_end(&mut out)?;
    if out.len() as u64 > max {
        return Err(io::Error::other("file too large"));
    }
    Ok(out)
}
