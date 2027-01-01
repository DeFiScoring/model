"""The read-only registry: finds one exact profile, checks its files, and names every reason why it may not run.

There is no method that adds, approves or qualifies anything. An unknown answer is always a refusal.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass

from ..core.canonical import digest, sha256, u16
from ..core.errors import fail
from ..core.times import utc_ms
from .decisions import Standing, no_authority, subject_problem
from .documents import CHAT, Catalogue, Json, within_scope
from .files import Checked, FileProblem, check_files, gguf_facts, gguf_files_complete, open_inside
from .qualification import MAPPING_DIGEST, binding_problem, evidence_problem, receipt_problem, superseded

_PARTS = ("weights", "adapter", "runtime")


@dataclass(frozen=True)
class Model:
    """One profile with everything it names. `digest` is the identity that a decision and a route are about."""

    digest: str
    profile: Json
    weights: Json
    adapter: Json | None
    runtime: Json
    prompt: Json | None

    @property
    def id(self) -> str:
        return self.profile["id"]

    @property
    def synthetic(self) -> bool:
        return any(d is not None and d["synthetic"] for d in (self.weights, self.adapter, self.runtime))

    @property
    def kind(self) -> str:
        """chat, embed, rerank or entail."""
        return "chat" if self.profile["schema"] == CHAT else self.profile["retrieval"]["kind"]

    def identity(self) -> Json:
        """Each part on its own, so a receipt says which of them it used."""
        return {"profile": self.digest, **{k: self.profile[k] for k in (*_PARTS, "prompt", "specialist")}}

    def evaluated_parts(self) -> Json:
        specialist = self.profile["specialist"]
        return {**{k: self.profile[k] for k in (*_PARTS, "prompt")}, "profile": specialist and specialist["digest"],
                "tokenizer": self.weights["tokenizer_sha256"], "template": self.weights["template_sha256"],
                "quantization": digest(self.weights["quantization"])}


class Registry:
    """Use open_registry()."""

    def __init__(self, catalogue: Catalogue, places: Mapping[str, str], standing: Standing) -> None:
        self.catalogue, self._places, self._standing = catalogue, dict(places), standing
        self._checked: dict[str, Checked] = {}
        self._evaluations = [r for r in catalogue.evaluations if receipt_problem(r) is None]
        self._facts: dict[str, tuple[str, ...]] = {}

    @property
    def digest(self) -> str:
        return self.catalogue.digest

    def models(self) -> list[Model]:
        return sorted((deepcopy(self._model(d)) for d in self.catalogue.by["profiles"]), key=lambda m: u16(m.id))

    def _model(self, d: str) -> Model:
        by = self.catalogue.by
        p = by["profiles"][d]
        return Model(d, p, by["weights"][p["weights"]], by["adapters"].get(p["adapter"]), by["runtimes"][p["runtime"]], by["prompts"].get(p["prompt"]))

    def find(self, id: object) -> Model:
        """By the exact name or digest of a profile. An alias is never resolved."""
        found = self.catalogue.named("profiles", id)
        if found is None:
            fail("refused", "model_not_registered")
        return deepcopy(self._model(found[0]))

    def _identity_changed(self, m: Model) -> bool:
        if m.digest not in self.catalogue.by["profiles"]:
            return True
        try:
            return m.digest != digest(m.profile) or any(
                ((value := getattr(m, part)) is not None and digest(value) != m.profile[part])
                or (value is None and m.profile[part] is not None)
                for part in (*_PARTS, "prompt")
            )
        except (TypeError, ValueError, RecursionError):
            return True

    def root_of(self, d: str) -> str | None:
        return self._places.get(d)

    # -- files --------------------------------------------------------------------------------------------------------

    def verify(self, m: Model) -> list[str]:
        """Hashes every file of the model on this machine. Weights take minutes, so call it in a thread. [] means verified."""
        if self._identity_changed(m):
            return ["model_identity_changed"]
        for part in _PARTS:
            d = m.profile[part]
            if d is not None and (document := getattr(m, part)) is not None:
                self._checked[d] = self._check(part, d, document)
                if part == "weights":
                    self._facts[d] = self._header_problems(document, self._checked[d])
        return self.file_problems(m)

    def _check(self, part: str, d: str, document: Json) -> Checked:
        root = self._places.get(d)
        if root is None:
            return Checked("", ("place_unknown",), {})
        # A server that is given a folder reads whatever lies in it.
        return check_files(root, document["files"], exact=part == "adapter" or document.get("format") == "safetensors")

    @staticmethod
    def _header_problems(weights: Json, checked: Checked) -> tuple[str, ...]:
        """The model file also says what it is. A manifest that says otherwise describes another model."""
        if weights["format"] != "gguf" or checked.problems:
            return ()
        try:
            names = sorted(f["path"] for f in weights["files"])
            with open_inside(checked.root, names[0]) as f:
                facts = gguf_facts(f)
        except FileProblem as e:
            return (e.code,)
        except (OSError, ValueError, OverflowError):
            return ("model_header_malformed",)
        out = []
        if not gguf_files_complete(checked.root, names, facts):
            out.append("gguf_shard_count_differs")
        for k in ("template_sha256", "max_context_tokens"):
            if None not in (facts[k], weights[k]) and facts[k] != weights[k]:
                out.append(f"{k}_differs_from_file")
        label = facts["quantization"]["label"]
        if None not in (label, weights["quantization"]["label"]) and label != weights["quantization"]["label"]:
            out.append("quantization_differs_from_file")
        return tuple(out)

    def file_problems(self, m: Model) -> list[str]:
        """Of the last verify(), and whether a file was touched since. Without verify() nothing counts as verified."""
        if self._identity_changed(m):
            return ["model_identity_changed"]
        out = []
        for part in _PARTS:
            d = m.profile[part]
            if d is None:
                continue
            checked = self._checked.get(d)
            if checked is None:
                out.append(f"{part}:not_verified")
            elif checked.problems:
                out += [f"{part}:{p}" for p in checked.problems]
            elif not checked.unchanged():
                out.append(f"{part}:changed_since_verified")
        return [*out, *(f"weights:{p}" for p in self._facts.get(m.profile["weights"], ()))]

    # -- decisions ----------------------------------------------------------------------------------------------------

    def _document_problems(self, m: Model) -> list[str]:
        out = []
        if self.catalogue.withdrawn & {m.digest, *(m.profile[k] for k in (*_PARTS, "prompt"))}:
            out.append("withdrawn")
        for d in (m.weights, m.adapter):
            if d is not None:
                licence = d["licence"]
                if None in (licence["spdx"], licence["text_sha256"], licence["obligations"]):
                    out.append("licence_unknown")
                if "local_inference" not in licence["uses"]:
                    out.append("licence_does_not_cover_use")
        unknown = {
            **({"template": m.weights["template_sha256"]} if m.kind == "chat" else {}),
            **({"pooling": m.profile["retrieval"]["pooling"]} if m.kind == "embed" else {}),
            "revision": m.weights["upstream"]["revision"], "tokenizer": m.weights["tokenizer_sha256"],
            "context": m.weights["max_context_tokens"], "quantization": m.weights["quantization"]["label"],
        }
        return [*dict.fromkeys(out), *(f"{k}_unknown" for k, v in unknown.items() if v is None)]

    def _record_problem(self, kind: str, record: Json, at: int) -> str | None:
        s = record["statement"]
        if digest(s) in self.catalogue.withdrawn:
            return "withdrawn"
        if at < (utc_ms(s["issued_at"]) or 0):
            return f"{kind}_not_yet_valid"
        if at >= (utc_ms(s["expires_at"]) or 0):
            return f"{kind}_expired"
        if (why := subject_problem(kind, record)) is not None:
            return why
        try:
            return self._standing(record["request"])
        except Exception:
            return "authority_error"

    @staticmethod
    def _now(at: str) -> int:
        now = utc_ms(at)
        return fail("usage", "bad_time") if now is None else now

    def admission(self, m: Model, at: str, *, statement_digest: str | None = None) -> tuple[Json | None, list[str]]:
        """Return the currently standing permission with the latest expiry, or the reasons none stands."""
        if self._identity_changed(m):
            return None, ["model_identity_changed"]
        now, refused, allowed = self._now(at), set(), []
        for r in self.catalogue.admissions:
            if r["statement"]["profile"] == m.digest and (statement_digest is None or digest(r["statement"]) == statement_digest):
                if why := self._record_problem("admission", r, now):
                    refused.add(why)
                else:
                    allowed.append(r["statement"])
        if allowed:
            return deepcopy(max(allowed, key=lambda s: (utc_ms(s["expires_at"]) or 0, digest(s)))), []
        return None, sorted(refused) or ["not_admitted"]

    def run_refusals(self, m: Model, at: str, *, statement_digest: str | None = None) -> list[str]:
        """Every reason why this model may not start in a local trial. [] means that a person allowed exactly this one."""
        if self._identity_changed(m):
            return ["model_identity_changed"]
        _, admitted = self.admission(m, at, statement_digest=statement_digest)
        return [*self._document_problems(m), *self.file_problems(m), *admitted]

    def qualification(self, m: Model, kind: str, at: str) -> tuple[Json | None, list[str]]:
        """(statement, []) or (None, reasons). Only the newest version counts, so a withdrawn one never falls back to an older one."""
        if self._identity_changed(m):
            return None, ["model_identity_changed"]
        now = self._now(at)
        out = self._document_problems(m) + self.file_problems(m)
        if m.synthetic:
            out.append("synthetic")
        if m.kind != "chat" and m.profile["retrieval"]["threshold"] is None:
            out.append("threshold_unknown")
        mine = [r for r in self.catalogue.qualifications if r["statement"]["profile"] == m.digest and r["statement"]["task_kind"] == kind]
        if not mine:
            return None, [*out, "not_qualified_for_task"]
        newest = max(mine, key=lambda r: r["statement"]["version"])
        why = self._record_problem("qualification", newest, now) or self._qualification_problem(m, newest, now)
        if why and why not in out:
            out.append(why)
        return (None, out) if out else (deepcopy(newest["statement"]), [])

    def _qualification_problem(self, m: Model, record: Json, now: int) -> str | None:
        statement, receipts = record["statement"], record.get("receipts", [])
        if why := evidence_problem(statement, receipts, at=now):
            return why
        if why := self._qualification_subject(m, statement):
            return why
        if any(digest(r) in self.catalogue.withdrawn or r["digest"] in self.catalogue.withdrawn for r in receipts):
            return "evaluation_withdrawn"
        return "evaluation_superseded" if any(superseded(r, self._evaluations, now) for r in receipts) else None

    def qualification_subject(self, statement: Json, receipts: Sequence[Json], *, at: str) -> str | None:
        """Check current eligibility against the catalogue before a request goes to the authority."""
        model = self.find(statement["profile"])
        problems = self._document_problems(model)
        if problems:
            return problems[0]
        now = self._now(at)
        if now < (utc_ms(statement["issued_at"]) or 0):
            return "qualification_not_yet_valid"
        if now >= (utc_ms(statement["expires_at"]) or 0):
            return "qualification_expired"
        return self._qualification_problem(model, {"statement": statement, "receipts": receipts}, now)

    def _qualification_subject(self, m: Model, statement: Json) -> str | None:
        if statement["task_kind"] not in m.profile["tasks"] or not within_scope(statement["scope"], m.profile["scope"]):
            return "qualification_over_profile"
        if m.synthetic:
            return "synthetic"
        if statement["max_context_tokens"] > m.profile["serving"]["context_tokens"]:
            return "qualification_over_profile"
        if m.kind != "chat" and statement["max_context_tokens"] != m.profile["serving"]["context_tokens"]:
            return "qualification_context_unenforced"
        return binding_problem(statement["binding"], m.kind, m.profile["specialist"], m.evaluated_parts())

    def status(self, at: str) -> Json:
        """For people and for other programs. It opens no connection to a model and starts nothing."""
        rows = []
        for m in self.models():
            admission, reasons = self.admission(m, at)
            run = [*self._document_problems(m), *self.file_problems(m), *reasons]
            kinds = {k: self.qualification(m, k, at) for k in m.profile["tasks"]}
            rows.append({
                "id": m.id, "kind": m.kind, **m.identity(), "synthetic": m.synthetic, "family": m.weights["family"], "dialect": m.runtime["dialect"],
                "artifact_parts": m.evaluated_parts(),
                "admitted_until": admission["expires_at"] if admission is not None else None,
                "qualifications": {
                    k: {"version": st["version"], "expires_at": st["expires_at"], "scope": st["scope"], "evidence": st["evidence"],
                        "candidate": st["binding"]["candidate"], "parts": st["binding"]["parts"], "mapping": st["binding"]["mapping"]}
                    for k, (st, _) in kinds.items() if st is not None
                },
                "may_run_in_trial": not run, "run_refusals": run, "qualified": {k: s is not None for k, (s, _) in kinds.items()},
                "qualification_refusals": {k: why for k, (_, why) in kinds.items() if why},
            })
        return {"schema": "dsi.model-status.v1", "registry_digest": self.digest, "qualification_mapping": MAPPING_DIGEST,
                "version": self.catalogue.version, "at": at, "models": rows}


def open_registry(catalogue: Catalogue, *, places: Mapping[str, str] | None = None, standing: Standing = no_authority) -> Registry:
    """standing: ModelDecisions(service).standing. Without it nothing is admitted and nothing is qualified."""
    return Registry(catalogue, places or {}, standing)


def prompt_matches(m: Model, text: str) -> bool:
    """True when this text is the version that the profile names. A profile without a prompt matches no text."""
    raw = text.encode("utf-8", "surrogatepass")
    return m.prompt is not None and m.prompt["bytes"] == len(raw) and m.prompt["sha256"] == sha256(raw)


