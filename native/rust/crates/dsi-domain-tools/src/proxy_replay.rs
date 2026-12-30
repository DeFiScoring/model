//! Bridge between the existing chain replay and the offline EIP-1967 interpreter.
//! No RPC or new authority route is provided here.

use dsi_assurance::proxy::{Replay as EvidenceReplay, Replayed};
use dsi_chain::replay::{Finality, Replay};
use dsi_replay::evidence::instant;
use dsi_replay::{Error, Result};

/// The caller constructs the replay from the admitted tape prefix at this cutoff.
/// This adapter binds raw captures to that replay. It does not derive EVM logs
/// or storage from balance deltas.
pub struct AtCutoff<'a> {
    replay: &'a Replay,
    known_at: &'a str,
    checkpoint: String,
}

impl<'a> AtCutoff<'a> {
    /// The checkpoint digest and cutoff are read together from the admitted replay manifest.
    ///
    /// # Errors
    /// If this replay does not have the state pinned for that cutoff, or the date is invalid.
    pub fn new(replay: &'a Replay, known_at: &'a str, expected_checkpoint: &str) -> Result<Self> {
        instant(known_at)?;
        let checkpoint = replay.checkpoint().digest;
        if checkpoint != expected_checkpoint {
            return Err(Error::refused("replay_checkpoint_mismatch"));
        }
        Ok(Self { replay, known_at, checkpoint })
    }
}

impl EvidenceReplay for AtCutoff<'_> {
    fn network(&self) -> &str {
        self.replay.profile().id
    }

    fn cutoff(&self) -> &str {
        self.known_at
    }

    fn checkpoint(&self) -> &str {
        &self.checkpoint
    }

    fn block(&self, height: i64) -> Result<Replayed> {
        let hash = self.replay.canonical_at(height).ok_or_else(|| Error::refused("proxy_history_gap"))?;
        let support = self.replay.supports(hash).map_err(Error::refused)?;
        let b = self.replay.block(hash).ok_or_else(|| Error::refused("proxy_history_gap"))?;
        let effective_at = b.effective_at.ok_or_else(|| Error::refused("proxy_block_time_unknown"))?;
        let observed_at = b.header.observed_at.ok_or_else(|| Error::refused("proxy_observation_time_unknown"))?;
        let (_, parent_hash) = b.parent.ok_or_else(|| Error::refused("proxy_parent_unknown"))?;
        Ok(Replayed { hash: hash.into(), parent_hash, effective_at, observed_at, finalized: support == Finality::Finalized })
    }
}
