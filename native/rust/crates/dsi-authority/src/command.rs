//! `dsi authority`, for the person who runs the host. What only takes something away works at once. What gives
//! something back needs a decision that a registered person signed, for exactly the present state.
use crate::broker::{Approvals, Broker, tools_from};
use crate::fault::error;
use crate::ledger::{Context, Ledger, State};
use crate::service::{Audience, Service};
use crate::store::{Authority, Clock, Dirs, announce_stop, system_clock};
use dsi_contracts::error::{EXIT_OK, fail};
use dsi_contracts::json::parse;
use dsi_contracts::process::serve;
use dsi_contracts::{DsiError, Kind, Result, Value, pretty};
use dsi_policy::decision::Request;
use dsi_policy::denials::explain;
use dsi_policy::policy::Policy;
use dsi_policy::principals::Principals;
use dsi_policy::shapes::is_id;
use dsi_policy::trust::{Trust, problems as trust_problems};
use serde_json::json;
use std::collections::BTreeMap;
use std::io::{BufRead, Write};
use std::path::{Path, PathBuf};

/// One line for `dsi help`.
pub const SUMMARY: &str = "Approvals and stops: authority check-policy FILE | explain CODE | status STORE | init STORE | \
halt --state DIR --anchor DIR --by NAME --reason TEXT | revoke KIND ID STORE --by NAME --reason TEXT | resume STORE --context FILE [--decision FILE] | \
reset-clock UTC STORE --context FILE [--decision FILE] | resolve OP_KEY done|not_done STORE --context FILE [--decision FILE] | \
adopt-policy FILE STORE --context FILE [--decision FILE] | serve worker|host STORE --tools FILE. STORE is --state DIR --anchor DIR --policy FILE";

/// Where the command reads and writes.
pub struct Surroundings<'a> {
    /// Relative paths start here.
    pub dir: &'a Path,
    /// Standard input, for `serve`.
    pub input: &'a mut dyn BufRead,
    /// Standard output.
    pub out: &'a mut dyn Write,
    /// The clock. Tests use their own.
    pub clock: Option<Clock>,
}

const OPTIONS: [&str; 9] = ["state", "anchor", "policy", "tools", "by", "reason", "context", "decision", "help"];
const MAX_FILE: u64 = 1_048_576;

struct Args {
    words: Vec<String>,
    options: BTreeMap<&'static str, String>,
    dir: PathBuf,
}
impl Args {
    fn new(argv: &[String], dir: &Path) -> Result<Self> {
        let (mut words, mut options, mut rest) = (vec![], BTreeMap::new(), argv.iter());
        while let Some(a) = rest.next() {
            let Some(flag) = a.strip_prefix("--") else {
                words.push(a.clone());
                continue;
            };
            let (name, value) = flag.split_once('=').map_or((flag, None), |(n, v)| (n, Some(v.to_owned())));
            let Some(name) = OPTIONS.into_iter().find(|o| *o == name) else { return fail(Kind::Usage, "unknown_option") };
            let Some(value) = value.or_else(|| rest.next().cloned()) else { return fail(Kind::Usage, "option_without_value") };
            // Of two values one would be ignored without a word.
            if options.insert(name, value).is_some() {
                return fail(Kind::Usage, "option_repeated");
            }
        }
        Ok(Self { words, options, dir: dir.to_owned() })
    }
    /// The words after the action. Exactly `n` of them, and only these options.
    fn only(&self, n: usize, allowed: &[&str]) -> Result<&[String]> {
        if self.words.len() != n + 1 {
            return fail(Kind::Usage, "wrong_number_of_arguments");
        }
        if self.options.keys().any(|k| !allowed.contains(k)) {
            return fail(Kind::Usage, "option_not_for_this_action");
        }
        Ok(&self.words[1..])
    }
    fn need(&self, name: &str) -> Result<&str> {
        let code = if ["state", "anchor", "policy"].contains(&name) { "state_anchor_and_policy_required" } else { "option_required" };
        self.options.get(name).map(String::as_str).ok_or_else(|| DsiError::with(Kind::Usage, code, format!("--{name}")))
    }
    fn json(&self, file: &str) -> Result<Value> {
        let path = self.dir.join(file);
        let unreadable = |_| DsiError::new(Kind::Unavailable, "file_unreadable");
        if std::fs::metadata(&path).map_err(unreadable)?.len() > MAX_FILE {
            return fail(Kind::Usage, "file_too_large");
        }
        // The parser also refuses what is JSON but has two meanings. Its reason goes into the detail.
        parse(&std::fs::read(&path).map_err(unreadable)?).map_err(|e| DsiError::with(Kind::Usage, "file_is_not_json", e.code))
    }
    fn dirs(&self) -> Result<Dirs> {
        Ok(Dirs::new(self.dir.join(self.need("state")?), self.dir.join(self.need("anchor")?)))
    }
    fn trust(&self) -> Result<Trust> {
        Trust::from_value(&self.json(self.need("policy")?)?)
    }
    /// Who does it goes into the audit. Nobody checks it: whoever can run this command already controls the files.
    fn by(&self) -> Result<&str> {
        let by = self.need("by")?;
        if is_id(by) { Ok(by) } else { fail(Kind::Usage, "name_malformed") }
    }
    fn context(&self) -> Result<Context> {
        Context::from_value(&self.json(self.need("context")?)?).ok_or_else(|| DsiError::new(Kind::Usage, "context_malformed"))
    }
}

/// Runs `dsi authority` and gives the exit code.
///
/// # Errors
/// The reason, with the kind that selects the exit code.
pub fn run(argv: &[String], around: Surroundings) -> Result<u8> {
    const STORE: [&str; 3] = ["state", "anchor", "policy"];
    let args = Args::new(argv, around.dir)?;
    let clock = around.clock.unwrap_or_else(system_clock);
    let Surroundings { input, out, .. } = around;
    let mut say = |v: &Value| -> Result<()> {
        let closed = |_| DsiError::new(Kind::Unavailable, "output_closed");
        out.write_all(pretty(v)?.as_bytes()).and_then(|()| out.flush()).map_err(closed)
    };
    let with = |more: &[&'static str]| [&STORE, more].concat();
    match args.words.first().map(String::as_str) {
        Some("check-policy") => {
            let p = args.json(&args.only(1, &[])?[0])?;
            let problems = trust_problems(&p);
            if !problems.is_empty() {
                say(&json!({ "ok": false, "problems": problems }))?;
                return Ok(Kind::Refused.exit());
            }
            let t = Trust::from_value(&p)?;
            say(&json!({ "ok": true, "digest": t.digest, "epoch": t.epoch, "environment": t.environment, "qualified": false }))?;
        }
        Some("explain") => {
            let e = explain(&args.only(1, &[])?[0]);
            say(&e)?;
            if e["code"].is_null() {
                return Ok(Kind::Usage.exit());
            }
        }
        Some("status") => {
            args.only(0, &STORE)?;
            let a = Authority::open(&args.dirs()?, clock)?;
            let r = Ledger::open(&a, args.trust()?)?.report().map_err(|f| error(f.code()))?;
            say(&r)?;
            let empty = |k: &str| r[k].as_array().is_some_and(Vec::is_empty);
            let good =
                r["trust_current"] == true && r["audit"]["ok"] == true && empty("open") && empty("doubtful") && r["halted"] == false && r["stopping"] == false;
            return Ok(if good { EXIT_OK } else { Kind::Failed.exit() });
        }
        Some("init") => {
            args.only(0, &STORE)?;
            // Everything that can be wrong is asked before the files exist.
            let (trust, dirs) = (args.trust()?, args.dirs()?);
            let a = Authority::create(&dirs, clock)?;
            Ledger::install(&a, trust)?;
            say(&json!({ "created": true, "qualified": false }))?;
        }
        Some("halt") => {
            args.only(0, &["state", "anchor", "by", "reason"])?;
            let (dirs, by, reason) = (args.dirs()?, args.by()?, args.need("reason")?);
            // First, and without the tables: from here on everything is refused.
            let announced = announce_stop(&dirs.anchor).is_ok();
            let durable = Authority::open(&dirs, clock).and_then(|a| with_nobody(&a)?.halt(by, reason));
            match durable {
                Ok(id) => say(&json!({ "halted": true, "audit_id": id }))?,
                Err(f) => {
                    let code = f.code();
                    let detail = if announced { "stop announced, everything is refused, but the halt is not recorded" } else { "NOT STOPPED" };
                    return Err(DsiError::with(Kind::Unavailable, code, detail));
                }
            }
        }
        Some("revoke") => {
            let words = args.only(2, &with(&["by", "reason"]))?;
            let a = Authority::open(&args.dirs()?, clock)?;
            let id = with_nobody(&a)?.revoke(&words[0], &words[1], args.by()?, args.need("reason")?)?;
            say(&json!({ "revoked": true, "audit_id": id }))?;
        }
        Some(action @ ("resume" | "reset-clock" | "resolve" | "adopt-policy")) => {
            let n = usize::from(action != "resume") + usize::from(action == "resolve");
            let words = args.only(n, &with(&["context", "decision"]))?;
            let context = args.context()?;
            let a = Authority::open(&args.dirs()?, clock)?;
            let l = Ledger::open(&a, args.trust()?)?;
            let decision = args.options.get("decision").map(|f| args.json(f)).transpose()?;
            let answer = give_back(action, words, &args, &l, &context, decision.as_ref())?;
            say(&answer)?;
        }
        Some("serve") => {
            let audience = match args.only(1, &with(&["tools"]))?[0].as_str() {
                "worker" => Audience::Worker,
                "host" => Audience::Host,
                _ => return fail(Kind::Usage, "worker_or_host"),
            };
            let tools = tools_from(&args.json(args.need("tools")?)?).ok_or_else(|| DsiError::new(Kind::Usage, "tools_malformed"))?;
            let a = Authority::open(&args.dirs()?, clock)?;
            let l = Ledger::open(&a, args.trust()?)?;
            let service = Service::new(&l, tools, Policy::shipped(), audience);
            serve(&mut &mut *input, &mut &mut *out, |m| service.answer(m))?;
        }
        _ => return Err(DsiError::with(Kind::Usage, "unknown_action", "see dsi help authority")),
    }
    Ok(EXIT_OK)
}

/// For what needs no actor: a halt and a withdrawal.
fn with_nobody(a: &Authority) -> std::result::Result<Broker<'_>, crate::fault::Fault> {
    Ok(Broker::new(a, Principals::new(BTreeMap::new())?, BTreeMap::new(), Policy::shipped(), Approvals::SignedDecision))
}

/// Without a decision: what a person has to sign for it. Nothing changes then.
fn give_back(action: &str, words: &[String], args: &Args, l: &Ledger, context: &Context, decision: Option<&Value>) -> Result<Value> {
    let approvals = Approvals::Ledger { ledger: l, resume: Some(context) };
    let b = Broker::new(l.authority(), l.trust().broker_principals(), BTreeMap::new(), Policy::shipped(), approvals);
    let f = |f: crate::fault::Fault| error(f.code());
    let epoch = l.authority().meta().map_err(f)?.epoch;
    let ask = |r: &Request| json!({ "request": r.to_value(), "authority_epoch": epoch, "trust_epoch": l.trust().epoch, "trust_digest": l.trust().digest });
    let done = |code: &'static str, ok: bool| if ok { Ok(json!({ "done": true })) } else { Err(error(code)) };
    match action {
        "resume" => match decision {
            None => Ok(ask(&context.request("authority_resume", "authority", "permission", &b.resume_binding().map_err(f)?.digest))),
            Some(d) => {
                let r = b.resume(d);
                done(r.code, r.allowed())
            }
        },
        "reset-clock" => match decision {
            None => Ok(ask(&context.request("clock_reset", "authority", "permission", &b.clock_binding(&words[0]).map_err(f)?.digest))),
            Some(d) => {
                let r = b.reset_clock(d, &words[0]);
                done(r.code, r.allowed())
            }
        },
        "resolve" => {
            let state = State::from_text(&words[1]).filter(|s| matches!(s, State::Done | State::NotDone));
            let state = state.ok_or_else(|| DsiError::new(Kind::Usage, "done_or_not_done"))?;
            if l.outcome(&words[0]).map_err(f)?.is_none() {
                return Err(error("operation_unknown"));
            }
            match decision {
                None => Ok(ask(&l.resolution(&words[0], state, context).map_err(f)?)),
                Some(d) => l.resolve(&words[0], state, d, context).map(|s| json!({ "done": true, "state": s.name() })).map_err(|r| error(r.code)),
            }
        }
        _ => {
            let next = Trust::from_value(&args.json(&words[0])?)?;
            match decision {
                None => Ok(ask(&Ledger::policy_update(&next, context))),
                Some(d) => l.adopt_policy(next, d, context).map(|()| json!({ "done": true })).map_err(|r| error(r.code)),
            }
        }
    }
}
