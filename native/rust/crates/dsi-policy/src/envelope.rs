//! Signed statements in the DSSE v1 format, the envelope of in-toto and
//! Sigstore, with Ed25519. The type is signed too, so a signature made for
//! another kind of document never verifies here.
use crate::shapes::has_exact_keys;
use crate::signing::{Signer, SigningKey, VerifyingKey, base64, base64_exact, signature_valid};
use dsi_contracts::canonical;
use dsi_contracts::error::DsiError;
use dsi_contracts::json::parse;
use serde_json::{Value, json};

/// A decision about an operation.
pub const AUTHORIZATION: &str = "application/vnd.dsi.authorization.v1+json";
/// An actor that asks for a session in its own name.
pub const SESSION_REQUEST: &str = "application/vnd.dsi.session-request.v1+json";
/// Limit for the encoded payload. It is checked before anything is decoded.
pub const MAX_PAYLOAD_CHARS: usize = 16_384;

fn pae(kind: &str, body: &[u8]) -> Vec<u8> {
    let mut out = format!("DSSEv1 {} {kind} {} ", kind.len(), body.len()).into_bytes();
    out.extend_from_slice(body);
    out
}

/// For the signer's own tool and for tests. No agent process holds an approver's key.
pub fn seal(kind: &str, statement: &Value, keyid: &str, key: &SigningKey) -> Result<Value, DsiError> {
    let body = canonical(statement)?.into_bytes();
    let sig = base64(&key.sign(&pae(kind, &body)).to_bytes());
    Ok(json!({ "payloadType": kind, "payload": base64(&body), "signatures": [{ "keyid": keyid, "sig": sig }] }))
}

/// The key ID of a bounded envelope of this type with one signature, or None. Says nothing about who signed.
pub fn keyid_of<'a>(kind: &str, e: &'a Value) -> Option<&'a str> {
    let one = e["signatures"].as_array().filter(|l| l.len() == 1).map(|l| &l[0])?;
    let good = has_exact_keys(e, &["payloadType", "payload", "signatures"])
        && e["payloadType"] == kind
        && e["payload"].as_str().is_some_and(|p| p.len() <= MAX_PAYLOAD_CHARS)
        && has_exact_keys(one, &["keyid", "sig"])
        && one["sig"].as_str().is_some_and(|s| s.len() == 88);
    one["keyid"].as_str().filter(|k| good && k.encode_utf16().count() <= 128)
}

/// The statement, or None. The payload is parsed only after the signature holds.
pub fn open(kind: &str, e: &Value, key: &VerifyingKey) -> Option<Value> {
    let body = base64_exact(e["payload"].as_str()?)?;
    if !signature_valid(&pae(kind, &body), e["signatures"][0]["sig"].as_str()?, key) {
        return None;
    }
    // Two parsers must never read one signed object in two ways.
    let text = std::str::from_utf8(&body).ok()?;
    let v = parse(text.as_bytes()).ok()?;
    (canonical(&v).ok()? == text).then_some(v)
}
