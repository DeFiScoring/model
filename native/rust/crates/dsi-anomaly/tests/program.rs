//! The program as a process: its exit codes, its two outputs and a file that does not exist.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a test may fail loudly
use dsi_anomaly::synthetic::FAMILIES;
use sha2::{Digest, Sha256};
use std::process::{Command, Output, Stdio};

fn call(argv: &[&str]) -> Output {
    Command::new(env!("CARGO_BIN_EXE_dsi-anomaly")).args(argv).stdin(Stdio::null()).output().unwrap()
}
fn text(b: &[u8]) -> &str {
    std::str::from_utf8(b).unwrap()
}
#[test]
fn a_family_gives_its_verdicts_on_standard_output_and_its_digest_on_standard_error() {
    let families = call(&["families"]);
    assert_eq!((families.status.code(), text(&families.stdout).lines().collect::<Vec<_>>()), (Some(0), FAMILIES.to_vec()));
    let r = call(&["run", "outlier_feed", "--seed", "dev-1"]);
    let last: serde_json::Value = serde_json::from_slice(&r.stderr).unwrap();
    assert_eq!(r.status.code(), Some(0));
    assert!(last["digest"].is_string() && last["score"].is_object());
    assert_eq!(
        Sha256::digest(&r.stdout).iter().map(|b| format!("{b:02x}")).collect::<String>(),
        "7e6f42c70d903ae499110d8982eb5b5d3c25804cbbae73b098690cc4d64591d6",
        "the output of `dsi anomalies` in JavaScript"
    );
}
#[test]
fn a_refusal_has_the_shared_exit_code_and_does_not_repeat_the_argument() {
    for (argv, code, line) in [
        (&[][..], 2, "usage: unknown_action\n"),
        (&["run", "canary"], 2, "usage: unknown_family\n"),
        (&["replay", "/nonexistent/canary"], 2, "usage: unreadable_tape\n"),
        (&["replay", "/"], 2, "usage: unreadable_tape\n"),
        (&["bench", "--events", "5"], 2, "usage: bad_event_count\n"),
    ] {
        let r = call(argv);
        assert_eq!((r.status.code(), text(&r.stdout), text(&r.stderr)), (Some(code), "", line), "{argv:?}");
    }
}
#[cfg(target_os = "linux")]
#[test]
fn an_endless_file_and_a_full_disk_are_refused() {
    let r = call(&["replay", "/dev/zero"]);
    assert_eq!((r.status.code(), text(&r.stderr)), (Some(3), "refused: file_too_large\n"));
    let full = std::fs::OpenOptions::new().write(true).open("/dev/full").unwrap();
    let r = Command::new(env!("CARGO_BIN_EXE_dsi-anomaly")).arg("families").stdout(full).output().unwrap();
    assert_eq!((r.status.code(), text(&r.stderr)), (Some(6), "unavailable: output_closed\n"));
}
#[test]
fn a_file_within_the_limit_is_read_and_the_clock_moves() {
    let dir = std::env::temp_dir().join(format!("dsi-anomaly-{}", std::process::id()));
    std::fs::create_dir(&dir).unwrap();
    let path = dir.join("tape.json");
    std::fs::write(&path, "{}").unwrap();
    let r = call(&["replay", path.to_str().unwrap()]);
    std::fs::remove_dir_all(&dir).unwrap();
    assert_eq!((r.status.code(), text(&r.stderr)), (Some(2), "usage: bad_tape\n"), "the content is what is refused");
    let r = call(&["bench", "--events", "1000"]);
    let v: serde_json::Value = serde_json::from_slice(&r.stdout).unwrap();
    assert!(v["nanoseconds"]["total"].as_u64().unwrap() > 0, "{v}");
}
