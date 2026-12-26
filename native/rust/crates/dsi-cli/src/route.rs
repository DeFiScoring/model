//! Passes a command to the program that implements it. The programs are in one directory next to this one. A program that is
//! missing, late or wrong is a failure, and nothing falls back to JavaScript.
use std::ffi::OsString;

use dsi_contracts::contract::assert_contract;
use dsi_contracts::error::fail;
use dsi_contracts::process::{MAX_DEADLINE_MS, Program, Request, call};
use dsi_contracts::{Kind, Result};
use serde_json::json;

use crate::{Command, Context, Io};

/// Runs a command in its own program and passes on its texts and its exit code.
///
/// # Errors
/// `unavailable` for a program that is missing, late or stopped, `usage` for an answer that does not fit.
pub fn pass_on(command: &Command, argv: &[String], context: &Context, io: &mut Io) -> Result<u8> {
    let path = context.programs.join(&command.program);
    if !path.is_file() {
        return fail(Kind::Unavailable, "program_not_installed");
    }
    let state =
        [("PATH", &context.path), ("HOME", &context.state.home), ("DSI_HOME", &context.state.dsi_home), ("XDG_STATE_HOME", &context.state.xdg_state_home)];
    let mut env: Vec<_> = state.into_iter().filter_map(|(k, v)| Some((OsString::from(k), v.clone()?))).collect();
    env.extend(context.website.iter().map(|w| (OsString::from("DSI_WEBSITE_REPO"), w.clone().into())));
    let input = json!({ "schema": "dsi.cli-call.v1", "command": command.name, "argv": argv });
    assert_contract("cli-call", &input)?;
    let request = Request { id: "cli.one".into(), command: "cli.run".into(), revision: None, input, deadline_ms: MAX_DEADLINE_MS };
    let output = call(&Program { path: &path, args: &[OsString::from("serve")], env: &env, dir: &context.dir }, &request)?;
    assert_contract("cli-result", &output)?;
    io.complain(output["stderr"].as_str().unwrap_or_default());
    io.say(output["stdout"].as_str().unwrap_or_default())?;
    Ok(output["exit"].as_u64().and_then(|n| u8::try_from(n).ok()).unwrap_or(Kind::Internal.exit()))
}
