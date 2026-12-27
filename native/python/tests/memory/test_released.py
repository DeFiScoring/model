"""Memory that rests on released records ends when the release store revokes them."""

from __future__ import annotations

from memory.memory_support import ask, repair, submission
from memory.release_channel import HOUR, Channel

from dsi_intelligence.knowledge.release.impact import create_impact_map
from dsi_intelligence.memory.store import revocations_of


def test_a_revoked_release_record_reaches_the_memory_built_on_it(world, tmp_path) -> None:
    ch = Channel(tmp_path / "channel")
    [record] = ch.ready({"a.md": "Synthetic input."})
    m = world(revocations=revocations_of(ch.store)).m
    m.admit(**submission(repair("exp.clock", parents=[record["record_id"]])))
    assert len(ask(m)["hits"]) == 1
    ch.time += HOUR
    ch.store.apply_notice(ch.notice(record["record_id"]))
    assert ask(m)["hits"] == []


def test_a_revoked_ancestor_stays_revoked_after_the_next_release_and_a_restart(world, tmp_path) -> None:
    ch = Channel(tmp_path / "channel")
    of = {r["data"]["text"]: r for r in ch.admit_all({"a.md": "Parent.", "b.md": "Child.", "c.md": "Other."})}
    of["Child."]["depends_on"] = [of["Parent."]["record_id"]]
    ch.store.apply_notice(ch.notice())
    ch.release(list(of.values()))
    w = world(revocations=revocations_of(ch.store))
    w.m.admit(**submission(repair("exp.clock", parents=[of["Child."]["record_id"]])))
    assert len(ask(w.m)["hits"]) == 1
    ch.time += HOUR
    ch.store.apply_notice(ch.notice(of["Parent."]["record_id"]))
    ch.release([of["Other."]])
    assert ask(w.open(impact=create_impact_map()))["hits"] == []
