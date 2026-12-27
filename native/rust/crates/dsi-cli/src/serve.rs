//! `dsi serve`: answers requests of programs in other languages, so that no language needs a second set of the rules.
use dsi_contracts::contract::{CONTRACTS, problems};
use dsi_contracts::error::{EXIT_OK, fail};
use dsi_contracts::json::parse;
use dsi_contracts::process::serve;
use dsi_contracts::{Kind, Result, Value, canonical, digest};
use serde_json::json;

use crate::Io;

pub(crate) fn run(argv: &[String], io: &mut Io) -> Result<u8> {
    if !argv.is_empty() {
        return fail(Kind::Usage, "no_argument_expected");
    }
    let Io { input, out, .. } = io;
    serve(&mut &mut **input, &mut &mut **out, |r| match r.command.as_str() {
        "contract.problems" => match r.input["contract"].as_str() {
            Some(name) if CONTRACTS.contains(&name) && r.input.get("value").is_some() => Ok(Value::from(problems(name, &r.input["value"])?)),
            _ => fail(Kind::Usage, "expected_contract_and_value"),
        },
        "canonical.digest" => {
            let Some(text) = r.input["text"].as_str() else { return fail(Kind::Usage, "text_required") };
            let value = parse(text.as_bytes())?;
            Ok(json!({ "canonical": canonical(&value)?, "digest": digest(&value)? }))
        }
        _ => fail(Kind::Usage, "unknown_command"),
    })?;
    Ok(EXIT_OK)
}
