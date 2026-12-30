//! Reproduce the six report digests that cannot be read from the standard set summaries.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic)] // a test may fail loudly
#[path = "../examples/finality_study.rs"]
#[allow(dead_code)] // reuse the report, not the example's terminal entry point
mod finality_study;
mod sets;

use dsi_replay::canonical::digest;
use serde_json::{Value, json};
use sets::report::{Study, study, tapes};
use std::path::Path;

const THIRD: [&str; 4] = ["iqr", "std", "ewma", "fixed"];

#[test]
fn all_six_supplemental_reports_match_the_frozen_digests() {
    let path = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../../migration/domain/monitoring/vectors/outputs.v1.json");
    let lock: Value = serde_json::from_slice(&std::fs::read(path).expect("the frozen outputs")).expect("json");
    let verify = |name: &str, make: &dyn Fn() -> Value| {
        let wanted = lock["reports"][name].as_str().expect("a frozen report digest");
        assert_eq!(wanted.len(), 64, "{name}");
        if !cfg!(debug_assertions) {
            let report = make();
            let actual = if name == "finality" {
                // This historical entry pins the ordered verdicts of all 336 tapes.
                assert_eq!(report["schema"], "dsi.finality-study/1");
                assert_eq!(report["seeds"], 6);
                assert_eq!(report["families"].as_object().unwrap().len(), 56);
                report["output_digest"].as_str().unwrap().to_owned()
            } else {
                digest(&report).unwrap()
            };
            assert_eq!(actual, wanted, "{name}");
            let marker = json!({"report": name, "build": "release", "digest": actual});
            println!("dsi.anomaly-extra-report/1 {marker}");
        }
    };
    for method in THIRD {
        verify(&format!("third.{method}"), &|| {
            let mut s = Study::default();
            for tape in tapes("third") {
                s.add(&tape(), method);
            }
            assert_eq!(s.outputs.len(), 120);
            s.report("third", method)
        });
    }
    verify("estimators", &study);
    verify("finality", &|| finality_study::report(6, json!({})));
    if cfg!(debug_assertions) {
        println!("supplemental release reports checked: 0 of 6 (debug only verifies manifest entries)");
    }
}
