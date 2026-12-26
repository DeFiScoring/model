//! Ed25519 keys and signatures. All arithmetic is done by `ed25519-dalek`.
use base64::Engine;
use base64::engine::general_purpose::{STANDARD, URL_SAFE_NO_PAD};
use ed25519_dalek::Signature;
use ed25519_dalek::pkcs8::DecodePublicKey;
pub use ed25519_dalek::{Signer, SigningKey, VerifyingKey};

/// Standard base64 with padding. One byte string has one accepted spelling.
pub fn base64_exact(s: &str) -> Option<Vec<u8>> {
    STANDARD.decode(s).ok().filter(|b| !b.is_empty() && STANDARD.encode(b) == s)
}
/// The one spelling that [`base64_exact`] accepts.
pub fn base64(bytes: &[u8]) -> String {
    STANDARD.encode(bytes)
}

/// None for a point of small order, which would accept forged signatures, and
/// for a second spelling of a point.
fn sound(raw: &[u8; 32]) -> Option<VerifyingKey> {
    // RFC 8032 wants y < p. The library also reads larger ones, so ask here.
    let mut y = *raw;
    y[31] &= 0x7f;
    let too_large = y[31] == 0x7f && y[1..31].iter().all(|b| *b == 0xff) && y[0] >= 0xed;
    VerifyingKey::from_bytes(raw).ok().filter(|k| !too_large && !k.is_weak())
}

/// A key from its 32 raw bytes in base64url without padding.
pub fn public_key_from(x: &str) -> Option<VerifyingKey> {
    let raw: [u8; 32] = URL_SAFE_NO_PAD.decode(x).ok()?.try_into().ok()?;
    if URL_SAFE_NO_PAD.encode(raw) != x {
        return None;
    }
    sound(&raw)
}
/// The raw form of a key, which [`public_key_from`] reads.
pub fn public_key_text(k: &VerifyingKey) -> String {
    URL_SAFE_NO_PAD.encode(k.as_bytes())
}
/// A key from a PEM "PUBLIC KEY" block, or from the raw form above. None for any other key type.
pub fn public_key_from_any(text: &str) -> Option<VerifyingKey> {
    if text.starts_with("-----BEGIN") { VerifyingKey::from_public_key_pem(text).ok().and_then(|k| sound(k.as_bytes())) } else { public_key_from(text) }
}
/// False for anything that is not one exact signature by this key.
pub fn signature_valid(data: &[u8], signature_base64: &str, key: &VerifyingKey) -> bool {
    let Some(raw) = base64_exact(signature_base64) else { return false };
    let Ok(sig) = Signature::from_slice(&raw) else { return false };
    key.verify_strict(data, &sig).is_ok()
}
