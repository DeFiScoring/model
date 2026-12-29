"""Whole evidence groups are selected by the full serialized prompt budget."""

from assistant.assistant_support import NOW, PRODUCT, ctx, replies, run
from assistant.test_ask import Altered

from dsi_intelligence.assistant.ask import ask
from dsi_intelligence.assistant.evidence import create_git_evidence
from dsi_intelligence.assistant.prompt_budget import fit_evidence


def item(id, **more):
    return {"evidence": {"id": id, "parents": []}, "text": f"Passage {id}", **more}


def test_a_group_and_its_links_are_never_cut_and_unknown_partners_refuse():
    items = [item("first"), item("left", conflicts_with=["right"]), item("right", support_needs=["link"]), item("link"), item("optional")]
    result = fit_evidence(items, lambda kept: len(kept) <= 4)
    assert [(x["label"], x["evidence"]["id"]) for x in result] == [("E1", "first"), ("E2", "left"), ("E3", "right"), ("E4", "link")]
    assert fit_evidence(items, lambda kept: len(kept) <= 3) is None
    assert fit_evidence([items[0], items[1]], lambda _: True) is None


def test_assistant_never_accepts_a_citation_removed_from_the_measured_prompt(repo):
    statement, removed = "The expiry setting is checked on each request.", "The worker reads an external queue."
    revision = repo.commit({"docs/a.md": statement + "\n", "docs/b.md": removed + "\n"})
    base = create_git_evidence(clone=repo.dir, repo=PRODUCT, scope=["docs/"], proposals=[], now=NOW)
    q = {"question": "How is expiry checked?", "repo": PRODUCT, "revision": revision, "release": "none"}
    items = [next(x for x in base.search(question=text, revision=revision)["items"] if text in x["text"]) for text in (statement, removed)]
    fixed = Altered(base, items)
    claims = [{"text": statement, "quote": statement, "evidence": ["E1"]}, {"text": removed, "quote": removed, "evidence": ["E2"]}]
    r = run(ask(q, source=fixed, infer=replies(claims), ctx=ctx(), prompt_fits=lambda messages, _: removed not in messages[-1]["content"]))
    assert [c["text"] for c in r["claims"]] == [statement]
    assert [c["reason"] for c in r["rejected_claims"]] == ["unknown_evidence"]
    assert "prompt_evidence_omitted" in r["gaps"]
    refuse = run(ask(q, source=fixed, infer=replies(claims), ctx=ctx(), prompt_fits=lambda *_: False))
    assert refuse["abstention_reason"] == "prompt_budget_exhausted" and refuse["model_run"] is None
