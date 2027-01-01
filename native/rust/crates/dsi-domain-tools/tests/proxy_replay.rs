//! Offline integration coverage for EIP-1967 captures and the assurance register.
#![allow(clippy::unwrap_used, clippy::expect_used)] // Test fixtures fail loudly.
use dsi_assurance::completeness::project;
use dsi_assurance::proxy::{
    ADMIN_CHANGED, ADMIN_SLOT, BEACON_SLOT, BEACON_UPGRADED, BlockCapture, Capture, IMPLEMENTATION_SLOT, Log, Reading, UPGRADED, log_set_digest,
    propose as interpret, removed_transitions,
};
use dsi_assurance::records::Register;
use dsi_chain::replay::{Limits, Replay, Start};
use dsi_domain_tools::proxy_replay::AtCutoff;
use dsi_replay::canonical::digest;
use serde_json::{Value, json};

const ETH: &str = "eip155:1";
const FIRST: &str = "2026-03-01T00:00:00Z";
const SECOND: &str = "2026-03-02T00:00:00Z";
const THIRD: &str = "2026-03-03T00:00:00Z";

fn hash(n: u32) -> String {
    format!("0x{n:064x}")
}

fn address(n: u32) -> String {
    format!("0x{n:040x}")
}

fn code(ch: char) -> String {
    ch.to_string().repeat(64)
}

fn slots(n: u32, admin: u32) -> Reading {
    Reading::Slots {
        words: [(IMPLEMENTATION_SLOT.into(), hash(n)), (BEACON_SLOT.into(), hash(0)), (ADMIN_SLOT.into(), hash(admin))].into(),
        code_hash: (n != 0).then(|| code(if n == 1 { 'a' } else { 'b' })),
    }
}

fn feed(r: &mut Replay, n: i64, this: u32, parent: u32, when: &str, logs: bool) {
    r.apply_json(&json!({"network":ETH,"op":"header","hash":hash(this),"parent":hash(parent),"position":n,
                         "effective_at":when,"observed_at":when,"source_generation":"synthetic"}))
        .unwrap();
    if logs {
        r.apply_json(&json!({"network":ETH,"op":"logs","block_hash":hash(this),"total":0,"items":[]})).unwrap();
    }
}

fn finality(r: &mut Replay, position: i64, block: u32) {
    r.apply_json(&json!({"network":ETH,"op":"finalized","position":position,"hash":hash(block)})).unwrap();
}

fn replay(finalized: bool, logs: bool) -> Replay {
    let mut r = Replay::new(ETH, Start { position: 100, hash: hash(100), total_work: None }, Limits { max_rewind: 10, max_records: 100 }).unwrap();
    feed(&mut r, 101, 101, 100, FIRST, true);
    feed(&mut r, 102, 102, 101, SECOND, logs);
    r.apply_json(&json!({"network":ETH,"op":"head","hash":hash(102)})).unwrap();
    finality(&mut r, if finalized { 102 } else { 101 }, if finalized { 102 } else { 101 });
    r
}

fn upgrade(n: u32, implementation: u32) -> Log {
    Log {
        transaction: hash(n),
        transaction_index: n,
        log_index: n - 1,
        emitter: address(99),
        topics: vec![UPGRADED.into(), hash(implementation)],
        data: "0x".into(),
        after: Some(slots(implementation, 9)),
    }
}

fn capture() -> Capture {
    Capture {
        chain_id: ETH.into(),
        deployment_id: "fixture-pool".into(),
        address: address(99),
        opening_height: 101,
        opening_hash: hash(101),
        opening: slots(1, 9),
        opening_beacon_id: None,
        through: 102,
        known_at: SECOND.into(),
        blocks: vec![BlockCapture { height: 102, hash: hash(102), logs_digest: code('c'), logs: vec![upgrade(1, 2)], closing: slots(2, 9) }],
    }
}

fn proof(c: &Capture) -> String {
    digest(&serde_json::to_value(c).unwrap()).unwrap()
}

fn seal(capture: &Capture) -> Capture {
    let mut sealed = capture.clone();
    for block in &mut sealed.blocks {
        block.logs_digest = log_set_digest(block.height, &block.hash, &block.logs).unwrap();
    }
    sealed
}

fn propose(replay: &AtCutoff<'_>, capture: &Capture) -> dsi_assurance::Result<dsi_assurance::proxy::Proposals> {
    let sealed = seal(capture);
    interpret(replay, &sealed, &proof(&sealed))
}

#[test]
fn a_transaction_hash_cannot_appear_at_two_distinct_block_positions() {
    let r = replay(true, true);
    let mut given = capture();
    let event = upgrade(1, 2);
    let unrelated = |index, transaction| Log {
        transaction,
        transaction_index: index,
        log_index: index - 1,
        emitter: address(7),
        topics: vec![],
        data: "0x".into(),
        after: None,
    };
    given.blocks[0].logs = vec![event.clone(), unrelated(2, hash(2)), unrelated(3, event.transaction)];
    assert_eq!(propose(&adapter(&r, SECOND), &given).unwrap_err().code, "log_order_conflict");
}

fn adapter<'a>(r: &'a Replay, date: &'a str) -> AtCutoff<'a> {
    AtCutoff::new(r, date, &r.checkpoint().digest).unwrap()
}

#[test]
fn finalized_upgrade_withholds_an_audit_of_the_old_implementation() {
    let r = replay(true, true);
    let mut capture_before = capture();
    capture_before.through = 101;
    capture_before.known_at = FIRST.into();
    capture_before.blocks.clear();
    let mut prefix = Replay::new(ETH, Start { position: 100, hash: hash(100), total_work: None }, Limits { max_rewind: 10, max_records: 100 }).unwrap();
    feed(&mut prefix, 101, 101, 100, FIRST, true);
    prefix.apply_json(&json!({"network":ETH,"op":"head","hash":hash(101)})).unwrap();
    finality(&mut prefix, 101, 101);
    let earlier = propose(&adapter(&prefix, FIRST), &capture_before).unwrap();
    let mut deployment = earlier.finalized_deployment.unwrap();
    let compiler = json!({"version":"0.8.25","optimizer_runs":200,"evm_version":"paris","settings_digest":code('e')});
    deployment["component"] = json!("Pool");
    deployment["compiler"] = compiler.clone();
    deployment["source_revision"] = json!("synthetic-rev");
    let claim = json!({
        "kind":"claim","id":"fixture-audit","revision":1,"effective_at":FIRST,"known_at":FIRST,"evidence":["audit-fixture"],
        "claim_type":"audit","report_status":"published","deployment_id":"fixture-pool","valid_until":"2026-08-01T00:00:00Z",
        "scope":{"source_revision":"synthetic-rev","code_hash":code('a'),"compiler":compiler,"components":["Pool"]},"findings":[],"assumes":[]
    });
    let mut register = Register::new();
    register.add(&deployment).unwrap();
    register.add(&claim).unwrap();
    assert_eq!(project(&register, "fixture-audit", ETH, FIRST, FIRST, &[]).unwrap().statement.name(), "complete_within_scope");

    let given = capture();
    let after = propose(&adapter(&r, SECOND), &given).unwrap();
    assert!(after.review_required);
    assert_eq!(after.finalized_changes.len(), 1);
    // The test simulates admission. The interpreter cannot write to the register.
    register.add(&after.finalized_changes[0]).unwrap();
    assert_eq!(project(&register, "fixture-audit", ETH, SECOND, SECOND, &[]).unwrap().statement.name(), "withheld");
    assert_eq!(project(&register, "fixture-audit", ETH, FIRST, FIRST, &[]).unwrap().statement.name(), "complete_within_scope");

    let mut conflicting = after.finalized_changes[0].clone();
    conflicting["id"] = json!("conflicting-reviewed-record");
    conflicting["new_code_hash"] = json!(code('d'));
    register.add(&conflicting).unwrap();
    let view = register.view(SECOND).unwrap();
    let cut = dsi_replay::evidence::instant(SECOND).unwrap();
    assert!(matches!(dsi_assurance::evaluate::code_intervals(&view, "fixture-pool", cut), Err(dsi_assurance::evaluate::Cause::ChangeHistoryInconsistent)));
}

#[test]
fn the_old_observation_is_reproducible_after_a_reorg_but_no_longer_current() {
    let before = replay(false, true);
    let given = capture();
    let old = propose(&adapter(&before, SECOND), &given).unwrap();
    assert!(!old.transitions[0].finalized && old.finalized_changes.is_empty());
    let mut after = replay(false, true);
    feed(&mut after, 102, 103, 101, SECOND, true);
    after.apply_json(&json!({"network":ETH,"op":"head","hash":hash(103)})).unwrap();
    assert_eq!(removed_transitions(&adapter(&after, THIRD), &old).unwrap(), [&old.transitions[0]]);
    assert_eq!(propose(&adapter(&after, THIRD), &given).unwrap_err().code, "block_removed_from_replay");
    assert_eq!(propose(&adapter(&before, SECOND), &given).unwrap().transitions, old.transitions);
}

#[test]
fn a_conflicting_replay_cannot_remove_a_finalized_upgrade() {
    let before = replay(true, true);
    let old = propose(&adapter(&before, SECOND), &capture()).unwrap();
    let mut after = replay(false, true);
    feed(&mut after, 102, 103, 101, SECOND, true);
    after.apply_json(&json!({"network":ETH,"op":"head","hash":hash(103)})).unwrap();
    finality(&mut after, 102, 103);
    assert_eq!(removed_transitions(&adapter(&after, THIRD), &old).unwrap_err().code, "finalized_proxy_history_conflict");
}

#[test]
fn a_later_replay_must_preserve_known_finality_even_if_the_hash_matches() {
    let before = replay(true, true);
    let old = propose(&adapter(&before, SECOND), &capture()).unwrap();
    let restored = replay(false, true);
    assert_eq!(removed_transitions(&adapter(&restored, THIRD), &old).unwrap_err().code, "finalized_proxy_history_conflict");
    assert!(removed_transitions(&adapter(&before, SECOND), &old).unwrap().is_empty());
}

#[test]
fn a_capture_with_an_omitted_log_cannot_propose_an_upgrade() {
    let r = replay(true, true);
    let mut c = capture();
    c.blocks[0].logs[0].log_index = 1;
    assert_eq!(propose(&adapter(&r, SECOND), &c).unwrap_err().code, "proxy_log_gap");
}

#[test]
fn a_proxy_capture_alone_cannot_explain_code_that_changed_behind_its_beacon() {
    let r = replay(true, true);
    let mut c = capture();
    let beacon = |value| Reading::Slots {
        words: [(IMPLEMENTATION_SLOT.into(), hash(0)), (BEACON_SLOT.into(), hash(11)), (ADMIN_SLOT.into(), hash(9))].into(),
        code_hash: Some(code(value)),
    };
    c.opening = beacon('a');
    c.opening_beacon_id = Some("fixture-beacon".into());
    c.blocks[0].logs.clear();
    c.blocks[0].closing = beacon('b');
    assert_eq!(propose(&adapter(&r, SECOND), &c).unwrap_err().code, "beacon_history_required");
}

#[test]
fn missing_logs_disagreement_wrong_network_and_unknown_proxy_refuse() {
    let r = replay(true, true);
    let good = capture();
    let gap = replay(true, false);
    assert_eq!(propose(&adapter(&gap, SECOND), &good).unwrap_err().code, "logs_incomplete");
    assert_eq!(interpret(&adapter(&r, SECOND), &seal(&good), &code('a')).unwrap_err().code, "proxy_capture_digest_mismatch");
    let mut wrong = capture();
    wrong.chain_id = "eip155:10".into();
    assert_eq!(propose(&adapter(&r, SECOND), &wrong).unwrap_err().code, "proxy_identity_mismatch");
    let mut late = capture();
    late.known_at = THIRD.into();
    assert_eq!(propose(&adapter(&r, SECOND), &late).unwrap_err().code, "proxy_not_known_at_cutoff");
    let mut none = capture();
    none.opening = slots(0, 0);
    assert_eq!(propose(&adapter(&r, SECOND), &none).unwrap_err().code, "proxy_kind_unknown");
    let mut gapped = capture();
    gapped.through = 103;
    assert_eq!(propose(&adapter(&r, SECOND), &gapped).unwrap_err().code, "proxy_history_gap");
    let mut event = capture();
    event.blocks[0].logs[0].after = Some(slots(1, 9));
    assert_eq!(propose(&adapter(&r, SECOND), &event).unwrap_err().code, "event_slot_conflict");
    let mut slot = capture();
    slot.blocks[0].logs.clear();
    assert_eq!(propose(&adapter(&r, SECOND), &slot).unwrap_err().code, "slot_change_without_event");
    assert!(AtCutoff::new(&r, SECOND, &code('a')).is_err());
}

#[test]
fn two_same_block_upgrades_keep_log_order_and_propose_the_closing_code() {
    let r = replay(true, true);
    let mut c = capture();
    c.blocks[0].logs.push(upgrade(2, 1));
    c.blocks[0].closing = slots(1, 9);
    let p = propose(&adapter(&r, SECOND), &c).unwrap();
    assert_eq!(p.transitions.iter().map(|x| x.new_target.clone()).collect::<Vec<_>>(), [address(2), address(1)]);
    assert_eq!(p.finalized_changes.len(), 1);
    assert_eq!(p.finalized_changes[0]["new_code_hash"], code('a'));
}

#[test]
fn admin_event_checks_both_old_and_new_words() {
    let r = replay(true, true);
    let mut c = capture();
    c.blocks[0].logs = vec![Log {
        transaction: hash(1),
        transaction_index: 1,
        log_index: 0,
        emitter: address(99),
        topics: vec![ADMIN_CHANGED.into()],
        data: format!("{}{}", hash(9), &hash(10)[2..]),
        after: Some(slots(1, 10)),
    }];
    c.blocks[0].closing = slots(1, 10);
    let p = propose(&adapter(&r, SECOND), &c).unwrap();
    assert_eq!(p.finalized_changes[0]["surface"], "admin");
    c.blocks[0].logs[0].data = format!("{}{}", hash(8), &hash(10)[2..]);
    assert_eq!(propose(&adapter(&r, SECOND), &c).unwrap_err().code, "event_slot_conflict");
}

#[test]
fn an_admitted_beacon_change_reaches_both_attached_proxies() {
    let r = replay(true, true);
    let mut c = capture();
    c.deployment_id = "fixture-beacon".into();
    let read = |n, hash: char| Reading::BeaconImplementation { word: self::hash(n), code_hash: Some(code(hash)) };
    c.opening = read(1, 'a');
    c.blocks[0].logs[0].after = Some(read(2, 'b'));
    c.blocks[0].closing = read(2, 'b');
    let after = propose(&adapter(&r, SECOND), &c).unwrap();
    let mut register = Register::new();
    register.add(&after.finalized_deployment.unwrap()).unwrap();
    for deployment_id in ["fixture-pool-one", "fixture-pool-two"] {
        let proxy: Value = json!({"kind":"deployment","id":deployment_id,"revision":1,"effective_at":FIRST,"known_at":FIRST,"chain_id":ETH,
            "evidence":["reviewed-link"],"proxy":"beacon","beacon_id":"fixture-beacon","code_hash":null,"depends_on":[]});
        register.add(&proxy).unwrap();
    }
    register.add(&after.finalized_changes[0]).unwrap();
    let view = register.view(SECOND).unwrap();
    for deployment in ["fixture-pool-one", "fixture-pool-two"] {
        let intervals = dsi_assurance::evaluate::code_intervals(&view, deployment, dsi_replay::evidence::instant(SECOND).unwrap()).unwrap();
        assert_eq!(intervals.last().unwrap().code.hash.as_deref(), Some(code('b').as_str()));
    }
}

#[test]
fn beacon_binding_needs_a_matching_log_and_raw_log_receipt() {
    let r = replay(true, true);
    let at = adapter(&r, SECOND);
    let mut c = capture();
    let beacon = |n| Reading::Slots {
        words: [(IMPLEMENTATION_SLOT.into(), hash(0)), (BEACON_SLOT.into(), hash(n)), (ADMIN_SLOT.into(), hash(9))].into(),
        code_hash: None,
    };
    c.opening = beacon(11);
    c.opening_beacon_id = Some("fixture-beacon".into());
    c.blocks[0].logs[0].topics = vec![BEACON_UPGRADED.into(), hash(12)];
    c.blocks[0].logs[0].after = Some(beacon(12));
    c.blocks[0].closing = beacon(12);
    assert_eq!(interpret(&at, &c, &proof(&c)).unwrap_err().code, "proxy_logs_digest_mismatch");
    let p = propose(&at, &c).unwrap();
    assert_eq!(p.address, address(99));
    assert_eq!(p.checkpoint_digest, r.checkpoint().digest);
    assert_eq!(p.transitions[0].surface, "beacon");
    assert_eq!(p.transitions[0].new_target, address(12));
    assert_eq!(p.finalized_deployment.unwrap()["beacon_id"], "fixture-beacon");
    assert!(p.finalized_changes[0]["new_code_hash"].is_null());
    c.blocks[0].logs[0].topics[1] = hash(13);
    assert_eq!(propose(&at, &c).unwrap_err().code, "event_slot_conflict");
}
