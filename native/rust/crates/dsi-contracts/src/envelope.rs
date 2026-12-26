//! The bytes that a signature covers (DSSE v1). The type is signed too, so a signature for one kind of document never
//! fits another. Keys, trust and revocation belong to the authority (#114).

/// The type of a signed authorization.
pub const AUTHORIZATION_TYPE: &str = "application/vnd.dsi.authorization.v1+json";

/// Pre-authentication encoding of a payload.
#[must_use]
pub fn pae(payload_type: &str, body: &[u8]) -> Vec<u8> {
    let mut out = format!("DSSEv1 {} {payload_type} {} ", payload_type.len(), body.len()).into_bytes();
    out.extend_from_slice(body);
    out
}
