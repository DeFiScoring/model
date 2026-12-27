//! A supervisor that a test kills while its job runs: `supervisor STATE_DIR REPO SHA`.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]
#[path = "../tests/common/mod.rs"]
mod common;
use std::path::Path;

fn main() {
    let a: Vec<String> = std::env::args().skip(1).collect();
    let r = dsi_isolation::runner::Runner::prepare(common::setup(Path::new(&a[0]))).unwrap();
    let mut ws = r.create_workspace(Path::new(&a[1]), &a[2], &[]).unwrap();
    println!("{}", ws.id());
    r.run(&mut ws, &["/bin/sh", "-c", "echo 1 > /work/started; sleep 300 & sleep 300"], &Default::default()).unwrap();
}
