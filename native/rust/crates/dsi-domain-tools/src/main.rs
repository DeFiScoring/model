//! `dsi-domain-tools`: calculations of the domain crates for programs in another language.
use dsi_domain_tools::command::{USAGE, run};
use rustix::event::{PollFd, PollFlags, Timespec, poll};
use std::io::{stdin, stdout};
use std::process::ExitCode;

/// True when the reader of standard output is gone. A file never says so.
fn hung_up() -> bool {
    let out = stdout();
    let mut fds = [PollFd::new(&out, PollFlags::empty())];
    let now = Timespec { tv_sec: 0, tv_nsec: 0 };
    poll(&mut fds, Some(&now)).is_ok() && fds[0].revents().intersects(PollFlags::ERR | PollFlags::HUP | PollFlags::NVAL)
}

fn main() -> ExitCode {
    let argv: Result<Vec<String>, _> = std::env::args_os().skip(1).map(std::ffi::OsString::into_string).collect();
    let (Ok(argv), Ok(dir)) = (argv, std::env::current_dir()) else {
        eprintln!("usage: surroundings_unreadable");
        return ExitCode::from(dsi_contracts::Kind::Usage.exit());
    };
    match run(&argv, &dir, &mut stdin().lock(), &mut stdout(), &hung_up) {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            let usage = if e.code == "command_usage" { USAGE } else { "" };
            eprintln!("{}: {} {usage}", e.kind.name(), e.code);
            ExitCode::from(e.kind.exit())
        }
    }
}
