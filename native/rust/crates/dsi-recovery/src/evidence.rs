//! A folder of `dsi.evidence.v1` records, one file each. It is the smallest store that shows how withdrawn evidence stays
//! withdrawn after a restore. The product store has its own watermark and notices.
use crate::files::{Listed, from_io, names, private_folder, write_new};
use crate::{drift, refused};
use dsi_authority::store::Authority;
use dsi_contracts::canonical::{canonical, sha256};
use dsi_contracts::contract::assert_contract;
use dsi_contracts::error::{DsiError, Kind, Result};
use dsi_contracts::json::parse;
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::Path;

/// A write that has not ended.
pub(crate) const UNFINISHED: &str = ".tmp-";
/// The file of a record.
pub fn file_of(id: &str) -> String {
    format!("{}.json", &sha256(id.as_bytes())[..32])
}
fn id_of(r: &Value) -> &str {
    r["id"].as_str().unwrap_or_default()
}

/// Saves one record.
pub fn put(dir: &Path, record: &Value) -> Result<()> {
    assert_contract("evidence", record)?;
    // Only the anchor survives a restore, so only a revocation there withdraws a record for good.
    if record["admission"] == "revoked" {
        return Err(refused("withdraw_with_revoke"));
    }
    private_folder(dir)?;
    let mut b = [0; 6];
    getrandom::fill(&mut b).map_err(|_| DsiError::new(Kind::Unavailable, "randomness_unavailable"))?;
    let tmp = dir.join(format!("{UNFINISHED}{}", b.iter().map(|x| format!("{x:02x}")).collect::<String>()));
    write_new(&tmp, canonical(record)?.as_bytes())?;
    fs::rename(tmp, dir.join(file_of(id_of(record)))).map_err(from_io)
}

/// Every record by its ID.
pub type Records = BTreeMap<String, Value>;
/// Reads and checks every record.
pub fn read(dir: &Path) -> Result<Records> {
    let mut out = Records::new();
    for name in names(dir)?.into_iter().filter(|n| !n.starts_with(UNFINISHED)) {
        let r = fs::read(dir.join(&name)).ok().and_then(|b| parse(&b).ok()).filter(|r| assert_contract("evidence", r).is_ok());
        let r = r.filter(|r| file_of(id_of(r)) == name).ok_or_else(|| drift("evidence_corrupt"))?;
        out.insert(id_of(&r).to_owned(), r);
    }
    Ok(out)
}

/// Why somebody may not see a record.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Withheld {
    /// By its ID or its content.
    Revoked,
    /// Nobody admitted it.
    NotAdmitted,
    /// A record that it rests on is withheld or missing.
    DependsOnWithheld,
}
/// The records that are withheld. `revoked` answers for a kind and an ID.
pub fn withheld(records: &Records, revoked: impl Fn(&str, &str) -> Result<bool>) -> Result<BTreeMap<String, Withheld>> {
    let mut out = BTreeMap::new();
    for (id, r) in records {
        if r["admission"] == "revoked" || revoked("record", id)? || revoked("record-digest", r["content_digest"].as_str().unwrap_or_default())? {
            out.insert(id.clone(), Withheld::Revoked);
        } else if r["admission"] != "admitted" {
            out.insert(id.clone(), Withheld::NotAdmitted);
        }
    }
    loop {
        let bad = |p: &Value| p.as_str().is_none_or(|p| !records.contains_key(p) || out.contains_key(p));
        let more: BTreeSet<String> = records
            .iter()
            .filter(|(id, r)| !out.contains_key(*id) && r["parents"].as_array().is_none_or(|l| l.iter().any(bad)))
            .map(|(id, _)| id.clone())
            .collect();
        if more.is_empty() {
            return Ok(out);
        }
        out.extend(more.into_iter().map(|id| (id, Withheld::DependsOnWithheld)));
    }
}
/// What the authority says about these records now.
pub fn withheld_now(records: &Records, a: &Authority) -> Result<BTreeMap<String, Withheld>> {
    withheld(records, |kind, id| Ok(a.is_revoked(kind, id)?))
}

/// One record for one reader. Reads the files and the rights again on every call.
pub fn answer(dir: &Path, id: &str, a: &Authority) -> Result<Value> {
    let records = read(dir)?;
    let gone = withheld_now(&records, a)?;
    match records.get(id) {
        Some(r) if !gone.contains_key(id) => {
            Ok(json!({ "summary": r["summary"], "evidence_id": id, "content_digest": r["content_digest"], "citations": r["citations"] }))
        }
        _ => Err(DsiError::new(Kind::Abstained, if gone.contains_key(id) { "evidence_withdrawn" } else { "evidence_missing" })),
    }
}

/// Removes from a restored store what may not come back. Gives the number of withheld records.
pub(crate) fn clean(dir: &Path, files: &[Listed], a: &Authority) -> Result<usize> {
    // Nothing reads an unfinished write, but it can hold text that was withdrawn since.
    for f in files.iter().filter(|f| f.path.starts_with(UNFINISHED)) {
        fs::remove_file(dir.join(&f.path)).map_err(from_io)?;
    }
    let gone = withheld_now(&read(dir)?, a)?;
    for id in gone.keys() {
        fs::remove_file(dir.join(file_of(id))).map_err(from_io)?;
    }
    Ok(gone.len())
}
