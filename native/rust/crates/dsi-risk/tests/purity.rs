//! Translated from `test/domain/replay/purity.test.mjs`: the library reads no
//! file, network, process, environment, clock or unseeded randomness.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a test may fail loudly
use std::path::Path;

fn check(dir: &Path) -> usize {
    let mut files = 0;
    for entry in std::fs::read_dir(dir).unwrap() {
        let path = entry.unwrap().path();
        if path.is_dir() {
            files += check(&path);
            continue;
        }
        for line in std::fs::read_to_string(&path).unwrap().lines().filter(|l| !l.trim_start().starts_with("//")) {
            for word in [
                "std::fs",
                "std::net",
                "std::process",
                "std::env::",
                "std::time",
                "std::thread",
                "std::io",
                "SystemTime",
                "Instant::",
                "RandomState",
                "rand::",
                "static mut",
                "extern \"",
            ] {
                assert!(!line.contains(word), "{}: {line}", path.display());
            }
        }
        files += 1;
    }
    files
}
#[test]
fn the_library_depends_on_its_arguments_only() {
    let files = check(Path::new(concat!(env!("CARGO_MANIFEST_DIR"), "/src")));
    assert!(files > 20, "{files} files");
}
