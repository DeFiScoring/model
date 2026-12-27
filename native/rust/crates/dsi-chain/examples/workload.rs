//! Generated workloads for time, memory and agreement.
//!
//!     cargo run --release --example workload -- replay 20000
//!     cargo run --release --example workload -- mixed 20000 1
//!     cargo run --release --example workload -- apply 100000
//!
//! `replay` runs five networks one after another. `mixed` interleaves them,
//! shuffles each group, repeats one message in ten and restarts from a
//! checkpoint now and then. Both print a digest of what every network shows at
//! the end. It has to be the same for both, for every seed, and for the
//! JavaScript script `test/domain/replay/workload.mjs` that this one translates.
//! `apply` measures one network: the time of each message, a cancelled run that
//! goes on from its checkpoint, a reorg as deep as the limit, and refusals.
#![allow(clippy::expect_used, clippy::unwrap_used, clippy::panic, clippy::float_arithmetic)] // a test may fail loudly
use dsi_chain::fleet::{Expected, Fleet, Saved};
use dsi_chain::replay::{Limits, Replay, Start, Through};
use dsi_replay::canonical::digest;
use dsi_replay::prng::Prng;
use serde_json::{Map, Value, json};
use std::collections::VecDeque;
use std::time::{Duration, Instant};

const NETS: [&str; 5] = ["eip155:1", "eip155:8453", "eip155:42161", "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp", "bip122:000000000019d6689c085ae165831e93"];
const REWIND: usize = 64;
const MANY: usize = 1 << 26;

fn start() -> Start {
    Start { position: 0, hash: "g".into(), total_work: None }
}
fn limits() -> Limits {
    Limits { max_rewind: REWIND, max_records: MANY }
}
fn int(r: &mut Prng, lo: i64, hi: i64) -> i64 {
    r.int(lo, hi).expect("a small range")
}
fn index(r: &mut Prng, n: usize) -> usize {
    usize::try_from(int(r, 0, i64::try_from(n).expect("small") - 1)).expect("not negative")
}

/// A long tape for one network in groups. Groups keep their order. The messages inside one do not.
fn tape(network: &str, blocks: i64, seed: u64) -> VecDeque<Vec<Value>> {
    let r = &mut Prng::new(seed);
    let (slot, work) = (network.starts_with("solana"), network.starts_with("bip122"));
    let mut chain = vec![(0_i64, "g".to_string())];
    let (mut tip, mut n, mut group, mut groups) = (chain[0].clone(), 0, vec![], VecDeque::new());
    while n < blocks {
        if int(r, 0, 24) == 0 && chain.len() > 8 {
            let cut = usize::try_from(int(r, 1, 6)).expect("small");
            chain.truncate(chain.len() - cut);
            tip = chain[chain.len() - 1].clone();
        }
        for _ in 0..int(r, 1, 8) {
            let position = tip.0 + if slot { int(r, 1, 3) } else { 1 };
            let hash = format!("b{n}");
            n += 1;
            let mut h = json!({"network": network, "op": "header", "hash": hash, "position": position, "parent": tip.1});
            if work {
                h["work"] = 1.into();
            }
            if slot {
                h["parent_position"] = tip.0.into();
            }
            let items: Vec<Value> = (0..2)
                .map(|i| {
                    let account = format!("acct{}", int(r, 0, 40));
                    json!({"ordinal": i, "account": account, "delta": int(r, -50, 50).to_string()})
                })
                .collect();
            group.extend([h, json!({"network": network, "op": "logs", "block_hash": hash, "total": 2, "items": items})]);
            tip = (position, hash);
            chain.push(tip.clone());
        }
        if !work {
            group.push(json!({"network": network, "op": "head", "hash": tip.1, "seq": groups.len()}));
            if chain.len() > 40 && int(r, 0, 9) == 0 {
                let f = &chain[chain.len() - 30];
                group.push(json!({"network": network, "op": "finalized", "position": f.0, "hash": f.1}));
                chain.drain(..chain.len() - 31);
            }
        }
        groups.push_back(std::mem::take(&mut group));
    }
    groups
}
fn shown(r: &Replay) -> Value {
    let one = |through| {
        let p = r.projection(through).expect("not halted");
        let balances: Map<String, Value> = p.balances.iter().map(|(a, b)| (a.clone(), b.to_string().into())).collect();
        json!({"served": true, "complete": p.complete, "status": r.status().to_value(), "network": r.profile().id,
            "through": if through == Through::Head { "head" } else { "finalized" },
            "tip": {"position": p.tip.0, "hash": p.tip.1}, "balances": balances, "digest": p.digest})
    };
    json!({"state": r.status().to_value()["state"], "finalized": one(Through::Finalized), "tip": one(Through::Head)})
}
fn at(p: f64, sorted: &[Duration]) -> f64 {
    #[allow(clippy::cast_precision_loss, clippy::cast_possible_truncation, clippy::cast_sign_loss)]
    let i = (sorted.len() as f64 * p) as usize;
    micros(sorted[i.min(sorted.len() - 1)])
}
fn micros(d: Duration) -> f64 {
    (d.as_secs_f64() * 1e9).round() / 1e3
}
/// Highest resident memory of this process so far. Linux only, null elsewhere.
fn peak_mb() -> Option<u64> {
    let status = std::fs::read_to_string("/proc/self/status").ok()?;
    let line = status.lines().find(|l| l.starts_with("VmHWM:"))?;
    Some(line.split_whitespace().nth(1)?.parse::<u64>().ok()? / 1024)
}

fn replay(blocks: i64) -> Value {
    let (mut shows, mut spent, mut count) = (vec![], Duration::ZERO, 0);
    for (seed, net) in (100..).zip(NETS) {
        let messages: Vec<Value> = tape(net, blocks, seed).into_iter().flatten().collect();
        let clock = Instant::now();
        let mut r = Replay::new(net, start(), limits()).expect("supported");
        messages.iter().for_each(|m| r.apply_json(m).expect("a good message"));
        spent += clock.elapsed();
        count += messages.len();
        shows.push(shown(&r));
    }
    json!({"messages": count, "apply_ms": micros(spent) / 1e3, "digest": digest(&json!(shows)).expect("safe integers")})
}

fn mixed(blocks: i64, seed: u64) -> Value {
    let r = &mut Prng::new(seed);
    let mut fleet = Fleet::new(NETS.map(|n| (n.to_string(), start(), limits()))).expect("supported");
    let mut queues: Vec<_> = (100..).zip(NETS).map(|(seed, n)| tape(n, blocks, seed)).collect();
    let mut sent: [VecDeque<Value>; 5] = Default::default();
    let (mut restarts, mut slowest, mut count, clock) = (0, Duration::ZERO, 0, Instant::now());
    loop {
        let open: Vec<usize> = (0..5).filter(|i| !queues[*i].is_empty()).collect();
        if open.is_empty() {
            break;
        }
        let i = *r.pick(&open);
        let mut group = queues[i].pop_front().expect("not empty");
        r.shuffle(&mut group);
        for m in group {
            fleet.apply(&m).expect("a good message");
            count += 1;
            if m["op"] == "header" || m["op"] == "logs" {
                sent[i].push_back(m);
            }
        }
        while sent[i].len() > 20 {
            sent[i].pop_front();
        }
        if int(r, 0, 9) == 0 {
            let k = index(r, sent[i].len());
            fleet.apply(&sent[i][k]).expect("a repeat");
        }
        if int(r, 0, blocks / 12 + 1) == 0 {
            let one = Instant::now();
            restarts += 1;
            let (saved, expected): (Saved, Expected) = fleet.checkpoint().expect("safe integers");
            fleet = Fleet::restore(&saved, &expected, MANY).expect("our own checkpoint");
            slowest = slowest.max(one.elapsed());
        }
    }
    assert!(restarts > 0, "no restart happened");
    let shows: Vec<Value> = NETS.iter().map(|n| shown(fleet.get(n).expect("in the fleet"))).collect();
    json!({"messages": count, "ms": micros(clock.elapsed()) / 1e3, "restarts": restarts, "slowest_save_and_restore_ms": micros(slowest) / 1e3,
        "digest": digest(&json!(shows)).expect("safe integers")})
}

fn apply(blocks: i64) -> Value {
    let messages: Vec<Value> = tape(NETS[0], blocks, 100).into_iter().flatten().collect();
    let input_mb = peak_mb();
    let mut r = Replay::new(NETS[0], start(), limits()).expect("supported");
    let clock = Instant::now();
    let mut times: Vec<Duration> = Vec::with_capacity(messages.len());
    for m in &messages {
        let one = Instant::now();
        r.apply_json(m).expect("a good message");
        times.push(one.elapsed());
    }
    let spent = clock.elapsed();
    let replay_mb = peak_mb();
    times.sort_unstable();
    let whole = shown(&r);

    // Cancelled in the middle: what was saved goes on to the same end.
    let mut half = Replay::new(NETS[0], start(), limits()).expect("supported");
    let cut = messages.len() / 2;
    messages[..cut].iter().for_each(|m| half.apply_json(m).expect("a good message"));
    let one = Instant::now();
    let c = half.checkpoint();
    let saved = one.elapsed();
    drop(half);
    let one = Instant::now();
    let mut half = Replay::restore(&c.text, &c.digest, NETS[0], MANY).expect("our own checkpoint");
    let restored = one.elapsed();
    messages[cut..].iter().for_each(|m| half.apply_json(m).expect("a good message"));
    assert_eq!((shown(&half), half.checkpoint()), (whole, r.checkpoint()), "a cancelled run ends in the same state");

    // Failure: a refused message costs no more than a good one, and changes nothing.
    let bad = json!({"network": NETS[0], "op": "header", "hash": "x", "position": "1", "parent": "g"});
    let mut refused: Vec<Duration> = (0..10_000)
        .map(|_| {
            let one = Instant::now();
            r.apply_json(&bad).expect_err("a malformed message");
            one.elapsed()
        })
        .collect();
    refused.sort_unstable();

    // The deepest reorg that is allowed.
    let base = r.head();
    let (top, mut parents) = (base.0, [base.1.to_string(), base.1.to_string()]);
    for i in 1..=65 {
        for (k, tag) in ["p", "q"].iter().enumerate() {
            let hash = format!("{tag}{i}");
            let header = json!({"network": NETS[0], "op": "header", "hash": hash, "position": top + i, "parent": parents[k]});
            let logs = json!({"network": NETS[0], "op": "logs", "block_hash": hash, "total": 1, "items": [{"ordinal": 0, "account": "a", "delta": "1"}]});
            [header, logs].iter().for_each(|m| r.apply_json(m).expect("a good message"));
            parents[k] = hash;
        }
    }
    let mut seq = 1_i64 << 40;
    let mut reorgs: Vec<Duration> = (0..200)
        .map(|i| {
            seq += 1;
            let head = json!({"network": NETS[0], "op": "head", "hash": if i % 2 == 0 { "p64" } else { "q64" }, "seq": seq});
            let one = Instant::now();
            r.apply_json(&head).expect("a good message");
            one.elapsed()
        })
        .skip(1)
        .collect();
    reorgs.sort_unstable();
    assert_eq!(r.status().to_value()["state"], "ok");
    #[allow(clippy::cast_precision_loss)]
    let rate = (messages.len() as f64 / spent.as_secs_f64()).round();
    json!({"messages": messages.len(), "messages_per_second": rate, "apply_us": {"p50": at(0.5, &times), "p95": at(0.95, &times), "max": at(1.0, &times)},
        "input_mb": input_mb, "input_and_replay_mb": replay_mb, "checkpoint_mb": c.text.len() >> 20, "save_ms": micros(saved) / 1e3, "restore_ms": micros(restored) / 1e3,
        "refusal_us": {"p50": at(0.5, &refused), "p95": at(0.95, &refused)}, "reorg_of_64_us": {"p50": at(0.5, &reorgs), "p95": at(0.95, &reorgs)}})
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let number = |i: usize, or: i64| args.get(i).map_or(Ok(or), |a| a.parse::<i64>());
    let (Ok(blocks), Ok(seed)) = (number(1, 4000), number(2, 1)) else {
        eprintln!("usage: workload replay|mixed|apply [blocks] [seed]");
        std::process::exit(64);
    };
    let job = args.first().map_or("replay", String::as_str);
    let mut v = match job {
        "replay" => replay(blocks),
        "mixed" => mixed(blocks, u64::try_from(seed).unwrap_or(1)),
        _ => apply(blocks),
    };
    v["job"] = job.into();
    v["blocks_per_network"] = blocks.into();
    v["peak_mb"] = json!(peak_mb());
    println!("{v}");
}
