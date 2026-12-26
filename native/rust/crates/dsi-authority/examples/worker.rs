//! A second process for the tests: it holds a lock, writes, polls, or stops at a
//! chosen moment and waits to be killed. `worker FILE`, where FILE says what to do.
#[path = "../tests/common/mod.rs"]
mod common;
use common::{act, all_tools};
use dsi_authority::broker::{Approvals, Broker, Opening};
use dsi_authority::ledger::{Begun, Ledger};
use dsi_authority::store::{system_clock, Authority, Dirs, NORMAL};
use dsi_policy::decision::Request;
use dsi_policy::policy::Policy;
use dsi_policy::principals::Principals;
use dsi_policy::trust::Trust;
use serde_json::{json, Value};
use std::io::Write;
use std::time::{Duration, Instant};

fn say(x: &str) {
    println!("{x}");
    std::io::stdout().flush().unwrap();
}
fn nap(ms: u64) {
    std::thread::sleep(Duration::from_millis(ms));
}
/// Nothing more happens in this process. Whoever started it ends it with SIGKILL.
fn park() -> ! {
    say("here");
    loop {
        nap(1000);
    }
}

fn main() {
    let job: Value = serde_json::from_slice(&std::fs::read(std::env::args().nth(1).unwrap()).unwrap()).unwrap();
    let text = |k: &str| job[k].as_str().unwrap_or_default().to_owned();
    let number = |k: &str| job[k].as_u64().unwrap_or(0);
    let clock = match job["now"].as_i64() {
        Some(t) => Box::new(move || Some(t)) as _,
        None => system_clock(),
    };
    let a = Authority::open(&Dirs::new(text("dir"), text("anchor")), clock).unwrap();
    let entry = || a.audit(json!({ "at": 1, "event": "synthetic", "code": "allowed" })).unwrap();
    let broker = || {
        Broker::new(
            &a,
            Principals::from_value(&job["principals"]).unwrap(),
            all_tools(),
            Policy::shipped(),
            Approvals::SignedDecision,
        )
    };
    match text("do").as_str() {
        // Holds the write lock. With `stop`, somebody asks for a stop just before it is free again.
        "hold" => {
            a.tx(NORMAL, |_, _| {
                say("locked");
                nap(number("ms"));
                if job["stop"] == true {
                    a.announce_stop().unwrap();
                    nap(50);
                }
                Ok(())
            })
            .unwrap();
        }
        "write" => loop {
            a.tx(NORMAL, |_, _| {
                entry();
                entry();
                Ok(())
            })
            .unwrap();
            say("wrote");
            nap(number("ms"));
        },
        // As many writes as it gets in the time, and the longest wait.
        "rush" => {
            say("ready");
            std::io::stdin().read_line(&mut String::new()).unwrap();
            let (begin, mut n, mut longest) = (Instant::now(), 0, 0);
            while begin.elapsed().as_millis() < u128::from(number("ms")) {
                let t = Instant::now();
                a.tx(NORMAL, |_, _| Ok(entry())).unwrap();
                (n, longest) = (n + 1, longest.max(t.elapsed().as_millis()));
            }
            say(&format!("{n} {longest}"));
        }
        "watch" => loop {
            if let Some(code) = broker().check(&text("grant")) {
                return say(code);
            }
            nap(5);
        },
        "halt" => {
            broker().halt("owner-1", "drill").unwrap();
        }
        "lease" => say(broker().acquire_lease(&text("session"), "wt-race", &common::sha(), 60_000).code),
        "refused" => {
            let b = broker();
            for _ in 0..number("n") {
                let o = Opening {
                    actor: "agent-a",
                    role: common::ANALYST,
                    purpose: "answer",
                    task_id: "t",
                    ttl_ms: 1000,
                };
                assert_eq!(b.open_session(o).code, "halted");
            }
        }
        "record" => {
            for _ in 0..number("n") {
                a.record_refusals().unwrap();
                nap(5);
            }
        }
        // Stops at one moment of an operation.
        "operation" => {
            let l = Ledger::open(&a, Trust::from_value(&job["policy"]).unwrap()).unwrap();
            let r = Request::from_value(&job["request"]).unwrap();
            let effect = || {
                let mut f = std::fs::OpenOptions::new().append(true).create(true).open(text("log")).unwrap();
                f.write_all(b"effect\n").unwrap();
                Ok::<_, dsi_policy::error::DsiError>(json!({}))
            };
            match text("moment").as_str() {
                "in-transaction" => {
                    a.tx(NORMAL, |_, _| -> dsi_authority::fault::Result<()> {
                        entry();
                        park()
                    })
                    .unwrap();
                }
                m @ ("begun" | "performed") => {
                    let Ok(Begun::Started { .. }) = l.begin(&job["envelope"], Some(&r), false) else {
                        panic!()
                    };
                    if m == "performed" {
                        effect().unwrap();
                    }
                    park();
                }
                m => {
                    let mut x = act(|_| {
                        if m == "before-effect" {
                            park();
                        }
                        effect().unwrap();
                        park();
                    });
                    l.run(&job["envelope"], Some(&r), &mut x);
                }
            }
        }
        _ => panic!("unknown job"),
    }
}
