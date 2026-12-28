//! Answers questions to a [`ChainSource`] over recorded messages, one JSON line for each line on stdin. The evaluator puts
//! the answers before the adapter kit of the website (`python3 -m dsi_eval.coverage chain`).
//!
//! `{"profiles": true}` gives the networks with the recorded decision of the product. Every other line is
//! `{network, genesis, start: {position, hash}, messages, restart, ask: [[operation, request]]}`.
use dsi_chain::profiles::{NETWORKS, PRODUCT_RECORD};
use dsi_chain::replay::{Limits, Replay, Start};
use dsi_chain::source::{ChainSource, Log, Tag};
use dsi_chain::{Error, Result};
use serde_json::{Value, json};
use std::io::{BufRead, Write};

const MAX_RECORDS: usize = 10_000;
const MAX_RANGE: u32 = 1000;
const LIMITS: Limits = Limits { max_rewind: 10, max_records: MAX_RECORDS };

fn text<'a>(v: &'a Value, key: &str) -> Result<&'a str> {
    v[key].as_str().ok_or(Error::usage("malformed_input"))
}
fn number(v: &Value, key: &str) -> Result<i64> {
    v[key].as_i64().ok_or(Error::usage("malformed_input"))
}
fn list<'a>(v: &'a Value, key: &str) -> Result<&'a Vec<Value>> {
    v[key].as_array().ok_or(Error::usage("malformed_input"))
}

fn answer(source: &ChainSource<'_>, op: &str, q: &Value) -> Result<Value> {
    let pinned =
        |value: Value, number: i64, hash: &str, finality: &str| json!({"value": value, "block": {"number": number, "hash": hash}, "finality": finality});
    Ok(match op {
        "identifyNetwork" => {
            let (id, genesis) = source.identify_network()?;
            json!({"value": {"networkId": id, "genesisHash": genesis}})
        }
        "getHead" => {
            let (name, tag) = match text(q, "tag")? {
                "latest" => ("latest", Tag::Latest),
                "finalized" => ("finalized", Tag::Finalized),
                _ => return Err(Error::usage("malformed_input")),
            };
            let (number, hash) = source.head(tag)?;
            pinned(json!({"number": number, "hash": hash}), number, &hash, name)
        }
        "getBlock" => {
            let b = source.block(q["block"].as_i64(), q["blockHash"].as_str())?;
            pinned(json!({"number": b.number, "hash": b.hash, "parentHash": b.parent_hash, "timestamp": b.timestamp}), b.number, &b.hash, "at_block")
        }
        "getLogs" => {
            let (logs, (number, hash)) = source.logs(number(q, "fromBlock")?, number(q, "toBlock")?)?;
            let row = |l: Log| json!({"blockNumber": l.block_number, "blockHash": l.block_hash, "logIndex": l.log_index, "account": l.account, "delta": l.delta.to_string()});
            pinned(logs.into_iter().map(row).collect(), number, &hash, "at_block")
        }
        _ => return Err(Error::usage("unknown_operation")),
    })
}

fn run(job: &Value) -> Result<Value> {
    let network = text(job, "network")?;
    let start = Start { position: number(&job["start"], "position")?, hash: text(&job["start"], "hash")?.into(), total_work: None };
    let mut replay = Replay::new(network, start, LIMITS)?;
    for m in list(job, "messages")? {
        replay.apply_json(m)?;
    }
    if job["restart"] == true {
        let saved = replay.checkpoint();
        replay = Replay::restore(&saved.text, &saved.digest, network, MAX_RECORDS)?;
    }
    let source = ChainSource::new(&replay, text(job, "genesis")?, MAX_RANGE);
    let mut answers = vec![];
    for q in list(job, "ask")? {
        let op = q[0].as_str().ok_or(Error::usage("malformed_input"))?;
        answers.push(match answer(&source, op, &q[1]) {
            Err(e) if e.code == "malformed_input" || e.code == "unknown_operation" => return Err(e),
            Err(e) => json!({"error": {"code": e.code, "detail": e.detail}}),
            Ok(v) => v,
        });
    }
    Ok(json!({"answers": answers}))
}

fn profiles() -> Value {
    let [path, revision, policy] = PRODUCT_RECORD;
    let row = |a: &dsi_chain::profiles::Profile| {
        let d = a.product_admission;
        json!({"network": a.id, "name": a.name, "decision": d.decision, "effective_source": d.effective_source, "reason": d.reason})
    };
    json!({"record": {"path": path, "revision": revision, "policy": policy}, "networks": NETWORKS.iter().map(row).collect::<Vec<_>>()})
}

fn main() -> std::io::Result<()> {
    let mut out = std::io::BufWriter::new(std::io::stdout().lock());
    for line in std::io::stdin().lock().lines() {
        let job: Value = serde_json::from_str(&line?)?;
        let v = if job["profiles"] == true { profiles() } else { run(&job).unwrap_or_else(|e| json!({"refused": e.code})) };
        writeln!(out, "{}", dsi_replay::canonical::canonical(&v).unwrap_or_default())?;
    }
    Ok(())
}
