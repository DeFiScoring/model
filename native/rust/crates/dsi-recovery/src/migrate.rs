//! Moves a copy of the authority to a new place, for the step from the JavaScript version to this one. The original stays
//! as it is, so going back means to use it again. Both hold the same tables.
//!
//! Two copies of one authority are dangerous: an approval could count once at each. So the original has to be halted, the
//! copy starts halted, and its epoch is far ahead: a signature for one never counts at the other.
use crate::files::{Partial, from_io, inside, sync_all, there, write_new};
use crate::{Hook, drift, no, refused};
use dsi_authority::copy::{Tables, copy_anchor, copy_state, tables};
use dsi_authority::ledger::Ledger;
use dsi_authority::store::{Authority, Clock, Dirs, system_clock};
use dsi_contracts::canonical::canonical;
use dsi_contracts::error::{DsiError, Kind, Result};
use dsi_contracts::time::utc_text;
use dsi_policy::trust::Trust;
use serde_json::{Map, Value, json};
use std::path::Path;

/// Tables whose rows never change or go away. An effect or a withdrawal always leaves one here.
const LASTING: [&str; 4] = ["approvals_used", "duties", "anchor.revoked", "anchor.operations"];
const REPORT: &str = "migration.json";

fn summary(t: &Tables) -> Value {
    t.summary().into_iter().map(|(k, (n, d))| (k, json!({ "rows": n, "digest": d }))).collect::<Map<_, _>>().into()
}
/// The whole audit, and with a ledger also every operation in it.
fn whole(a: &Authority, trust: Option<&Trust>) -> Result<bool> {
    match trust {
        Some(t) => Ok(Ledger::open(a, t.clone())?.verify_audit()?.ok()),
        None => Ok(a.verify_audit()?.ok()),
    }
}
fn pair(d: &Dirs) -> [&Path; 2] {
    [&d.dir, &d.anchor]
}

/// Copies `from` to `to`, compares every row, and makes the copy an authority of its own that is halted. `trust` is the
/// adopted policy, and has to be given exactly when there is a ledger.
pub fn migrate(from: &Dirs, to: &Dirs, trust: Option<&Trust>, clock: Clock, hook: Hook) -> Result<Value> {
    for p in pair(to) {
        if there(p) {
            return no("migration_target_exists");
        }
        for q in pair(from) {
            if inside(p, q)? || inside(q, p)? {
                return no("migration_inside_original");
            }
        }
    }
    if inside(&to.dir, &to.anchor)? || inside(&to.anchor, &to.dir)? {
        return Err(DsiError::new(Kind::Usage, "anchor_not_separate"));
    }
    let at = clock().and_then(utc_text).ok_or_else(|| DsiError::new(Kind::Unavailable, "clock_invalid"))?;
    let before = tables(from)?;
    if before.0.contains_key("anchor.trust") != trust.is_some() {
        return Err(DsiError::new(Kind::Usage, if trust.is_some() { "ledger_missing" } else { "trust_policy_required" }));
    }
    let epoch = {
        let a = Authority::open(from, system_clock())?;
        let m = a.meta()?;
        if !m.halted {
            return no("original_not_halted");
        }
        // Refusals that are not in the audit yet lie in files that this does not copy.
        if a.stopping() || a.refusals_pending() {
            return no("original_stop_unfinished");
        }
        if !whole(&a, trust)? {
            return Err(refused("audit_broken"));
        }
        m.epoch
    };
    let (dir, anchor) = (Partial::new(&to.dir)?, Partial::new(&to.anchor)?);
    let copy = Dirs::new(&dir.path, &anchor.path);
    copy_state(&from.dir, &copy.dir)?;
    hook("copied:state");
    copy_anchor(&from.anchor, &copy.anchor)?;
    // The list of backups, so that the ones from before can still be restored.
    let backups = from.anchor.join("backups.jsonl");
    if there(&backups) {
        write_new(&copy.anchor.join("backups.jsonl"), &std::fs::read(backups).map_err(from_io)?)?;
    }
    hook("copied:anchor");
    let copied = tables(&copy)?;
    // Somebody withdrew something or resumed the original meanwhile, or a file is damaged.
    if copied != before || tables(from)? != before {
        return Err(drift("original_changed"));
    }
    let (a, lost) = Authority::recover_apart(&copy, clock)?;
    hook("recovered");
    if lost != 0 || !whole(&a, trust)? {
        return Err(refused("audit_broken"));
    }
    let new = a.meta()?;
    drop(a);
    let after = tables(&copy)?;
    if LASTING.iter().any(|t| before.0.get(*t) != after.0.get(*t)) || before.more_than(&after, "audit") != 0 || after.more_than(&before, "audit") != 1 {
        return Err(drift("copy_not_equal"));
    }
    let report = json!({ "schema": "dsi.migration-report.v1", "migrated_at": at, "original_epoch": epoch, "epoch": new.epoch, "halted": new.halted, "tables": summary(&before) });
    write_new(&dir.path.join(REPORT), canonical(&report)?.as_bytes())?;
    sync_all(&dir.path)?;
    sync_all(&anchor.path)?;
    hook("before-switch");
    let named = |e: DsiError| if e.code == "target_exists" { refused("migration_target_exists") } else { e };
    // Without its anchor the state does not open, so an interruption between the two leaves nothing usable.
    dir.finish(&to.dir).map_err(named)?;
    hook("state-in-place");
    anchor.finish(&to.anchor).map_err(named)?;
    Ok(report)
}

/// Whether the original can be used again. It cannot when the copy has used an approval, begun an effect or withdrawn
/// something: the original does not know that, so the approval would count again and the withdrawal would be lost.
pub fn compare(original: &Dirs, copy: &Dirs) -> Result<Value> {
    let halted = |d: &Dirs| Ok::<_, DsiError>(Authority::open(d, system_clock())?.meta()?.halted);
    let (halted_original, halted_copy) = (halted(original)?, halted(copy)?);
    let (old, new) = (tables(original)?, tables(copy)?);
    let count = |a: &Tables, b: &Tables| -> (usize, Value) {
        let l: Vec<_> = LASTING.iter().map(|t| (*t, a.more_than(b, t))).collect();
        (l.iter().map(|x| x.1).sum(), l.into_iter().map(|(t, n)| (t.to_owned(), n.into())).collect::<Map<_, _>>().into())
    };
    let ((n, only_new), (m, only_old)) = (count(&new, &old), count(&old, &new));
    let safe = n == 0 && m == 0 && halted_original && halted_copy;
    Ok(
        json!({ "safe_to_go_back": safe, "original_halted": halted_original, "copy_halted": halted_copy, "only_in_copy": only_new, "only_in_original": only_old }),
    )
}
