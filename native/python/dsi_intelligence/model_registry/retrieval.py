"""Gives retrieval/ what the registry knows about an embedder, a reranker or a model that compares a claim with a passage.

It starts nothing and scores nothing. retrieval/ compares the pin with that of its index, and leaves the model out when they differ.
"""

from __future__ import annotations

from ..core.canonical import digest
from ..core.errors import fail
from .documents import Json
from .registry import Model


def pin(m: Model) -> Json:
    """What an index and a result have to name. model_digest is that of the whole profile, so a changed prefix, pooling or
    threshold is another model too."""
    if m.kind == "chat":
        fail("usage", "not_a_retrieval_model")
    out = {"name": m.id, "version": str(m.profile["revision"]), "model_digest": m.digest}
    return {**out, "dim": m.profile["retrieval"]["dimension"]} if m.kind == "embed" else out


def index_digest(m: Model) -> str:
    """The digest of everything that can change the vector of a passage. The query prefix, the threshold and the memory cannot, so
    an index stays usable when only they change. A cache of results needs the pin instead."""
    if m.kind != "embed":
        fail("usage", "not_an_embedder")
    p, r = m.profile, m.profile["retrieval"]
    return digest({
        "schema": "dsi.passage-vectors.v1", **{k: p[k] for k in ("weights", "adapter", "runtime")}, **{k: r[k] for k in ("dimension", "text_form", "pooling")},
        "max_input_tokens": p["serving"]["context_tokens"], "over_limit": p["serving"]["over_limit"],
    })


def settings(m: Model) -> Json:
    """How the model has to be used: its text form and prefix, or its labels and input order, its limits, and its threshold or null."""
    if m.kind == "chat":
        fail("usage", "not_a_retrieval_model")
    return {**m.profile["retrieval"], "max_input_tokens": m.profile["serving"]["context_tokens"], "over_limit": m.profile["serving"]["over_limit"]}
