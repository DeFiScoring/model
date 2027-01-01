"""Whole evidence groups are selected by the full serialized prompt budget."""

import json

import pytest
from assistant.assistant_support import NOW, PRODUCT, ctx, replies, run
from assistant.test_ask import Altered

from dsi_intelligence.assistant.ask import ask, build_messages, output_schema
from dsi_intelligence.assistant.backend import create_backend
from dsi_intelligence.assistant.demo import DEMO_BACKEND
from dsi_intelligence.assistant.evidence import create_git_evidence
from dsi_intelligence.assistant.prompt_budget import fit_evidence
from dsi_intelligence.core.canonical import sha256
from dsi_intelligence.inference.prompt_budget import PromptCounter
from dsi_intelligence.inference.providers.scripted import create_scripted_provider
from dsi_intelligence.inference.scope import current_scope, note


def item(id, **more):
    return {"evidence": {"id": id, "parents": []}, "text": f"Passage {id}", **more}


def test_a_group_and_its_links_are_never_cut_and_unknown_partners_refuse():
    items = [item("first"), item("left", conflicts_with=["right"]), item("right", support_needs=["link"]), item("link"), item("optional")]
    result = fit_evidence(items, lambda kept: len(kept) <= 4)
    assert [(x["label"], x["evidence"]["id"]) for x in result] == [("E1", "first"), ("E2", "left"), ("E3", "right"), ("E4", "link")]
    assert fit_evidence(items, lambda kept: len(kept) <= 3) is None
    assert fit_evidence([items[0], items[1]], lambda _: True) is None


def test_required_groups_keep_original_labels_when_a_higher_ranked_duplicate_is_dropped():
    first, duplicate, optional, required = [item(id, label=f"E{n}") for n, id in enumerate(["first", "duplicate", "optional", "required"], 1)]
    duplicate["text"] = first["text"]
    required["required"] = True
    result = fit_evidence([first, duplicate, optional, required], lambda kept: len(kept) <= 3)
    assert [(x["label"], x["evidence"]["id"]) for x in result] == [("E1", "first"), ("E3", "optional"), ("E4", "required")]


@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_two_serialized_templates_at_the_complete_prompt_boundary(repo, delta):
    passages = [
        'The synthetic receipt says "debt_value": "0.000123456" USD. 東京',
        "Aster pauses new loans.",
        "Aster does not pause new loans.",
        "Optional prose describes a synthetic cabinet.",
    ]
    revision = repo.commit({f"docs/{n}.md": text + "\n" for n, text in enumerate(passages)})
    source = create_git_evidence(clone=repo.dir, repo=PRODUCT, scope=["docs/"], proposals=[], now=NOW)
    q = {"question": "What does the synthetic receipt say?", "repo": PRODUCT, "revision": revision, "release": "none"}
    entries = [
        next(x for x in source.search(question=text, revision=revision)["items"] if text in x["text"]) for text in passages
    ]
    entries[0] = {**entries[0], "required": True}
    entries[1] = {**entries[1], "conflicts_with": [entries[2]["evidence"]["id"]]}
    fixed = Altered(source, entries)
    required = [{**x, "label": f"E{n}"} for n, x in enumerate(entries[:3], 1)]
    messages = build_messages(q["question"], required)
    reserve = 128

    def wire(value):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()

    def make_payload(overhead):
        return lambda call, *, schema=None: {"template": "header" + "x" * overhead, "messages": call["messages"], "schema": schema}

    short_count = len(wire(make_payload(0)({"messages": messages}, schema=output_schema())))
    limit = short_count + reserve + delta
    for overhead in (0, 1):
        template, tokenizer = str(overhead) * 64, "a" * 64
        config = {**DEMO_BACKEND, "context_tokens": limit, "max_output_tokens": reserve, "tokenizer_sha256": tokenizer, "template_sha256": template}
        provider = create_scripted_provider(model={"id": "scripted", "context_tokens": limit, "max_output_tokens": reserve})
        provider.prompt_payload, provider.serialize_prompt = make_payload(overhead), wire

        async def generate(call, *, signal=None):
            provider.calls.append(call)
            counted = len(wire(provider.prompt_payload(call, schema=current_scope().schema)))
            note(tokens_in=counted, tokens_out=12, synthetic=True)
            return {"text": '{"claims":[],"uncertainty":[],"missing":[]}', "finish_reason": "stop",
                    "usage": {"prompt_tokens": counted, "output_tokens": 12}}

        provider.generate = generate
        backend = create_backend(config, provider=provider, prompt_counter=PromptCounter(tokenizer, template, lambda body: len(wire(body))))
        assert backend is not None
        observed = []

        async def infer(**request):
            result = await backend.infer(**request)
            observed.append(result)
            return result

        try:
            answer = run(ask(q, source=fixed, infer=infer, ctx=ctx(), prompt_fits=backend.prompt_fits))
        finally:
            backend.close()
        if delta < overhead:
            assert answer["abstention_reason"] == "prompt_budget_exhausted" and not provider.calls and not observed
        else:
            [call] = provider.calls
            assert call["messages"] == messages
            assert [x["id"] for x in answer["evidence"]] == [x["evidence"]["id"] for x in required]
            assert observed[0]["accounting"]["tokens_charged"] == short_count + overhead + 12
            assert observed[0]["accounting"]["payload_digest"] == sha256(wire(make_payload(overhead)(call, schema=output_schema())))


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


def test_unverifiable_required_evidence_refuses_before_prompt_dispatch(repo):
    kept, lost = "Aster uses a council.", "The council can pause new loans."
    revision = repo.commit({"docs/council.md": kept + "\n", "docs/controls.md": lost + "\n"})
    base = create_git_evidence(clone=repo.dir, repo=PRODUCT, scope=["docs/"], proposals=[], now=NOW)
    items = [next(x for x in base.search(question=text, revision=revision)["items"] if text in x["text"]) for text in (kept, lost)]
    items[1] = {**items[1], "required": True, "text": "The council has unrestricted permissions."}
    q = {"question": "Who governs Aster, and what can they pause?", "repo": PRODUCT, "revision": revision, "release": "none"}

    async def infer(**request):
        pytest.fail("a partial prompt was dispatched after losing required evidence")

    result = run(ask(q, source=Altered(base, items), infer=infer, ctx=ctx(), prompt_fits=lambda *_: True))
    assert result["abstention_reason"] == "required_prompt_evidence_unavailable"
    assert result["rejected_evidence"][0]["reason"] == "text_differs_from_evidence"
