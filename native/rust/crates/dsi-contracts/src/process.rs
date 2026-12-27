//! One JSON line in, one JSON line out, between local processes. See `migration/contracts/README.md`.
//! A message is never an authorization. A missing, late or malformed answer is a failure.
use std::ffi::OsString;
use std::io::{BufRead, Read, Write};
use std::os::unix::process::CommandExt as _;
use std::path::Path;
use std::process::{Child, Command, ExitStatus, Stdio};
use std::sync::mpsc;
use std::thread;
use std::time::{Duration, Instant};

use rustix::process::{Pid, Signal, WaitId, WaitIdOptions, kill_process_group, waitid};
use serde_json::{Value, json};

use crate::canonical::{canonical, digest};
use crate::contract::assert_contract;
use crate::error::{DsiError, Kind, Result, fail};
use crate::json::parse;

/// Largest message in bytes, with its line break.
pub const MAX_LINE: usize = 8 * 1024 * 1024;
/// Longest deadline in milliseconds.
pub const MAX_DEADLINE_MS: u64 = 3_600_000;

/// One request.
#[derive(Clone, Debug, PartialEq)]
pub struct Request {
    /// Unique in one stream.
    pub id: String,
    /// The name of the command.
    pub command: String,
    /// The commit that the input belongs to.
    pub revision: Option<String>,
    /// The input. The command defines its contract.
    pub input: Value,
    /// Time from the start of the request.
    pub deadline_ms: u64,
}

impl Request {
    fn message(&self) -> Result<Value> {
        Ok(json!({
            "schema": "dsi.process-request.v1", "id": self.id, "command": self.command, "revision": self.revision,
            "input": self.input, "input_digest": digest(&self.input)?, "deadline_ms": self.deadline_ms,
        }))
    }
}

fn line(name: &str, message: &Value) -> Result<String> {
    assert_contract(name, message)?;
    let text = canonical(message)? + "\n";
    if text.len() > MAX_LINE { fail(Kind::Usage, "message_too_large") } else { Ok(text) }
}

/// The next message, or `None` at the end of the stream. Memory stays bounded by [`MAX_LINE`].
///
/// # Errors
/// `usage` for a line that is too long, has no line break or does not fit the contract.
pub fn read_message(input: &mut impl BufRead, name: &str) -> Result<Option<Value>> {
    let mut bytes = Vec::new();
    let limit = MAX_LINE as u64;
    input.take(limit).read_until(b'\n', &mut bytes).map_err(|_| DsiError::new(Kind::Unavailable, "stream_unreadable"))?;
    if bytes.is_empty() {
        return Ok(None);
    }
    if bytes.last() != Some(&b'\n') {
        return fail(Kind::Usage, if bytes.len() == MAX_LINE { "message_too_large" } else { "message_truncated" });
    }
    let value = parse(&bytes)?;
    assert_contract(name, &value)?;
    Ok(Some(value))
}

/// Answers requests until the input ends. The first malformed message ends the stream, because nothing after it can be trusted.
///
/// # Errors
/// `usage` for a malformed or repeated request, `unavailable` when the answer cannot be written.
pub fn serve(input: &mut impl BufRead, output: &mut impl Write, mut handle: impl FnMut(&Request) -> Result<Value>) -> Result<()> {
    let mut seen = std::collections::BTreeSet::new();
    while let Some(m) = read_message(input, "process-request")? {
        let word = |k: &str| m[k].as_str().map(str::to_owned);
        let request = Request {
            id: word("id").unwrap_or_default(),
            command: word("command").unwrap_or_default(),
            revision: word("revision"),
            input: m["input"].clone(),
            deadline_ms: m["deadline_ms"].as_u64().unwrap_or(0),
        };
        if !seen.insert(request.id.clone()) {
            return fail(Kind::Usage, "request_repeated");
        }
        let text = handle(&request).and_then(|out| {
            line("process-response", &json!({ "schema": "dsi.process-response.v1", "id": request.id, "input_digest": m["input_digest"], "output_digest": digest(&out)?, "output": out, "error": null }))
        });
        let text = match text {
            Ok(text) => text,
            Err(e) => line(
                "process-response",
                &json!({ "schema": "dsi.process-response.v1", "id": request.id, "input_digest": m["input_digest"], "output": null, "output_digest": null, "error": { "kind": e.kind.name(), "code": e.code } }),
            )?,
        };
        output.write_all(text.as_bytes()).and_then(|()| output.flush()).map_err(|_| DsiError::new(Kind::Unavailable, "stream_closed"))?;
    }
    Ok(())
}

/// A program and what it may see. Nothing of this process is passed on that is not named here.
#[derive(Clone, Debug)]
pub struct Program<'a> {
    /// The path of the program. It is never looked up in `PATH`.
    pub path: &'a Path,
    /// Its arguments.
    pub args: &'a [OsString],
    /// Its whole environment.
    pub env: &'a [(OsString, OsString)],
    /// Its working directory.
    pub dir: &'a Path,
}

fn number(child: &Child) -> Option<Pid> {
    i32::try_from(child.id()).ok().and_then(Pid::from_raw)
}

/// Stops the group and returns how the peer itself ended.
fn stop(child: &mut Child) -> Option<ExitStatus> {
    if let Some(group) = number(child) {
        let _ = kill_process_group(group, Signal::KILL);
    }
    child.wait().ok()
}

/// Waits for the end of a process whose output has ended. It is not reaped here, so its number still names its group.
fn ended(child: &Child, until: Instant) -> bool {
    let options = WaitIdOptions::EXITED | WaitIdOptions::NOWAIT | WaitIdOptions::NOHANG;
    loop {
        match number(child).map(|pid| waitid(WaitId::Pid(pid), options)) {
            Some(Ok(Some(_))) => return true,
            Some(Ok(None)) if Instant::now() < until => thread::sleep(Duration::from_millis(1)),
            _ => return false,
        }
    }
}

/// Starts the program, sends one request and returns the output. The process group is stopped on every path.
///
/// # Errors
/// The typed error of the peer, or `unavailable` or `usage` when there is no valid answer in time.
pub fn call(program: &Program, request: &Request) -> Result<Value> {
    let message = request.message()?;
    let text = line("process-request", &message)?;
    let until = Instant::now() + Duration::from_millis(request.deadline_ms);
    let mut child = Command::new(program.path)
        .args(program.args)
        .env_clear()
        .envs(program.env.iter().map(|(k, v)| (k, v)))
        .current_dir(program.dir)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .process_group(0)
        .spawn()
        .map_err(|_| DsiError::new(Kind::Unavailable, "peer_not_started"))?;
    let (Some(mut stdin), Some(stdout)) = (child.stdin.take(), child.stdout.take()) else {
        stop(&mut child);
        return fail(Kind::Internal, "peer_without_pipes");
    };
    // Written by its own thread, because a peer that does not read would block this one past the deadline.
    let writer = thread::spawn(move || stdin.write_all(text.as_bytes()));
    let (send, receive) = mpsc::channel();
    let reader = thread::spawn(move || {
        let mut bytes = Vec::new();
        let done = stdout.take(MAX_LINE as u64 + 1).read_to_end(&mut bytes).is_ok();
        let _ = send.send(done.then_some(bytes));
    });
    let answer = receive.recv_timeout(until.saturating_duration_since(Instant::now()));
    let in_time = answer.is_ok() && ended(&child, until);
    // Also after a good answer: the peer may have left a process behind.
    let status = stop(&mut child).filter(|_| in_time);
    let _ = (writer.join(), reader.join());
    let (Ok(answer), Some(status)) = (answer, status) else { return fail(Kind::Unavailable, "deadline_exceeded") };
    let Some(bytes) = answer else { return fail(Kind::Unavailable, "stream_unreadable") };
    let mut rest = bytes.as_slice();
    let Some(response) = read_message(&mut rest, "process-response")? else { return fail(Kind::Unavailable, "peer_gave_no_answer") };
    if !rest.is_empty() {
        return fail(Kind::Usage, "answer_repeated");
    }
    if response["id"] != message["id"] || response["input_digest"] != message["input_digest"] {
        return fail(Kind::Usage, "answer_for_another_request");
    }
    if !status.success() {
        return fail(Kind::Unavailable, "peer_failed");
    }
    if response["error"].is_null() {
        return Ok(response["output"].clone());
    }
    let word = |k: &str| response["error"][k].as_str().unwrap_or_default();
    Err(DsiError::new(Kind::from_name(word("kind")).unwrap_or(Kind::Internal), word("code")))
}
