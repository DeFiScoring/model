//! `anomalies`: offline replay on the command line. It reads one file at most,
//! through a function that the host passes in, and sends nothing.
use crate::bench::{Load, Report, long_baseline, long_replay};
use crate::config::Config;
use crate::evaluate::{run_scenario, said, score, summarize};
use crate::observation::{Draft, Time, read};
use crate::synthetic::{FAMILIES, Label, Scenario, scenario};
use crate::{Error, Result};
use dsi_replay::canonical::canonical;
use serde_json::{Value, json};

/// Name of the command.
pub const NAME: &str = "anomalies";
/// One line for the list of commands.
pub const SUMMARY: &str = "Offline anomaly replay: families | run FAMILY [--seed S] | replay FILE | bench [--events N] [--restarts N] [--baseline]";
/// The largest tape file.
pub const MAX_BYTES: u64 = 256 * 1024 * 1024;

/// What the host lends to the command.
pub trait Host {
    /// Standard output.
    fn out(&mut self, text: &str);
    /// Standard error.
    fn err(&mut self, text: &str);
    /// Size and bytes of a file. The host does not read a file that is larger than `max`.
    fn read(&mut self, path: &str, max: u64) -> Read;
    /// Nanoseconds from any start.
    fn clock(&mut self) -> u64;
}
/// What the host found.
#[derive(Clone, Debug)]
pub enum Read {
    /// The whole file.
    Bytes(Vec<u8>),
    /// It is larger than the limit.
    TooLarge,
    /// It cannot be read.
    Unreadable,
}

#[derive(Default)]
struct Args<'a> {
    seed: Option<&'a str>,
    events: Option<&'a str>,
    restarts: Option<&'a str>,
    baseline: bool,
    rest: Vec<&'a str>,
}
fn parse<'a>(argv: &'a [String]) -> Result<Args<'a>> {
    let mut a = Args::default();
    let mut it = argv.iter().map(String::as_str);
    while let Some(x) = it.next() {
        let (name, value) = x.split_once('=').map_or((x, None), |(n, v)| (n, Some(v)));
        let mut value = || value.or_else(|| it.next().filter(|v| !v.starts_with('-'))).map(Some).ok_or(Error::usage("missing_argument"));
        match name {
            "--seed" => a.seed = value()?,
            "--events" => a.events = value()?,
            "--restarts" => a.restarts = value()?,
            "--baseline" if x == name => a.baseline = true,
            _ if x.starts_with('-') => return Err(Error::usage("unknown_option")),
            _ => a.rest.push(x),
        }
    }
    Ok(a)
}
fn number(text: Option<&str>, or: usize, lo: usize, hi: usize) -> Result<usize> {
    text.map_or(Ok(or), |t| t.parse().ok().filter(|n| (lo..=hi).contains(n)).ok_or(Error::usage("bad_event_count")))
}

/// Prints one JSON line per verdict or restatement.
///
/// # Errors
/// For bad arguments, an unreadable tape or a malformed record. The message never repeats input.
pub fn run(argv: &[String], host: &mut impl Host) -> Result<()> {
    let a = parse(argv)?;
    let x = match a.rest.as_slice() {
        ["families"] => {
            host.out(&format!("{}\n", FAMILIES.join("\n")));
            return Ok(());
        }
        ["bench"] => return bench(&a, host),
        ["run", family] => scenario(family, a.seed.unwrap_or("dev-1"), Time::at(1_768_003_200_000))?,
        ["replay", file] => tape(host.read(file, MAX_BYTES))?,
        [] => return Err(Error::usage("unknown_action")),
        ["run" | "replay"] => return Err(Error::usage("missing_argument")),
        [_, _, _, ..] => return Err(Error::usage("too_many_arguments")),
        _ => return Err(Error::usage("unknown_action")),
    };
    let r = run_scenario(&x, &Config::default())?;
    for e in &r.events {
        let line = serde_json::to_value(e).map_err(|_| Error::drift("not_serializable"))?;
        host.out(&format!("{}\n", canonical(&line)?));
    }
    let mut last = json!({ "digest": r.digest, "stats": r.stats });
    if !x.labels.is_empty() {
        last["score"] = summarize(&[score(&x, &said(&r.events), r.tick_ms)])["overall"].take();
    }
    host.err(&format!("{last}\n"));
    Ok(())
}
fn bench(a: &Args<'_>, host: &mut impl Host) -> Result<()> {
    let (events, restarts) = (number(a.events, 100_000, 1_000, 5_000_000)?, number(a.restarts, 0, 0, 100)?);
    let load = Load { events, restarts, ..Load::default() };
    let text = |v| serde_json::to_string_pretty(&v).map_err(|_| Error::drift("not_serializable"));
    let out = if a.baseline {
        let b = long_baseline(load, || host.clock())?;
        let mut v = json!(b);
        v["nanoseconds"] = json!(b.spent);
        text(v)?
    } else {
        text(timed(&long_replay(load, || host.clock())?))?
    };
    host.out(&format!("{out}\n"));
    Ok(())
}
/// The report with its times: total, and the median and 95th percentile of one record in nanoseconds.
fn timed(r: &Report) -> Value {
    let mut spent = r.spent.clone();
    spent.sort_unstable();
    let total: u64 = spent.iter().sum();
    let at = |percent: usize| spent.get(spent.len().saturating_sub(1) * percent / 100);
    let mut v = json!(r);
    v["records_per_second"] = json!((r.records as u64 * 1_000_000_000).checked_div(total));
    v["nanoseconds"] = json!({ "total": total, "p50": at(50), "p95": at(95), "max": spent.last() });
    v
}
/// Reads a tape from a file: records with a start, an end and a calibration window. Labels are optional.
fn tape(found: Read) -> Result<Scenario> {
    let bytes = match found {
        Read::Bytes(bytes) => bytes,
        Read::TooLarge => return Err(Error::refused("file_too_large")),
        Read::Unreadable => return Err(Error::usage("unreadable_tape")),
    };
    let x: Value = serde_json::from_slice(&bytes).map_err(|_| Error::usage("unreadable_tape"))?;
    let bad = || Error::usage("bad_tape");
    let at = |v: &Value| v.as_str().and_then(Time::parse).ok_or_else(bad);
    let (start, end, from) = (at(&x["start"])?, at(&x["end"])?, at(&x["calibration"]["from"])?);
    if at(&x["calibration"]["to"])?.ms != start.ms {
        return Err(bad());
    }
    let labels: Vec<Label> = match &x["labels"] {
        Value::Null => vec![],
        some => serde_json::from_value(some.clone()).map_err(|_| bad())?,
    };
    let mut records: Vec<Draft> = vec![];
    for (i, r) in x["records"].as_array().ok_or_else(bad)?.iter().enumerate() {
        let r = read(r).map_err(|e| Error { detail: Some(format!("record {i}: {}", e.detail.unwrap_or_default())), ..e })?;
        records.push((*r).clone());
    }
    Ok(Scenario { family: "file".into(), seed: "file".into(), start, end, from, records, labels })
}
