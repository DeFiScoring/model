//! Who somebody is, and whether they still count. Everything comes from the trust policy and the authority. A caller cannot
//! bring its own list of names or keys.
use dsi_authority::broker::Broker;
use dsi_contracts::error::Result;
use dsi_policy::principals::Kind;
use dsi_policy::signing::{VerifyingKey, public_key_text};
use dsi_policy::trust::Trust;
use serde_json::Value;

/// The registered names at one moment.
#[derive(Clone, Copy)]
pub struct Office<'a> {
    /// Knows who was withdrawn, and who wrote for a task.
    pub broker: &'a Broker<'a>,
    /// Names, identities and keys.
    pub trust: &'a Trust,
    /// The time of the host.
    pub now: i64,
}
/// The fields `{ id, role, kind }` of a person, model or program.
pub(crate) fn id_of(actor: &Value) -> &str {
    actor["id"].as_str().unwrap_or_default()
}
pub(crate) struct Signature<'a> {
    pub keyid: &'a str,
    /// One key is one signer, however many names use it.
    pub mark: String,
}

impl<'a> Office<'a> {
    /// The person, model or program behind a name. None for a name that nobody registered, or that is switched off.
    #[must_use]
    pub fn identity(&self, name: &str) -> Option<String> {
        self.trust.principal(name).filter(|p| p.active).map(|p| p.identity.to_lowercase())
    }
    /// True when this name is registered with this role and kind, and with no other role.
    pub(crate) fn is(&self, actor: &Value) -> bool {
        let kind = actor["kind"].as_str().and_then(Kind::from_text);
        self.trust.principal(id_of(actor)).is_some_and(|p| p.active && Some(p.kind) == kind && matches!(p.roles.as_slice(), [r] if actor["role"] == **r))
    }
    /// The registered key of this name that `valid` accepts.
    pub(crate) fn signer(&self, name: &'a str, valid: impl Fn(&VerifyingKey) -> bool) -> Option<Signature<'a>> {
        self.trust.direct_keys(name, self.now).find(|(_, k)| valid(&k.key)).map(|(keyid, k)| Signature { keyid, mark: public_key_text(&k.key) })
    }
    /// True when the authority has withdrawn this name, another name of the same identity, or this key.
    pub fn withdrawn(&self, name: &str, keyid: Option<&str>) -> Result<bool> {
        for n in self.trust.aliases_of(name) {
            if self.broker.withdrawn(&n, keyid)? {
                return Ok(true);
            }
        }
        Ok(false)
    }
    pub(crate) fn epoch(&self) -> Result<i64> {
        Ok(self.broker.authority().meta()?.epoch)
    }
}
