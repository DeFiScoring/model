//! Translated from `test/domain/replay/replay.test.mjs`.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic, clippy::float_arithmetic)] // a test may fail loudly
use dsi_replay::cache::{self, Outcome, Store};
use dsi_replay::canonical::digest;
use dsi_replay::evidence::{instant, to_text};
use dsi_replay::faults::{End, Fault, Plan, crawl, smallest_failure};
use dsi_replay::ledger::*;
use dsi_replay::prng::{Prng, for_all};
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet, HashMap};

const START: i64 = 1_767_225_600_000; // 2026-01-01T00:00:00Z

fn ts(min: i64, sec: i64) -> String {
    to_text(START + (min * 60 + sec) * 1000)
}
fn t(min: i64) -> String {
    ts(min, 0)
}
fn item(over: Value) -> Value {
    let mut b = json!({"source_id": "s1", "partition": "p1", "subject_id": "x", "event_id": "e1", "observed_at": t(0), "source_revision": 1, "status": "observed",
        "value": "10", "licence": "ok", "owner": "synthetic", "upstream_group": "g1"});
    let o = b.as_object_mut().unwrap();
    o.extend(over.as_object().unwrap().clone());
    if !o.contains_key("raw_digest") {
        let raw = digest(&json!([o["source_id"], o["subject_id"], o["event_id"], o["source_revision"], o["value"]])).unwrap();
        o.insert("raw_digest".into(), raw.into());
    }
    b
}
fn fail(over: Value) -> Value {
    let mut b = json!({"status": "unavailable", "value": null, "reason": "provider_timeout"});
    b.as_object_mut().unwrap().extend(over.as_object().unwrap().clone());
    item(b)
}
fn without(mut v: Value, key: &str) -> Value {
    v.as_object_mut().unwrap().remove(key);
    v
}
struct L {
    l: Ledger,
    n: usize,
}
fn mk() -> L {
    L { l: Ledger::new(600, &["ok"]), n: 0 }
}
fn counts(d: Delivery) -> Counts {
    match d {
        Delivery::Applied(c) | Delivery::Partial(c) | Delivery::Failed(c) | Delivery::Replayed(c) => c,
        Delivery::AttemptIdReused => panic!("refused"),
    }
}
fn send(l: &mut Ledger, id: &str, at: &str, items: &[Value]) -> dsi_replay::Result<Delivery> {
    l.deliver(&Batch { attempt_id: id, known_at: at, items, checkpoint: None, interrupt_after: None })
}

#[test]
fn a_retry_must_reuse_the_same_stream_and_cursor() {
    let mut ledger = mk().l;
    let at = t(1);
    let items = [item(json!({}))];
    let page = |checkpoint| Batch { attempt_id: "one", known_at: &at, items: &items, checkpoint, interrupt_after: None };
    ledger.deliver(&page(Some(("source-a", json!(1))))).unwrap();
    assert!(matches!(ledger.deliver(&page(Some(("source-a", json!(1))))).unwrap(), Delivery::Replayed(_)));
    for substituted in [None, Some(("source-b", json!(1))), Some(("source-a", json!(2)))] {
        assert_eq!(ledger.deliver(&page(substituted)).unwrap(), Delivery::AttemptIdReused);
    }
    assert_eq!(ledger.checkpoint("source-a"), Some(&json!(1)));
    assert_eq!(ledger.checkpoint("source-b"), None);
    assert_eq!(ledger.counts(), (1, 0, 0));
}

#[test]
fn a_cursor_past_the_frozen_page_count_is_corrupt() {
    let mut ledger = mk().l;
    let at = t(1);
    let page = vec![item(json!({}))];
    ledger.deliver(&Batch { attempt_id: "old", known_at: &at, items: &page, checkpoint: Some(("stream", json!(3))), interrupt_after: None }).unwrap();
    let before = ledger.economic_digest().unwrap();
    let result = crawl(&mut ledger, &[page], &Plan::new("stream", &[]), &mut Prng::new(1), || t(2));
    assert_eq!(result.unwrap_err().code, "checkpoint_after_end");
    assert_eq!(ledger.checkpoint("stream"), Some(&json!(3)));
    assert_eq!(ledger.economic_digest().unwrap(), before);
}
impl L {
    fn put(&mut self, min: i64, items: &[Value]) -> Delivery {
        self.n += 1;
        send(&mut self.l, &format!("t{}", self.n), &t(min), items).unwrap()
    }
    fn read(&self, min: i64) -> Reading {
        self.of("x", min)
    }
    fn of(&self, subject: &str, min: i64) -> Reading {
        self.l.read("s1", "p1", subject, &t(min)).unwrap()
    }
    fn value(&self, min: i64) -> String {
        let r = self.read(min);
        r.value.unwrap_or_else(|| r.status.name().into())
    }
    fn publish(&mut self, run: &str, known: i64, as_of: i64, parts: &[(&str, Want)]) -> Option<Vec<String>> {
        let m: Manifest = parts.iter().map(|(n, w)| ((*n).to_string(), w.clone())).collect();
        self.l.publish(run, &t(known), &t(as_of), Some(&m)).unwrap()
    }
    fn incomplete(&self, min: i64) -> Vec<String> {
        self.l.current_cohort(&t(min)).unwrap().newer_incomplete.into_iter().map(|x| x.0).collect()
    }
    fn cohort(&self, min: i64) -> Option<Run> {
        self.l.current_cohort(&t(min)).unwrap().cohort
    }
}
fn names(xs: &[&str]) -> Want {
    Want::Subjects(xs.iter().map(|s| (*s).to_string()).collect())
}

#[test]
fn as_of_reads_never_see_a_later_correction() {
    let mut l = mk();
    l.put(1, &[item(json!({}))]);
    assert_eq!(counts(l.put(5, &[item(json!({"source_revision": 2, "value": "12"}))])).revision, 1);
    assert_eq!([0, 1, 4, 5].map(|m| l.value(m)), ["missing", "10", "10", "12"]);
    assert_eq!(l.l.counts().0, 2);
}

#[test]
fn an_older_restatement_that_arrives_late_does_not_replace_the_newer_one() {
    let mut l = mk();
    l.put(1, &[item(json!({}))]);
    l.put(2, &[item(json!({"source_revision": 3, "value": "13"}))]);
    assert_eq!(counts(l.put(3, &[item(json!({"source_revision": 2, "value": "12"}))])).late_revision, 1);
    assert_eq!(l.value(3), "13");
}

#[test]
fn duplicates_attempt_replay_attempt_reuse_and_conflicting_revisions() {
    let mut l = mk();
    let a = [item(json!({}))];
    assert!(matches!(send(&mut l.l, "A", &t(1), &a).unwrap(), Delivery::Applied(_)));
    assert!(matches!(send(&mut l.l, "A", &t(1), &a).unwrap(), Delivery::Replayed(Counts { new: 1, .. })));
    assert_eq!(send(&mut l.l, "A", &t(1), &[item(json!({"value": "11"}))]).unwrap(), Delivery::AttemptIdReused);
    assert_eq!(counts(l.put(2, &[a[0].clone(), a[0].clone()])).duplicate, 2);
    assert_eq!(l.l.counts().0, 1);
    assert!(matches!(l.put(3, &[item(json!({"value": "99"}))]), Delivery::Failed(_)));
    assert_eq!(l.l.dead()[0].reason, "conflicting_revision");
    assert_eq!(l.value(3), "10");
    assert_eq!(send(&mut l.l, "late", &t(1), &[item(json!({"event_id": "z"}))]).unwrap_err().code, "known_at_went_backwards");
}

#[test]
fn a_delivery_that_stops_after_any_write_leaves_nothing_behind() {
    let items = [item(json!({})), item(json!({"source_revision": 2, "value": "12"})), item(json!({"event_id": "e2"})), item(json!({"source_id": ""}))];
    let at = t(1);
    let page = |interrupt_after| Batch { attempt_id: "one", known_at: &at, items: &items, checkpoint: Some(("s", json!({"page": 1}))), interrupt_after };
    let mut whole = mk();
    whole.l.deliver(&page(None)).unwrap();
    let empty = mk().l.economic_digest().unwrap();
    for i in 0..6 {
        let mut l = mk();
        assert_eq!(l.l.deliver(&page(Some(i))).unwrap_err().code, "injected_interruption", "{i}");
        assert_eq!((l.l.economic_digest().unwrap(), l.l.counts(), l.l.dead().len(), l.l.checkpoint("s")), (empty.clone(), (0, 0, 0), 0, None));
        assert!(matches!(l.l.deliver(&page(None)).unwrap(), Delivery::Partial(_)));
        assert_eq!(l.l.economic_digest(), whole.l.economic_digest());
        assert_eq!(l.l.counts(), (3, 1, 0));
        assert_eq!(counts(l.put(1, &[items[1].clone()])).duplicate, 1);
    }
    assert!(mk().l.deliver(&page(Some(6))).is_ok(), "four items, the attempt and the checkpoint are six writes");
}

#[test]
fn a_retraction_finds_the_block_by_content() {
    let mut l = mk();
    l.put(1, &[item(json!({"chain_ref": {"network": "n", "hash": "h1"}}))]);
    assert!(l.l.retract(&json!({"hash": "h1", "network": "n"}), &t(2)).unwrap());
    assert_eq!(l.read(3).status, Status::Missing);
}

#[test]
fn statuses_stay_distinct() {
    let mut l = mk();
    assert_eq!(l.read(0).status, Status::Missing);
    l.put(1, &[item(json!({}))]);
    l.put(6, &[fail(json!({"event_id": "e2", "observed_at": t(5)}))]);
    let f = l.read(6);
    assert_eq!((f.status, f.value), (Status::Unavailable, None));
    assert_eq!(f.last_known, Some(LastKnown { value: "10".into(), observed_at: t(0), age_seconds: 360 }));
    l.put(7, &[item(json!({"subject_id": "zero", "status": "observed_zero", "value": "0", "observed_at": t(7)}))]);
    assert_eq!((l.of("zero", 7).status, l.of("zero", 7).value.as_deref()), (Status::ObservedZero, Some("0")));
    let old = l.of("zero", 18);
    assert_eq!((old.status, old.value, old.last_known.unwrap().value), (Status::Stale, None, "0".into()));
    assert_eq!(l.of("zero", 17).status, Status::ObservedZero);
    l.put(19, &[item(json!({"subject_id": "lic", "licence": "unknown", "observed_at": t(19)}))]);
    assert_eq!((l.of("lic", 19).status, l.of("lic", 19).value), (Status::Withheld, None));
    l.put(20, &[item(json!({"subject_id": "d", "status": "disputed", "value": null, "reason": "sources_disagree", "observed_at": t(20)}))]);
    assert_eq!(l.of("d", 20).status, Status::Disputed);
    l.put(21, &[fail(json!({"subject_id": "lic", "event_id": "e9", "observed_at": t(21)}))]);
    assert_eq!(l.of("lic", 21).last_known, None, "a withheld value must not leak as last known");
}

#[test]
fn item_validation() {
    let why = |v: Value| Fact::from_item(&v).err();
    assert_eq!(why(item(json!({}))), None);
    for (over, code) in [
        (json!({"value": "0"}), "zero_status_mismatch"),
        (json!({"status": "observed_zero", "value": "1"}), "zero_status_mismatch"),
        (json!({"value": 5}), "bad_value"),
        (json!({"value": null}), "bad_value"),
        (json!({"value": "1e5"}), "bad_value"),
        (json!({"status": "unavailable", "value": "0", "reason": "x"}), "value_on_non_observation"),
        (json!({"status": "unavailable", "value": null}), "missing_reason"),
        (json!({"status": "unavailable", "value": null, "reason": ""}), "missing_reason"),
        (json!({"source_revision": 0}), "bad_source_revision"),
        (json!({"source_revision": 1.5}), "bad_source_revision"),
        (json!({"source_revision": "1"}), "bad_source_revision"),
        (json!({"source_revision": 9_007_199_254_740_992_i64, "raw_digest": "0".repeat(64)}), "bad_source_revision"),
        (json!({"observed_at": "2026-02-30T00:00:00Z"}), "bad_observed_at"),
        (json!({"status": "fine"}), "bad_status"),
        (json!({"status": "stale", "value": null, "reason": "x"}), "bad_status"),
        (json!({"raw_digest": "x"}), "missing_raw_digest"),
        (json!({"raw_digest": "A".repeat(64)}), "missing_raw_digest"),
        (json!({"subject_id": ""}), "missing_subject_id"),
        (json!({"event_id": 7}), "missing_event_id"),
        (json!({"licence": 7}), "bad_licence"),
        (json!({"chain_ref": {"position": 9_007_199_254_740_993_i64}}), "bad_chain_ref"),
    ] {
        assert_eq!(why(item(over.clone())), Some(code), "{over}");
    }
    assert_eq!(why(without(fail(json!({})), "value")), Some("value_on_non_observation"), "an absent value is not a stated null");
    assert_eq!(why(item(json!({"source_revision": 1.0}))), None);
    assert_eq!(why(Value::Null), Some("malformed"));
    let mut l = mk();
    assert!(matches!(l.put(1, &[item(json!({})), Value::Null]), Delivery::Partial(_)));
    assert_eq!(l.l.counts().1, 1);
    let huge = item(json!({"event_id": "e2", "value": u64::MAX, "raw_digest": "0".repeat(64)}));
    assert!(matches!(l.put(1, &[item(json!({"event_id": "e3"})), huge]), Delivery::Partial(_)), "one bad item does not keep the page out");
    assert_eq!((l.l.counts().0, l.l.counts().1), (2, 2));
}

#[test]
fn orphaned_rows_vanish_once_it_is_known_and_the_replacement_counts_once() {
    let mut l = mk();
    let at = |hash: &str| json!({"chain": "synthetic:1", "position": 5, "hash": hash});
    l.put(1, &[item(json!({"chain_ref": at("a")}))]);
    assert!(l.l.retract(&at("a"), &t(3)).unwrap());
    l.put(3, &[item(json!({"chain_ref": at("b"), "value": "20"}))]);
    assert_eq!([l.value(2), l.value(3)], ["10", "20"]);
    assert!(!l.l.retract(&at("a"), &t(4)).unwrap());
    assert_eq!((l.l.visible(&t(4)).unwrap().len(), l.l.counts().0), (1, 2));
}

#[test]
fn a_partial_crawl_keeps_the_last_complete_cohort_and_shows_its_age() {
    let mut l = mk();
    let both = [("p1", Want::Count(1)), ("p2", Want::Count(1))];
    l.put(1, &[item(json!({})), item(json!({"partition": "p2"}))]);
    assert_eq!(l.publish("r1", 1, 1, &both), Some(vec![]));
    let first = l.cohort(1).unwrap().digest;
    l.put(12, &[item(json!({"event_id": "e2", "observed_at": t(12), "value": "11"}))]);
    assert_eq!(l.publish("r2", 12, 12, &both).unwrap(), ["partition_incomplete:p2:0/1"]);
    assert_eq!(l.l.publish("r3", &t(13), &t(13), None).unwrap().unwrap(), ["manifest_missing"]);
    assert_eq!(l.publish("r4", 13, 13, &[]).unwrap(), ["manifest_empty"]);
    let c = l.l.current_cohort(&t(13)).unwrap();
    let run = c.cohort.unwrap();
    assert_eq!((run.run_id.as_str(), &run.digest, c.age_seconds), ("r1", &first, Some(720)));
    assert_eq!(l.incomplete(13), ["r2", "r3", "r4"]);
    assert_eq!(l.cohort(0), None);
    l.put(
        14,
        &[
            item(json!({"event_id": "e2", "observed_at": t(12), "value": "11.5", "source_revision": 2})),
            item(json!({"partition": "p2", "event_id": "e2", "observed_at": t(13)})),
        ],
    );
    assert_eq!(l.publish("r5", 14, 14, &both), Some(vec![]));
    assert!(l.incomplete(14).is_empty());
    assert_eq!(l.cohort(13).unwrap().digest, first, "history is not rewritten");
    assert_eq!(l.l.publish("r5", &t(14), &t(14), None).unwrap(), None);
}

#[test]
fn identical_upstream_feeds_are_one_source_and_disagreement_is_disputed() {
    let v = |source_id, value, upstream_group| Quote { source_id, value: Some(value), upstream_group, status: Status::Observed };
    let c = |qs: &[Quote]| corroborate(qs, "0.01").unwrap();
    let (g, h) = (Some("g"), Some("h"));
    assert_eq!(c(&[v("a", "100", g), v("b", "100", g)]).status, "single_source");
    assert_eq!(c(&[v("a", "100", g), v("b", "100", h)]).status, "corroborated");
    assert_eq!(c(&[v("a", "100", g), v("b", "99", h)]).status, "corroborated");
    assert_eq!(c(&[v("a", "100", g), v("b", "98.99", h)]).status, "disputed");
    assert_eq!(c(&[v("a", "100", g), v("b", "50", g)]).status, "disputed");
    let unknown = c(&[v("a", "100", None), v("b", "100", h)]);
    assert_eq!((unknown.status, unknown.independence.unknown_upstream), ("single_source", vec!["a".to_string()]));
    assert_eq!(c(&[Quote { source_id: "a", value: None, upstream_group: None, status: Status::Unavailable }]).status, "missing");
    let zero = |id, up| Quote { status: Status::ObservedZero, ..v(id, "0", up) };
    assert_eq!(c(&[zero("a", g), zero("b", h)]).status, "corroborated");
}

#[test]
fn lineage_to_raw_bytes() {
    let mut l = mk();
    let body = json!({"price": "10"});
    l.put(1, &[item(json!({"raw_digest": digest(&body).unwrap()}))]);
    let at = t(1);
    let rows = l.l.visible(&at).unwrap();
    assert_eq!(trace_lineage(rows[0], Some(&body)).unwrap(), None);
    assert_eq!(trace_lineage(rows[0], None).unwrap(), Some("raw_missing"));
    assert_eq!(trace_lineage(rows[0], Some(&json!({"price": "11"}))).unwrap(), Some("raw_altered"));
}

#[derive(Default)]
struct Kv {
    m: HashMap<String, String>,
    down: bool,
    puts: usize,
}
impl Store for Kv {
    fn get(&self, key: &str) -> Result<Option<String>, String> {
        if self.down { Err("kv down".into()) } else { Ok(self.m.get(key).cloned()) }
    }
    fn put(&mut self, key: &str, text: &str) -> Result<(), String> {
        if self.down {
            return Err("kv down".into());
        }
        self.puts += 1;
        self.m.insert(key.into(), text.into());
        Ok(())
    }
}
fn id<'a>(subject_id: &'a str, cohort: &'a str) -> cache::Id<'a> {
    cache::Id { subject_id, cohort, policy: "v1" }
}
fn good() -> Value {
    json!({"status": "observed", "value": "10", "observed_at": t(1), "known_at": t(1)})
}
fn with(over: Value) -> Value {
    let mut g = good();
    g.as_object_mut().unwrap().extend(over.as_object().unwrap().clone());
    g
}

#[test]
fn cache_errors_are_not_misses_and_future_knowledge_is_not_served() {
    let (mut kv, x) = (Kv::default(), id("x", "r1"));
    let get = |kv: &Kv, x: &cache::Id, now: String, as_of: i64| cache::get(kv, x, &now, &t(as_of)).unwrap();
    assert_eq!(get(&kv, &x, t(1), 1), Outcome::Miss);
    cache::put(&mut kv, &x, &good(), &t(1), 60, 10).unwrap();
    assert_eq!(get(&kv, &x, ts(1, 59), 1), Outcome::Hit(good()));
    assert_eq!(get(&kv, &x, t(2), 2), Outcome::Stale(good()));
    assert_eq!(get(&kv, &x, t(1), 0), Outcome::NotYetKnown);
    assert_eq!(get(&kv, &id("x", "r2"), t(1), 1), Outcome::Miss);
    let f = id("f", "r1");
    let failed = json!({"status": "unavailable", "value": null, "known_at": t(1)});
    cache::put(&mut kv, &f, &failed, &t(1), 60, 10).unwrap();
    assert_eq!(get(&kv, &f, ts(1, 9), 1), Outcome::Hit(failed.clone()));
    assert_eq!(get(&kv, &f, ts(1, 10), 1), Outcome::Stale(failed));
    let mut down = Kv { down: true, ..Kv::default() };
    assert_eq!(get(&down, &x, t(1), 1), Outcome::Failed("store_error"));
    assert_eq!(cache::put(&mut down, &x, &good(), &t(1), 60, 10).unwrap_err().code, "store_error");
    for v in kv.m.values_mut() {
        *v = v.replace("\"value\":\"10\"", "\"value\":\"99\"");
    }
    assert_eq!(get(&kv, &x, t(1), 1), Outcome::Failed("corrupt"));
    for broken in ["{", "null", "{}", "[]", "{\"entry\":{},\"seal\":\"\"}"] {
        kv.m.values_mut().for_each(|v| *v = broken.into());
        assert_eq!(get(&kv, &x, t(1), 1), Outcome::Failed("corrupt"), "{broken}");
    }
}

#[test]
fn cache_refuses_future_queries_and_inconsistent_entries_with_valid_seals() {
    let (mut kv, x) = (Kv::default(), id("x", "r1"));
    cache::put(&mut kv, &x, &good(), &t(1), 60, 10).unwrap();
    assert_eq!(cache::get(&kv, &x, &t(0), &t(1)).unwrap_err().code, "as_of_after_now");
    let key = x.key().unwrap();
    let base: Value = serde_json::from_str(&kv.m[&key]).unwrap();
    for (field, value) in [("/entry/v", json!(2)), ("/entry/reading/status", json!("unavailable")), ("/entry/reading/observed_at", json!(t(2)))] {
        let mut changed = base.clone();
        *changed.pointer_mut(field).unwrap() = value;
        changed["seal"] = digest(&changed["entry"]).unwrap().into();
        kv.m.insert(key.clone(), changed.to_string());
        assert_eq!(cache::get(&kv, &x, &t(1), &t(1)).unwrap(), Outcome::Failed("corrupt"), "{field}");
    }
}

#[test]
fn an_entry_under_the_wrong_key_is_corrupt() {
    let (mut kv, x, y) = (Kv::default(), id("x", "r1"), id("y", "r1"));
    cache::put(&mut kv, &x, &good(), &t(1), 60, 10).unwrap();
    let text = kv.m[&x.key().unwrap()].clone();
    kv.m.insert(y.key().unwrap(), text);
    assert_eq!(cache::get(&kv, &y, &t(1), &t(1)).unwrap(), Outcome::Failed("corrupt"));
}

#[test]
fn a_cached_value_ages_from_its_observation() {
    let (mut kv, x) = (Kv::default(), id("x", "r1"));
    cache::put(&mut kv, &x, &good(), &t(30), 60, 10).unwrap();
    assert!(matches!(cache::get(&kv, &x, &t(30), &t(30)).unwrap(), Outcome::Stale(_)));
    cache::put(&mut kv, &x, &json!({"status": "unavailable", "value": null, "known_at": t(30)}), &t(30), 60, 10).unwrap();
    assert_eq!(cache::get(&kv, &x, &t(30), &t(29)).unwrap(), Outcome::NotYetKnown);
    // A failure ages from now, also when it says when it was observed.
    cache::put(&mut kv, &x, &json!({"status": "unavailable", "value": null, "known_at": t(30), "observed_at": t(1)}), &t(30), 60, 10).unwrap();
    assert!(matches!(cache::get(&kv, &x, &ts(30, 9), &t(30)).unwrap(), Outcome::Hit(_)));
}

#[test]
fn every_cache_refusal_stores_nothing() {
    let (mut kv, x) = (Kv::default(), id("x", "r"));
    for (reading, code) in [
        (with(json!({"status": "observed_zero", "value": "5"})), "zero_status_mismatch"),
        (with(json!({"value": "0/1"})), "zero_status_mismatch"),
        (with(json!({"value": "0.00"})), "zero_status_mismatch"),
        (with(json!({"value": null})), "bad_value"),
        (with(json!({"value": "x"})), "bad_value"),
        (with(json!({"status": "fine"})), "bad_status"),
        (without(good(), "observed_at"), "observed_at_required"),
        (without(good(), "known_at"), "known_at_required"),
        (with(json!({"status": "unavailable", "value": "0"})), "failure_with_value"),
        (with(json!({"observed_at": t(2)})), "time_order"),
        (with(json!({"observed_at": t(6), "known_at": t(6)})), "time_order"),
        (json!({"status": "unavailable", "value": null, "known_at": t(1), "observed_at": "soon"}), "bad_observed_at"),
    ] {
        assert_eq!(cache::put(&mut kv, &x, &reading, &t(5), 60, 10).unwrap_err().code, code, "{reading}");
    }
    assert_eq!(kv.puts, 0);
    assert!(cache::put(&mut kv, &x, &good(), &t(1), 60, 10).is_ok(), "a reading known this instant");
}

// ---- seeded fault rehearsal against a separately written expectation -------
type Pages = Vec<Vec<Value>>;
fn make_pages(r: &mut Prng) -> Pages {
    let mut all = vec![];
    for e in 0..r.int(2, 12).unwrap() {
        let subject = format!("{}{e}", r.pick(&["x", "y"]));
        for v in 1..=r.int(1, 3).unwrap() {
            all.push(item(json!({"subject_id": subject, "event_id": format!("e{e}"), "source_revision": v, "value": r.int(1, 99).unwrap().to_string()})));
        }
    }
    r.shuffle(&mut all);
    let size = usize::try_from(r.int(1, 4).unwrap()).unwrap();
    all.chunks(size).map(<[Value]>::to_vec).collect()
}
fn expected(pages: &Pages) -> BTreeMap<String, String> {
    let mut best: BTreeMap<String, (i64, String)> = BTreeMap::new();
    for i in pages.iter().flatten() {
        let (rev, value) = (i["source_revision"].as_i64().unwrap(), i["value"].as_str().unwrap());
        let e = best.entry(format!("{}|{}", i["subject_id"], i["event_id"])).or_insert((0, String::new()));
        if rev > e.0 {
            *e = (rev, value.into());
        }
    }
    best.into_iter().map(|(k, v)| (k, v.1)).collect()
}
fn outcome(l: &Ledger) -> BTreeMap<String, String> {
    let at = t(59);
    l.visible(&at).unwrap().into_iter().map(|r| (format!("{:?}|{:?}", r.fact.subject_id, r.fact.event_id), r.fact.value.clone().unwrap())).collect()
}
fn ticking() -> impl FnMut() -> String {
    let mut now = START + 60_000;
    move || {
        now += 1;
        to_text(now)
    }
}
fn same<T: PartialEq + std::fmt::Debug>(a: T, b: T) -> Result<(), String> {
    if a == b { Ok(()) } else { Err(format!("{a:?} is not {b:?}")) }
}

#[test]
fn every_fault_plan_converges_on_the_fault_free_ledger() {
    let generate = |r: &mut Prng| {
        let pages = make_pages(r);
        let last = i64::try_from(pages.len()).unwrap() - 1;
        let plan: Vec<_> = (0..r.int(0, 8).unwrap()).map(|_| (usize::try_from(r.int(0, last).unwrap()).unwrap(), *r.pick(&Fault::ALL))).collect();
        (pages, plan, r.next_u64())
    };
    for_all(31, 400, generate, |(pages, faults, seed)| {
        let (mut a, mut b) = (mk().l, mk().l);
        let complete = End::Complete { rejected: 0 };
        same(crawl(&mut a, pages, &Plan::new("s", &[]), &mut Prng::new(*seed), ticking()).unwrap().0, complete)?;
        let plan = Plan { max_retries: 10, crash_after: usize::try_from(seed % 4).unwrap(), ..Plan::new("s", faults) };
        same(crawl(&mut b, pages, &plan, &mut Prng::new(*seed), ticking()).unwrap().0, complete)?;
        same(a.economic_digest(), b.economic_digest())?;
        same(outcome(&b), expected(pages))?;
        same(b.counts().0, pages.iter().flatten().count())
    });
}

#[test]
fn page_and_item_order_do_not_change_the_result() {
    let generate = |r: &mut Prng| {
        let pages = make_pages(r);
        let mut other = pages.clone();
        r.shuffle(&mut other);
        other.iter_mut().for_each(|p| r.shuffle(p));
        (pages, other)
    };
    let go = |pages: &Pages| {
        let mut l = mk().l;
        for (i, p) in pages.iter().enumerate() {
            send(&mut l, &i.to_string(), &ts(1, i64::try_from(i).unwrap()), p).unwrap();
        }
        l.economic_digest()
    };
    for_all(32, 200, generate, |(a, b)| same(go(a), go(b)));
}

#[test]
fn exhausted_retries_stop_with_a_reason_and_keep_the_checkpoint() {
    let mut l = mk().l;
    let pages = vec![vec![item(json!({}))], vec![item(json!({"event_id": "e2"}))]];
    let plan = Plan { max_retries: 3, ..Plan::new("s", &[(1, Fault::Timeout); 9]) };
    let (end, _) = crawl(&mut l, &pages, &plan, &mut Prng::new(1), ticking()).unwrap();
    assert_eq!(end, End::Stopped { reason: "retries_exhausted", at: 1 });
    assert_eq!((l.checkpoint("s"), l.counts().0), (Some(&json!(1)), 1));
}

#[test]
fn a_real_refusal_during_an_injected_crash_is_not_hidden_as_one_more_retry() {
    let mut l = mk();
    l.put(5, &[item(json!({}))]);
    let faults = [(0, Fault::CrashBeforeCommit); 2];
    let plan = Plan { max_retries: 1, ..Plan::new("s", &faults) };
    let e = crawl(&mut l.l, &[vec![item(json!({"event_id": "e2"}))]], &plan, &mut Prng::new(1), || t(1)).unwrap_err();
    assert_eq!(e.code, "known_at_went_backwards");
}

#[test]
fn a_seeded_checkpoint_defect_is_caught_and_reduced_to_one_fault() {
    // Defect: the checkpoint is saved outside the page transaction, before it commits.
    let pages = [vec![item(json!({}))], vec![item(json!({"event_id": "e2"})), item(json!({"event_id": "e3"}))], vec![item(json!({"event_id": "e4"}))]];
    // The crash ends the process here, so the next loop resumes from the saved checkpoint.
    let fails = |plan: &[(usize, Fault)]| {
        let (mut l, mut saved, mut clock) = (mk().l, 0, ticking());
        while saved < pages.len() {
            let i = saved;
            saved = i + 1;
            let crash = plan.iter().find(|p| p.0 == i).is_some_and(|p| p.1 == Fault::CrashBeforeCommit);
            let _ =
                l.deliver(&Batch { attempt_id: &i.to_string(), known_at: &clock(), items: &pages[i], checkpoint: None, interrupt_after: crash.then_some(0) });
        }
        l.counts().0 != 4
    };
    let plan = [(0, Fault::Timeout), (2, Fault::DuplicatePage), (1, Fault::CrashBeforeCommit), (0, Fault::ReorderedItems)];
    assert_eq!(smallest_failure(&plan, fails).unwrap(), [(1, Fault::CrashBeforeCommit)]);
    assert_eq!(smallest_failure(&[], fails), None);
}

#[test]
fn a_cohort_counts_subjects_that_read_as_values_not_rows() {
    let mut twice = mk();
    twice.put(1, &[item(json!({})), item(json!({"event_id": "e2", "value": "11"})), fail(json!({"subject_id": "y"}))]);
    assert_eq!(twice.publish("r", 1, 1, &[("p1", Want::Count(2))]).unwrap(), ["partition_incomplete:p1:1/2"]);
    assert_eq!(twice.publish("r2", 1, 1, &[("p1", names(&["x", "y"]))]).unwrap(), ["partition_incomplete:p1:1/2"]);
    let mut lost = mk();
    lost.put(1, &[item(json!({}))]);
    lost.put(3, &[fail(json!({"event_id": "e2", "observed_at": t(3)}))]);
    assert_eq!(lost.publish("r", 3, 3, &[("p1", Want::Count(1))]).unwrap().len(), 1);
    let mut licence = mk();
    licence.put(1, &[item(json!({"licence": "unknown"}))]);
    assert_eq!(licence.publish("r", 1, 1, &[("p1", Want::Count(1))]).unwrap().len(), 1);
    let mut other = mk();
    other.put(1, &[item(json!({})), item(json!({"subject_id": "z"}))]);
    assert_eq!(other.publish("r", 1, 1, &[("p1", names(&["x", "y"]))]).unwrap().len(), 1);
    assert_eq!(other.publish("r2", 1, 1, &[("p1", names(&["x", "z", "x"]))]), Some(vec![]), "a name listed twice is one subject");
    assert_eq!(other.publish("r3", 1, 1, &[("p1", Want::Count(0))]).unwrap(), ["partition_expects_nothing:p1"]);
    assert_eq!(other.publish("r4", 1, 1, &[("p1", names(&["x"]))]).unwrap().len(), 1, "an unexpected subject");
}

#[test]
fn a_backfill_never_replaces_newer_data_and_a_future_as_of_is_refused() {
    let mut l = mk();
    let x = [("p1", names(&["x"]))];
    l.put(1, &[item(json!({}))]);
    l.put(9, &[item(json!({"event_id": "e2", "observed_at": t(9), "value": "20"}))]);
    assert_eq!(l.publish("new", 9, 9, &x), Some(vec![]));
    assert_eq!(l.publish("backfill", 12, 1, &x), Some(vec![]));
    assert_eq!(l.cohort(12).unwrap().run_id, "new");
    assert_eq!(l.l.publish("future", &t(12), &t(20), None).unwrap_err().code, "as_of_after_known_at");
}

#[test]
fn a_block_that_becomes_canonical_again_counts_from_then_on() {
    let mut l = mk();
    let at = json!({"chain": "synthetic:1", "position": 5, "hash": "a"});
    l.put(1, &[item(json!({"chain_ref": at}))]);
    let before = l.l.economic_digest();
    l.l.retract(&at, &t(2)).unwrap();
    assert_ne!(l.l.economic_digest(), before);
    assert!(l.l.restore(&at, &t(3)).unwrap());
    assert_eq!([1, 2, 3].map(|m| l.value(m)), ["10", "missing", "10"]);
    assert_eq!(l.l.economic_digest(), before);
    assert!(!l.l.restore(&at, &t(4)).unwrap());
}

#[test]
fn an_attempt_can_be_replayed_after_the_clock_moved() {
    let mut l = mk();
    let a = [item(json!({}))];
    send(&mut l.l, "A", &t(1), &a).unwrap();
    l.put(5, &[item(json!({"event_id": "e2", "observed_at": t(4)}))]);
    assert!(matches!(send(&mut l.l, "A", &t(1), &a).unwrap(), Delivery::Replayed(_)));
    let mut m = mk();
    m.put(1, &a);
    assert_eq!(counts(m.put(2, &[item(json!({"observed_at": t(0).replace('Z', ".000Z"), "raw_digest": a[0]["raw_digest"]}))])).duplicate, 1);
    assert_eq!(m.l.counts().0, 1);
}

#[test]
fn a_crawl_that_rejects_items_says_so() {
    let pages = [vec![item(json!({"value": 5}))], vec![item(json!({}))]];
    let end = crawl(&mut mk().l, &pages, &Plan::new("s", &[]), &mut Prng::new(1), || t(1)).unwrap().0;
    assert_eq!(end, End::Complete { rejected: 1 });
}

#[test]
fn a_backfill_hides_no_newer_failure_and_retracted_members_are_counted() {
    let mut l = mk();
    let at = json!({"chain": "synthetic:1", "position": 5, "hash": "a"});
    l.put(1, &[item(json!({"chain_ref": at}))]);
    l.publish("bad", 6, 5, &[("p1", Want::Count(2))]);
    l.publish("backfill", 7, 1, &[("p1", Want::Count(1))]);
    let retracted = |l: &L, m| l.l.current_cohort(&t(m)).unwrap().retracted_members;
    assert_eq!((l.incomplete(7), retracted(&l, 7)), (vec!["bad".to_string()], 0));
    l.l.retract(&at, &t(8)).unwrap();
    assert_eq!((retracted(&l, 8), retracted(&l, 7)), (1, 0));
}

#[test]
fn the_retry_limit_is_exact_and_no_fault_leaves_a_trace() {
    let go = |fault, times: usize, max_retries| {
        let (faults, pages) = (vec![(0, fault); times], [vec![item(json!({}))]]);
        crawl(&mut mk().l, &pages, &Plan { max_retries, ..Plan::new("s", &faults) }, &mut Prng::new(1), || t(1)).unwrap()
    };
    let stopped = End::Stopped { reason: "retries_exhausted", at: 0 };
    let mut late = mk();
    late.put(5, &[item(json!({"event_id": "e9"}))]);
    let crash = [(0, Fault::CrashBeforeCommit)];
    let refused = crawl(&mut late.l, &[vec![item(json!({}))]], &Plan::new("s", &crash), &mut Prng::new(1), || t(1));
    assert_eq!(refused.unwrap_err().code, "known_at_went_backwards", "a crash hides no refusal");
    assert_eq!((go(Fault::Timeout, 2, 2).0, go(Fault::Timeout, 3, 2).0), (End::Complete { rejected: 0 }, stopped));
    assert_eq!((go(Fault::CrashBeforeCommit, 2, 2).0, go(Fault::CrashBeforeCommit, 2, 1).0), (End::Complete { rejected: 0 }, stopped));
    assert_eq!(go(Fault::CrashBeforeCommit, 2, 2).1.len(), 3);
    for fault in Fault::ALL {
        let mut l = mk().l;
        let pages = [vec![item(json!({}))], vec![item(json!({"event_id": "e2"}))]];
        assert_eq!(crawl(&mut l, &pages, &Plan::new("s", &[(0, fault)]), &mut Prng::new(1), || t(1)).unwrap().0, End::Complete { rejected: 0 });
        assert_eq!(l.counts().0, 2, "{fault:?}");
    }
}

#[test]
fn the_last_known_value_is_the_latest_one_and_ties_are_settled_by_name() {
    let at = |e: &str, m, v: &str| item(json!({"event_id": e, "observed_at": t(m), "value": v}));
    let mut l = mk();
    l.put(5, &[at("e2", 3, "30"), at("e1", 1, "10"), at("e0", 2, "20"), fail(json!({"event_id": "e9", "observed_at": t(4)}))]);
    assert_eq!((l.read(5).last_known.unwrap().value.as_str(), l.read(5).status), ("30", Status::Unavailable));
    let same = [at("a", 0, "1"), item(json!({"event_id": "b", "value": "2", "observed_at": t(0).replace('Z', ".000Z")})), at("c", 0, "3")];
    let (mut answers, mut beside) = (BTreeSet::new(), BTreeSet::new());
    for order in [[0, 1, 2], [2, 1, 0], [1, 2, 0], [1, 0, 2]] {
        let mut l = mk();
        order.iter().for_each(|i| {
            l.put(1, &[same[*i].clone()]);
        });
        answers.insert(l.value(2));
        l.put(2, &[fail(json!({"event_id": "f", "observed_at": t(1)}))]);
        beside.insert(l.read(2).last_known.unwrap().value);
    }
    assert_eq!((answers.len(), beside), (1, answers.clone()), "the value beside a failure follows the same rule");
    let mut zero = Ledger::new(0, &["ok"]);
    send(&mut zero, "a", &t(1), &[item(json!({"observed_at": t(1)}))]).unwrap();
    assert_eq!(zero.read("s1", "p1", "x", &t(1)).unwrap().status, Status::Observed);
}

#[test]
fn the_later_of_two_equal_periods_is_current() {
    let mut l = mk();
    let xz = [("p1", names(&["x", "z"]))];
    l.put(1, &[item(json!({})), item(json!({"subject_id": "z"}))]);
    assert_eq!(l.publish("extra", 1, 1, &[("p1", names(&["x"]))]).unwrap().len(), 1);
    assert_eq!(l.publish("first", 2, 1, &xz), Some(vec![]));
    assert!(l.incomplete(2).is_empty(), "an older failure for the same period is settled");
    l.publish("second", 3, 1, &xz);
    assert_eq!(l.cohort(3).unwrap().run_id, "second");
    l.publish("again", 4, 1, &[("p1", names(&["x"]))]);
    assert_eq!(l.incomplete(4), ["again"]);
    let mut none = mk();
    none.l.publish("only", &t(1), &t(1), None).unwrap();
    assert_eq!(none.incomplete(1), ["only"]);
}

#[test]
fn a_value_that_is_not_known_yet_is_invisible_even_when_it_describes_the_past() {
    let mut l = mk();
    l.put(5, &[item(json!({"observed_at": t(1)}))]);
    l.put(6, &[item(json!({"subject_id": "f", "observed_at": t(9)}))]);
    assert_eq!((l.value(4), l.value(5)), ("missing".into(), "10".into()));
    assert_eq!((l.of("f", 8).status, l.of("f", 9).status), (Status::Missing, Status::Observed), "nor is a value from the future");
    assert_eq!(l.l.visible("yesterday").unwrap_err().code, "invalid_instant");
    assert!(instant(&t(5)).is_ok());
}

#[test]
fn a_refusal_does_not_repeat_its_input() {
    let mark = "SYNTHETIC-SECRET-7f3a";
    let e = dsi_replay::rational::Rat::parse(mark).unwrap_err();
    assert_eq!(e.to_string(), "rational_parse_invalid");
    let e = instant(mark).unwrap_err();
    assert!(!format!("{e}").contains(mark));
}
