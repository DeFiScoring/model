"""What the engineering application may ask of a local model: an explanation with checked claims, or edits as text.

It is read-only. It returns data, holds no path that can be written, and offers no tools to the model. The caller puts edits
through its own scheduler, sandbox, tests and reviews, as it does for edits from any other author.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from ..core.canonical import digest
from ..core.contracts import assert_contract
from ..core.errors import fail
from ..core.kit import decision_from, is_int
from ..core.times import iso, utc_ms
from .ask import Infer
from .specialists import Metered, answer_as, propose_edits

Json = dict[str, Any]


def port_subject(*, model_id: str, model_digest: str, limits: Mapping[str, int]) -> str:
    """What a person approves: this model file, these limits, reading only. Any other value needs another approval."""
    return digest({
        "schema": "dsi.read-only-inference.v1", "model_id": model_id, "model_digest": model_digest, "limits": limits, "writes": False, "tools": False,
        "hosted": False,
    })


class ReadOnlyPort:
    """See create_read_only_port()."""

    qualified = False

    def __init__(self, *, backend: Any, limits: Mapping[str, int], approval: Any, authenticate: Any, clock: Callable[[], float]) -> None:
        self.synthetic, self.model_digest = backend.synthetic, backend.model_digest
        self._backend, self._approval, self._authenticate, self._clock = backend, approval, authenticate, clock
        self._limits = {"calls": limits["calls"], "tokens": limits["tokens"]}
        self._subject = port_subject(model_id=backend.model_id, model_digest=backend.model_digest, limits=self._limits)
        self._calls = self._tokens = 0
        self._check_approval()

    def _check_approval(self) -> None:
        now = self._clock()
        context = {"purpose": "read-only-inference", "subject": self._subject, "at": iso(now)}
        try:
            d = assert_contract("decision", decision_from(self._authenticate, self._approval, context))
        except Exception:
            # Whatever the check of a signature raises, there is no approval.
            fail("refused", "approval_not_valid")
        of_person = d["kind"] == "human-approval" and d["outcome"] == "allow" and d["decided_by"]["kind"] == "human"
        start, end = utc_ms(d["decided_at"]), utc_ms(d["expires_at"])
        if not of_person or d["subject"]["digest"] != self._subject or start is None or end is None or not start <= now < end:
            fail("refused", "approval_not_valid")

    async def _guarded(self, work: Callable[[Infer], Awaitable[Json]]) -> Json:
        """The approval is checked before every call, so an expired or revoked one stops the next call."""
        self._check_approval()
        if self._calls >= self._limits["calls"] or self._tokens >= self._limits["tokens"]:
            fail("refused", "port_limit_reached")
        self._calls += 1
        left = self._limits["tokens"] - self._tokens
        m = Metered(self._backend.infer, tokens=left)
        try:
            return await work(m.infer)
        finally:
            if m.calls:
                self._tokens += left if m.tokens is None else m.tokens

    async def explain(
        self, query: Mapping[str, Any], *, source: Any, ctx: Mapping[str, Any], specialist: str = "repository-analyst",
        literal_needs_reader: bool | None = None,
    ) -> Json:
        return await self._guarded(
            lambda infer: answer_as(specialist, query, source=source, infer=infer, ctx=ctx, literal_needs_reader=literal_needs_reader))

    async def propose_edits(self, request: Mapping[str, Any], *, classification: str = "restricted") -> Json:
        """Returns {status, reason, changes: {path: text}}. The caller takes changes as it takes them from any writer."""
        return await self._guarded(lambda infer: propose_edits(request, infer=infer, classification=classification))

    def used(self) -> Json:
        return {"calls": self._calls, "tokens": self._tokens, "limits": dict(self._limits)}


def create_read_only_port(*, backend: Any, limits: Mapping[str, int], approval: Any, authenticate: Any, clock: Callable[[], float]) -> ReadOnlyPort:
    """backend: from create_backend(). limits: {calls, tokens}, for the whole life of the port. clock() gives milliseconds.

    approval: a signed envelope of a Decision of kind "human-approval" for port_subject(). authenticate checks it, as for research.
    """
    if backend is None:
        fail("refused", "no_model_is_qualified")
    if not callable(authenticate):
        fail("refused", "approval_not_authenticated")
    if not isinstance(limits, Mapping) or not is_int(limits.get("calls"), 1) or not is_int(limits.get("tokens"), 1):
        fail("usage", "port_limits")
    return ReadOnlyPort(backend=backend, limits=limits, approval=approval, authenticate=authenticate, clock=clock)
