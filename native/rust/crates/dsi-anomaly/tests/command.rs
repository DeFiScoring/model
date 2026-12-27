//! The command with a host that keeps everything in memory.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a test may fail loudly
mod common;
use common::dev;
use dsi_anomaly::command::{Host, MAX_BYTES, Read, run};
use dsi_anomaly::synthetic::{FAMILIES, Scenario};
use serde_json::{Value, json};

#[derive(Default)]
struct Memory {
    file: Option<Vec<u8>>,
    out: String,
    err: String,
    now: u64,
}
impl Host for Memory {
    fn out(&mut self, text: &str) {
        self.out.push_str(text);
    }
    fn err(&mut self, text: &str) {
        self.err.push_str(text);
    }
    fn read(&mut self, _: &str, max: u64) -> Read {
        assert_eq!(max, MAX_BYTES);
        self.file.clone().map_or(Read::Unreadable, |bytes| if bytes.is_empty() { Read::TooLarge } else { Read::Bytes(bytes) })
    }
    fn clock(&mut self) -> u64 {
        self.now += 1_000;
        self.now
    }
}
/// Standard output, standard error, and the error as its code with the detail.
fn call(argv: &[&str], file: Option<&str>) -> (String, String, Option<(&'static str, Option<String>)>) {
    let mut host = Memory { file: file.map(|f| f.as_bytes().to_vec()), ..Memory::default() };
    let argv: Vec<String> = argv.iter().map(|s| (*s).to_owned()).collect();
    let e = run(&argv, &mut host).err();
    (host.out, host.err, e.map(|e| (e.code, e.detail)))
}
fn tape(x: &Scenario) -> Value {
    json!({ "start": x.start, "end": x.end, "calibration": { "from": x.from, "to": x.start }, "records": x.records, "labels": x.labels })
}
#[test]
fn replaying_a_tape_from_a_file_gives_the_same_events_as_the_built_in_scenario() {
    let x = dev("outlier_feed");
    let (a, last, e) = call(&["replay", "tape.json"], Some(&tape(&x).to_string()));
    assert_eq!(e, None);
    let (b, same, _) = call(&["run", "outlier_feed", "--seed", "test-1"], None);
    assert_eq!((&a, a.lines().count()), (&b, 160));
    assert_eq!(call(&["run", "outlier_feed", "--seed=test-1"], None).0, b);
    assert_ne!(call(&["run", "outlier_feed"], None).0, b, "another seed");
    let (last, same): (Value, Value) = (serde_json::from_str(&last).unwrap(), serde_json::from_str(&same).unwrap());
    assert_eq!((&last["digest"], &last["score"]), (&same["digest"], &same["score"]));
    assert_eq!(last["score"]["recall"]["rate"], 1.0);
    let mut plain = tape(&x);
    plain.as_object_mut().unwrap().remove("labels");
    let (out, last, _) = call(&["replay", "tape.json"], Some(&plain.to_string()));
    assert_eq!((out, last.contains("score")), (a, false), "labels are optional and change nothing");
}
#[test]
fn a_bad_tape_is_refused_by_its_place_and_never_repeated() {
    let good = tape(&dev("outlier_feed"));
    let code = |text: &str| {
        let (out, err, e) = call(&["replay", "tape.json"], Some(text));
        assert!(out.is_empty() && err.is_empty() && !format!("{e:?}").contains("secret"));
        e.unwrap()
    };
    let with = |f: &dyn Fn(&mut Value)| {
        let mut v = good.clone();
        f(&mut v);
        code(&v.to_string())
    };
    assert_eq!(with(&|v| v["records"][1]["id"] = json!("secret marker")), ("bad_anomaly_record", Some("record 1: id".into())));
    assert_eq!(with(&|v| v["records"] = json!("secret")).0, "bad_tape");
    assert_eq!(with(&|v| v["end"] = json!("secret")).0, "bad_tape");
    assert_eq!(with(&|v| v["labels"] = json!([{ "subject": "secret" }])).0, "bad_tape");
    assert_eq!(with(&|v| v["calibration"]["to"] = v["calibration"]["from"].clone()).0, "bad_tape", "the window has to end at the start");
    assert_eq!(with(&|v| v["calibration"]["from"] = v["start"].clone()).0, "bad_calibration_window");
    assert_eq!((code("{").0, code("").0), ("unreadable_tape", "file_too_large"));
}
#[test]
fn bad_arguments_are_refused() {
    let cases: [(&[&str], &str); 16] = [
        (&[], "unknown_action"),
        (&["send"], "unknown_action"),
        (&["bench", "x"], "unknown_action"),
        (&["run"], "missing_argument"),
        (&["replay"], "missing_argument"),
        (&["run", "quiet", "--seed"], "missing_argument"),
        (&["run", "quiet", "--seed", "--baseline"], "missing_argument"),
        (&["run", "nope"], "unknown_family"),
        (&["run", "quiet", "x"], "too_many_arguments"),
        (&["run", "quiet", "--loud"], "unknown_option"),
        (&["bench", "--baseline=yes"], "unknown_option"),
        (&["bench", "--events", "5"], "bad_event_count"),
        (&["bench", "--events", "5000001"], "bad_event_count"),
        (&["bench", "--events", "many"], "bad_event_count"),
        (&["bench", "--restarts", "101"], "bad_event_count"),
        (&["replay", "/nonexistent"], "unreadable_tape"),
    ];
    for (argv, want) in cases {
        assert_eq!(call(argv, None).2.map(|e| e.0), Some(want), "{argv:?}");
    }
    assert_eq!(call(&["families"], None).0.lines().collect::<Vec<_>>(), FAMILIES);
}
#[test]
fn a_bench_reports_counts_digests_and_times_of_the_host_clock() {
    let of = |argv: &[&str]| -> Value { serde_json::from_str(&call(argv, None).0).unwrap() };
    let (a, b) = (of(&["bench", "--events", "2000"]), of(&["bench", "--events=2000", "--restarts=2"]));
    assert_eq!((&a["digest"], &a["records"], &b["restarts"]), (&b["digest"], &b["records"], &json!(2)));
    assert_eq!((&a["nanoseconds"]["p50"], &a["nanoseconds"]["max"], &a["records_per_second"]), (&json!(1_000), &json!(1_000), &json!(1_000_000)));
    let simple = of(&["bench", "--events", "2000", "--baseline"]);
    assert!(simple["verdicts"].as_i64().unwrap() > 0 && simple["digest"] != a["digest"]);
}
