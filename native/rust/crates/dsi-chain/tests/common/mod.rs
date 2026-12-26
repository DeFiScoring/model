//! Shared builders of synthetic messages.
#![allow(dead_code)]
use dsi_chain::Result;
use dsi_chain::replay::{Limits, Replay, Start};
use serde_json::{Value, json};
use std::fmt::Debug;

pub const ETH: &str = "eip155:1";
pub const BASE: &str = "eip155:8453";
pub const ARB: &str = "eip155:42161";
pub const BTC: &str = "bip122:000000000019d6689c085ae165831e93";
pub const SOL: &str = "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp";

pub fn start() -> Start {
    Start { position: 100, hash: "g100".into(), total_work: None }
}
pub fn replay(network: &str, max_rewind: usize) -> Replay {
    Replay::new(network, start(), Limits { max_rewind, max_records: 100_000 }).unwrap()
}
pub fn with(mut m: Value, over: Value) -> Value {
    m.as_object_mut().unwrap().extend(over.as_object().unwrap().clone());
    m
}
pub fn without(mut m: Value, key: &str) -> Value {
    m.as_object_mut().unwrap().remove(key);
    m
}
pub fn h_on(network: &str, hash: &str, position: i64, parent: &str) -> Value {
    json!({"network": network, "op": "header", "hash": hash, "position": position, "parent": parent})
}
pub fn h(hash: &str, position: i64, parent: &str) -> Value {
    h_on(ETH, hash, position, parent)
}
pub fn work(hash: &str, position: i64, parent: &str, work: i64) -> Value {
    with(h_on(BTC, hash, position, parent), json!({"work": work}))
}
pub fn slot(hash: &str, position: i64, parent: &str, parent_position: i64) -> Value {
    with(h_on(SOL, hash, position, parent), json!({"parent_position": parent_position}))
}
pub fn l_on(network: &str, block: &str, deltas: &[(&str, i64)]) -> Value {
    let items: Vec<Value> = deltas.iter().enumerate().map(|(i, (a, d))| json!({"ordinal": i, "account": a, "delta": d.to_string()})).collect();
    json!({"network": network, "op": "logs", "block_hash": block, "total": items.len(), "items": items})
}
pub fn l(block: &str, deltas: &[(&str, i64)]) -> Value {
    l_on(ETH, block, deltas)
}
pub fn head_on(network: &str, hash: &str) -> Value {
    json!({"network": network, "op": "head", "hash": hash})
}
pub fn head(hash: &str) -> Value {
    head_on(ETH, hash)
}
pub fn numbered(hash: &str, seq: i64) -> Value {
    with(head(hash), json!({"seq": seq}))
}
pub fn fin_on(network: &str, position: i64, hash: &str) -> Value {
    json!({"network": network, "op": "finalized", "position": position, "hash": hash})
}
pub fn fin(position: i64, hash: &str) -> Value {
    fin_on(ETH, position, hash)
}
/// `n` blocks from a position, each with one entry of `delta`.
pub fn line_on(network: &str, tag: &str, from: i64, n: i64, parent: &str, delta: i64) -> Vec<Value> {
    let mut parent = parent.to_string();
    let block = |p: i64| {
        let hash = format!("{tag}{p}");
        let pair = [h_on(network, &hash, p, &parent), l_on(network, &hash, &[("acct", delta)])];
        parent = hash;
        pair
    };
    (from..from + n).flat_map(block).collect()
}
pub fn line(tag: &str, from: i64, n: i64, parent: &str) -> Vec<Value> {
    line_on(ETH, tag, from, n, parent, 1)
}
pub fn feed(r: &mut Replay, tape: &[Value]) -> Result<()> {
    tape.iter().try_for_each(|m| r.apply_json(m))
}
pub fn run_with(tape: &[Value], max_rewind: usize) -> Replay {
    let mut r = replay(ETH, max_rewind);
    feed(&mut r, tape).unwrap();
    r
}
pub fn run(tape: &[Value]) -> Replay {
    run_with(tape, 64)
}
pub fn cat(parts: &[&[Value]]) -> Vec<Value> {
    parts.concat()
}
pub fn code<T: Debug>(r: Result<T>) -> &'static str {
    r.unwrap_err().code
}
pub fn same<T: PartialEq + Debug>(a: T, b: T) -> std::result::Result<(), String> {
    if a == b { Ok(()) } else { Err(format!("{a:?} is not {b:?}")) }
}
