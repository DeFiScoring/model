//! Signed verification receipts: the shared `dsi.receipt.v1` with the Ed25519 signature of the verifier. A digest alone
//! would show damage, not who verified.
use crate::office::{Office, Signature, id_of};
use dsi_contracts::error::Result;
use dsi_contracts::{canonical, digest};
use dsi_policy::shapes::{has_exact_keys, valid};
use dsi_policy::signing::{Signer, SigningKey, base64, signature_valid};
use serde_json::{Value, json};

fn payload(receipt: &Value) -> Result<Vec<u8>> {
    Ok(format!("dsi.signed-receipt.v1\n{}", canonical(receipt)?).into_bytes())
}
/// The envelope around a receipt. Says nothing about whether the receipt is right.
pub fn sign_receipt(receipt: Value, key: &SigningKey) -> Result<Value> {
    let signature = base64(&key.sign(&payload(&receipt)?).to_bytes());
    Ok(json!({ "schema": "dsi.signed-receipt.v1", "receipt": receipt, "signature": signature }))
}
/// Who signed it, or why it is no receipt of a registered verifier.
pub(crate) fn signed<'a>(envelope: &'a Value, office: &Office<'a>) -> std::result::Result<Signature<'a>, &'static str> {
    let form = has_exact_keys(envelope, &["schema", "receipt", "signature"]) && envelope["schema"] == "dsi.signed-receipt.v1";
    let r = &envelope["receipt"];
    let (true, Some(sig), true) = (form, envelope["signature"].as_str(), valid("receipt", r)) else {
        return Err("receipt_malformed");
    };
    if !office.is(&r["verifier"]) {
        return Err("verifier_not_registered");
    }
    let p = payload(r).map_err(|_| "receipt_malformed")?;
    office.signer(id_of(&r["verifier"]), |k| signature_valid(&p, sig, k)).ok_or("receipt_signature")
}
/// None when the envelope is a valid receipt of a registered verifier. It can still say `failed`.
#[must_use]
pub fn receipt_problem(envelope: &Value, office: &Office) -> Option<&'static str> {
    signed(envelope, office).err()
}
/// Equal for two verifiers that reached the same verdict on the same inputs. Leaves out who, when and on which machine.
pub fn verdict_digest(receipt: &Value) -> Result<String> {
    let mut v = json!({});
    for k in ["task_id", "subject", "repo", "base_sha", "checks", "counts", "result"] {
        v[k] = receipt[k].clone();
    }
    digest(&v)
}
