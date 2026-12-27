//! What the terminal lends to the command.
use dsi_anomaly::Kind;
use dsi_anomaly::command::{Host, Read, run};
use std::fs::File;
use std::io::{BufWriter, Read as _, Stdout, Write, stderr, stdout};
use std::time::Instant;

struct Terminal {
    start: Instant,
    out: BufWriter<Stdout>,
    written: std::io::Result<()>,
}
impl Host for Terminal {
    fn out(&mut self, text: &str) {
        if self.written.is_ok() {
            self.written = self.out.write_all(text.as_bytes());
        }
    }
    fn err(&mut self, text: &str) {
        // Nobody can be told that standard error is closed.
        let _ = stderr().write_all(text.as_bytes());
    }
    fn read(&mut self, path: &str, max: u64) -> Read {
        let mut bytes = vec![];
        // The limit counts what is read, because the size of a file can change or be unknown.
        match File::open(path).and_then(|f| f.take(max.saturating_add(1)).read_to_end(&mut bytes)) {
            Ok(n) if u64::try_from(n).is_ok_and(|n| n <= max) => Read::Bytes(bytes),
            Ok(_) => Read::TooLarge,
            Err(_) => Read::Unreadable,
        }
    }
    fn clock(&mut self) -> u64 {
        u64::try_from(self.start.elapsed().as_nanos()).unwrap_or(u64::MAX)
    }
}
/// Runs the command with the arguments of this process and gives its exit code.
pub fn command() -> u8 {
    let Ok(argv) = std::env::args_os().skip(1).map(std::ffi::OsString::into_string).collect::<Result<Vec<String>, _>>() else {
        eprintln!("usage: argument_not_utf8");
        return Kind::Usage.exit();
    };
    let mut host = Terminal { start: Instant::now(), out: BufWriter::new(stdout()), written: Ok(()) };
    let done = run(&argv, &mut host);
    let written = host.written.and_then(|()| host.out.flush());
    match (done, written) {
        (Err(e), _) => {
            // The detail names a field or a place in the file, and never what is there.
            eprintln!("{}: {e}{}", e.kind.name(), e.detail.as_ref().map(|d| format!(": {d}")).unwrap_or_default());
            e.kind.exit()
        }
        (Ok(()), Err(_)) => {
            eprintln!("unavailable: output_closed");
            Kind::Unavailable.exit()
        }
        (Ok(()), Ok(())) => 0,
    }
}
