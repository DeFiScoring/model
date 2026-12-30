"""A synthetic shelf of model files with a catalogue. The files hold a header and a few bytes, and no model."""

from __future__ import annotations

import copy
import json
import struct
from pathlib import Path
from typing import Any

from approvals.approval_support import CONTEXT, Rust, StandIn, World
from readiness.readiness_support import evaluation

from dsi_intelligence.core.canonical import digest, sha256
from dsi_intelligence.model_registry.decisions import PURPOSES, ModelDecisions
from dsi_intelligence.model_registry.documents import Catalogue
from dsi_intelligence.model_registry.qualification import MAPPING_DIGEST
from dsi_intelligence.model_registry.registry import Model, Registry, open_registry
from dsi_intelligence.specialists.profiles.catalog import profile as specialist_profile

Json = dict[str, Any]
AT, START, END = "2026-12-27T12:00:00Z", "2026-12-01T00:00:00Z", "2027-03-01T00:00:00Z"
TEMPLATE = "{{ synthetic }}"
AUTHORS = ["model-writer"]
OPERATIONS = ("model_admit", "model_qualify")
SPECIALIST_ID = "protocol-intelligence"
TASK_KIND = "protocol_intelligence"


def context_for(kind: str) -> Json:
    return {**CONTEXT, "purpose": PURPOSES[kind]}


def _text(s: str) -> bytes:
    raw = s.encode()
    return struct.pack("<Q", len(raw)) + raw


def gguf(*, template: str | None = TEMPLATE, context: int = 4096, file_type: int = 15, tail: bytes = b"synthetic", more: dict[str, int | bool] | None = None) -> bytes:
    """A valid start of a GGUF file, without tensors."""
    rows = [
        _text("general.architecture") + struct.pack("<I", 8) + _text("synthetic"), _text("general.file_type") + struct.pack("<II", 4, file_type),
        _text("tokenizer.ggml.tokens") + struct.pack("<IIQ", 9, 8, 2) + _text("a") + _text("b"),
        _text("tokenizer.ggml.scores") + struct.pack("<IIQ", 9, 6, 2) + struct.pack("<ff", 0, 1),
        _text("synthetic.context_length") + struct.pack("<II", 4, context),
        *(_text(k) + (struct.pack("<I?", 7, v) if isinstance(v, bool) else struct.pack("<II", 4, v)) for k, v in (more or {}).items()),
        *([_text("tokenizer.chat_template") + struct.pack("<I", 8) + _text(template)] if template is not None else []),
    ]
    return b"GGUF" + struct.pack("<IQQ", 3, 0, len(rows)) + b"".join(rows) + tail


def file_of(root: Path, rel: str, data: bytes) -> Json:
    f = root / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(data)
    f.chmod(0o644)
    return {"path": rel, "size_bytes": len(data), "sha256": sha256(data)}


class Shelf:
    """Files, documents and decisions of one profile. Change a document and call sync() to renew what depends on it."""

    def __init__(self, base: Path, *, synthetic: bool = False, program: bytes = b"#!/bin/sh\nexit 1\n") -> None:
        # synthetic=False only sets the flag of the manifest. No file here is a model.
        self.base = base
        self.models, self.server = base / "models", base / "server"
        licence = {"spdx": "Apache-2.0", "text_sha256": "a" * 64, "obligations": "Keep the notice.", "uses": ["local_inference", "evaluation"]}
        self.weights: Json = {
            "schema": "dsi.model-weights.v1", "id": "tiny-4b-q4km", "synthetic": synthetic, "family": "synth",
            "upstream": {"name": "example/tiny", "revision": "b" * 40, "quantizer": "example"}, "format": "gguf",
            "files": [file_of(self.models, "tiny/tiny.gguf", gguf())], "tokenizer_sha256": "c" * 64, "template_sha256": sha256(TEMPLATE),
            "quantization": {"label": "Q4_K_M", "bits": 4}, "max_context_tokens": 4096, "licence": licence,
        }
        entry = file_of(self.server, "llama-server", program)
        (self.server / "llama-server").chmod(0o755)
        self.runtime: Json = {
            "schema": "dsi.model-runtime.v1", "id": "llama-b1", "synthetic": synthetic, "dialect": "llama.cpp", "version": "b1", "build": "b1-synthetic",
            "program": "llama-server", "files": [entry],
        }
        self.prompt: Json = {"schema": "dsi.model-prompt.v1", "id": "triage", "version": 1, "sha256": sha256("Sort."), "bytes": 5}
        self.profile: Json = {
            "schema": "dsi.model-profile.v1", "id": "triage-tiny", "revision": 1, "role": "triage", "weights": "", "adapter": None, "runtime": "", "prompt": "",
            "specialist": {"id": SPECIALIST_ID, "version": 1, "digest": specialist_profile(SPECIALIST_ID)["digest"]},
            "serving": {
                "context_tokens": 2048, "parallel": 2, "max_output_tokens": 256, "batch_tokens": 512, "memory_bytes": 10**9, "own_bytes_per_token": 100,
                "memory_basis": "estimated",
            },
            "tasks": [TASK_KIND], "scope": {"max_classification": "internal", "risk_ceiling": "low"},
        }
        self.adapters: list[Json] = []
        self.admissions: list[Json] = []
        self.qualifications: list[Json] = []
        self.withdrawn: list[str] = []
        self.version = 1
        self.sync()

    def sync(self) -> None:
        self.profile |= {"weights": digest(self.weights), "runtime": digest(self.runtime), "prompt": digest(self.prompt)}

    @property
    def id(self) -> str:
        return digest(self.profile)

    def catalogue(self, **o: Any) -> Json:
        return copy.deepcopy({
            "schema": "dsi.model-catalogue.v1", "version": self.version, "weights": [self.weights], "adapters": self.adapters, "runtimes": [self.runtime],
            "prompts": [self.prompt], "profiles": [self.profile], "admissions": self.admissions, "qualifications": self.qualifications,
            "withdrawn": self.withdrawn, **o,
        })

    def places(self) -> dict[str, str]:
        return {digest(self.weights): str(self.models), digest(self.runtime): str(self.server)}

    def open(self, world: World | None = None, *, verify: bool = True, **o: Any) -> Registry:
        r = open_registry(Catalogue(self.catalogue(**o)), places=self.places(), **({"standing": ModelDecisions(world.service).standing} if world else {}))
        if verify:
            for m in r.models():
                r.verify(m)
        return r

    def write(self) -> tuple[Path, Path]:
        """The two files of an operator."""
        c, p = self.base / "catalogue.json", self.base / "places.json"
        c.write_text(json.dumps(self.catalogue()))
        p.write_text(json.dumps({"schema": "dsi.model-places.v1", "roots": self.places()}))
        for f in (c, p):
            f.chmod(0o600)
        return c, p

    def admission(self, **o: Any) -> Json:
        return {"schema": "dsi.model-admission.v1", "profile": self.id, "use": "local_trial", "issued_at": START, "expires_at": END, **o}

    def model(self) -> Model:
        adapter = next((a for a in self.adapters if digest(a) == self.profile["adapter"]), None)
        return Model(self.id, self.profile, self.weights, adapter, self.runtime, self.prompt if self.profile["prompt"] else None)

    def receipt(self, **o: Any) -> Json:
        m = self.model()
        parts = {**m.evaluated_parts(), **{k: sha256(k) for k in ("tools", "corpus", "policy")}}
        parts["tokenizer"] = parts["tokenizer"] or sha256("unknown synthetic tokenizer")
        capability = "protocol-intelligence" if m.kind == "chat" else "retrieval"
        return evaluation(**{
            "profile": self.id, "capability": capability, "parts": parts, "candidate": digest(parts),
            "task_kind": self.profile["tasks"][0], "measured_at": "2026-11-30T00:00:00Z", **o,
        })

    def qualification(self, **o: Any) -> Json:
        r = self.receipt()
        m = self.model()
        return {
            "schema": "dsi.model-qualification.v2", "version": 1, "profile": self.id, "task_kind": self.profile["tasks"][0],
            "binding": {"mapping": MAPPING_DIGEST, "candidate": r["candidate"], "specialist": self.profile["specialist"], "parts": r["parts"], "model_kind": m.kind},
            "scope": {"max_classification": "public", "risk_ceiling": "low"}, "max_context_tokens": 2048, "evidence": [digest(r)],
            "measured": {"latency_ms_p95": 900, "cost_per_accepted_micros": 40}, "issued_at": START, "expires_at": END, **o,
        }

    def sign(self, world: World, kind: str, statement: Json) -> Json:
        """A person signs, the authority records it, and the person adds the record to the catalogue."""
        d = ModelDecisions(world.service)
        receipts = [self.receipt()] if kind == "qualification" else []
        context = context_for(kind)
        request = d.request_for(kind, statement, context, AUTHORS, receipts=receipts)
        out = d.record(kind, statement, world.approve(request, statement={"authors": AUTHORS}), context, AUTHORS, receipts=receipts)
        assert out["status"] == "done", out
        record = {"statement": statement, "request": out["request"], **({"receipts": receipts} if receipts else {})}
        (self.admissions if kind == "admission" else self.qualifications).append(record)
        return record


def model_authority(root: Path, *, real: bool = False) -> World:
    """A test authority with explicit opt-in for the model decision operations."""
    root.mkdir(parents=True, exist_ok=True)
    if real:
        return Rust(root, configure=enable_model_authority)
    w = StandIn(root)
    enable_model_authority(w.policy)
    w.policy_digest = digest(w.policy)
    return w


def enable_model_authority(policy: Json) -> None:
    policy["issuers"]["issuer-people"]["audiences"].append("models")
    for o, purpose in zip(OPERATIONS, PURPOSES.values(), strict=True):
        policy["operations"][o] = {"reviewer_roles": ["human-owner"], "purposes": [purpose], "max_age_ms": 3_600_000, "max_run_ms": 60_000}
