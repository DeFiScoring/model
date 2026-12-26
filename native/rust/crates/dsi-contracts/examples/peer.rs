//! A small program for the tests between languages. It answers requests, or it sends one request to another program.
//!
//! `peer serve` | `peer call COMMAND INPUT DEADLINE_MS PROGRAM [ARG...]`
use std::ffi::OsString;
use std::io::{Write as _, stdin, stdout};
use std::path::Path;
use std::process::ExitCode;
use std::time::Duration;

use dsi_contracts::contract::problems;
use dsi_contracts::error::fail;
use dsi_contracts::json::parse;
use dsi_contracts::process::{Program, Request, call, serve};
use dsi_contracts::{DsiError, Kind, Result, Value, canonical, digest, pretty};
use serde_json::json;

fn answer(r: &Request) -> Result<Value> {
    match r.command.as_str() {
        "echo" => Ok(r.input.clone()),
        "canonical.digest" => {
            let text = r.input["text"].as_str().ok_or_else(|| DsiError::new(Kind::Usage, "text_required"))?;
            let value = parse(text.as_bytes())?;
            Ok(json!({ "canonical": canonical(&value)?, "digest": digest(&value)? }))
        }
        "legacy.digest" => {
            let value = dsi_contracts::json::parse_legacy(r.input["text"].as_str().unwrap_or_default().as_bytes())?;
            Ok(json!([canonical(&value)?, digest(&value)?, pretty(&value)?]))
        }
        "contract.problems" => {
            let name = r.input["contract"].as_str().unwrap_or_default();
            Ok(Value::from(problems(name, &r.input["value"])?))
        }
        "refuse" => fail(Kind::Refused, "not_allowed"),
        "wait" => {
            std::thread::sleep(Duration::from_millis(r.input["ms"].as_u64().unwrap_or(0)));
            Ok(Value::Null)
        }
        _ => fail(Kind::Usage, "unknown_command"),
    }
}

fn run() -> Result<()> {
    let args: Vec<OsString> = std::env::args_os().skip(1).collect();
    let text = |i: usize| args.get(i).and_then(|a| a.to_str()).unwrap_or_default();
    if text(0) == "serve" {
        return serve(&mut stdin().lock(), &mut stdout().lock(), answer);
    }
    let (Some(path), "call") = (args.get(4), text(0)) else { return fail(Kind::Usage, "usage") };
    let deadline_ms = text(3).parse().map_err(|_| DsiError::new(Kind::Usage, "bad_deadline"))?;
    let request = Request { id: "request.one".into(), command: text(1).into(), revision: None, input: parse(text(2).as_bytes())?, deadline_ms };
    let env: Vec<_> = std::env::var_os("PATH").map(|v| (OsString::from("PATH"), v)).into_iter().collect();
    let output = call(&Program { path: Path::new(path), args: &args[5..], env: &env, dir: Path::new("/") }, &request)?;
    let _ = writeln!(stdout(), "{}", canonical(&output)?);
    Ok(())
}

fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("{}:{}", e.kind.name(), e.code);
            ExitCode::from(e.kind.exit())
        }
    }
}
