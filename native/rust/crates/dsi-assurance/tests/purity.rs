//! Translated from `test/domain/replay/purity.test.mjs`: the library reads no
//! file, network, process, environment, clock or unseeded randomness.
#[test]
fn the_library_depends_on_its_arguments_only() {
    let mut files = 0;
    for entry in std::fs::read_dir(concat!(env!("CARGO_MANIFEST_DIR"), "/src")).unwrap() {
        let path = entry.unwrap().path();
        let text = std::fs::read_to_string(&path).unwrap();
        for line in text.lines().filter(|l| !l.trim_start().starts_with("//")) {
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
    assert!(files > 3, "{files} files");
}
