"""One offline specialist consumer bound to an operator account and a signed synthetic scope."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..approvals.worker import read_private
from ..assistant.retrieval import release_id
from ..assistant.sources import exclusion_for, open_knowledge
from ..core.canonical import canonical, digest
from ..core.errors import DsiError
from ..core.kit import has_exactly, is_digest, is_int
from ..core.strict import parse
from ..core.times import utc_ms
from ..knowledge.release.envelope import open_envelope
from . import specialist
from .contract import Json, refuse_as
from .publish import NotAvailable

COMMAND = "platform.specialist.scoped"
REQUEST, RESULT = "dsi.platform-specialist-scoped-request.v1", "dsi.platform-specialist-scoped-result.v1"
OPERATOR, PERMIT = "dsi.platform-specialist-operator.v1", "dsi.platform-specialist-scope.v1"
_ACCOUNT = re.compile(r"[a-z][a-z0-9_-]{0,62}")
_RELEASE = re.compile(r"[1-9][0-9]{0,14}:[0-9a-f]{64}")
_KEYS = ("schema", "account", "release", "notice", "projection")
_KNOWLEDGE = ("dir", "watermark", "keyring", "channel", "audience", "purpose")


def _text(pattern: re.Pattern[str], value: Any) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def check_request(r: Any) -> Json:
    if (not has_exactly(r, _KEYS) or r["schema"] != REQUEST or not _text(_ACCOUNT, r["account"])
            or not _text(_RELEASE, r["release"]) or not is_digest(r["notice"])):
        raise refuse_as("invalid_platform_request")
    specialist.check_request(r["projection"])
    return r


@dataclass(frozen=True)
class Scope:
    approval: str
    expires_at_ms: int

    def result(self, request: Json, projection: Json) -> Json:
        return {
            "schema": RESULT, "request": digest(request),
            **{k: request[k] for k in ("account", "release", "notice")},
            "approval_digest": self.approval, "expires_at_ms": min(self.expires_at_ms, projection["expires_at_ms"]),
            "projection": projection,
        }


def authorize(
    request: Json, *, operator_file: str, cohort: str, exclusion_file: str | None,
    env: Mapping[str, str], clock: Callable[[], int],
) -> Scope:
    """Verify the operator's signed scope and the currently released synthetic state."""
    try:
        operator = parse(read_private(Path(operator_file)))
        return _authorize(request, operator, cohort=cohort, exclusion_file=exclusion_file, env=env, clock=clock)
    except DsiError as error:
        # Keep key, signature and release details on the private operator side.
        raise NotAvailable(error.code) from None


def _authorize(
    request: Json, operator: Any, *, cohort: str, exclusion_file: str | None,
    env: Mapping[str, str], clock: Callable[[], int],
) -> Scope:
    if (not has_exactly(operator, ("schema", "account", "permit", "keyring", "knowledge")) or operator["schema"] != OPERATOR
            or not _text(_ACCOUNT, operator["account"])):
        raise NotAvailable("bad_offline_operator")
    if request["account"] != operator["account"]:
        raise NotAvailable("scope_not_available")

    permit = open_envelope(canonical(operator["permit"]).encode(), keyring=operator["keyring"], type=PERMIT, at=clock())
    p = permit["payload"]
    fields = ("schema", "account", "revision", "release", "notice", "cohort", "reports", "issued_at_ms", "expires_at_ms")
    q = request["projection"]
    if (not has_exactly(p, fields) or p["schema"] != PERMIT or any(p[key] != request[key] for key in ("account", "release", "notice"))
            or p["revision"] != q["revision"] or p["cohort"] != cohort):
        raise NotAvailable("scope_not_available")
    reports = p["reports"]
    if (not isinstance(reports, list) or not 1 <= len(reports) <= 128 or not all(is_digest(report) for report in reports)
            or len(set(reports)) != len(reports) or q["report"] not in reports):
        raise NotAvailable("scope_not_available")
    issued, expires, now = p["issued_at_ms"], p["expires_at_ms"], clock()
    if not is_int(issued, 0) or not is_int(expires, 1) or not issued <= now < expires <= issued + specialist.MAX_AGE_MS:
        raise NotAvailable("scope_expired")

    k = operator["knowledge"]
    if not has_exactly(k, _KNOWLEDGE) or k["channel"] != "synthetic" or k["audience"] != "public" or k["purpose"] != "research":
        raise NotAvailable("release_scope_not_available")
    documents = open_knowledge(k, exclusion_for(exclusion_file, env), clock)
    store = documents["store"]
    view = store.view(use="indexing", purpose=k["purpose"], audience=k["audience"])
    notice = store.notice_state()
    if (release_id(view["release"]) != p["release"] or view["notice"]["sha256"] != p["notice"]
            or notice["sequence"] != view["notice"]["sequence"]):
        raise NotAvailable("release_state_changed")
    release_expiry, notice_expiry = utc_ms(view["release"]["expires_at"]), utc_ms(notice["expires_at"])
    if release_expiry is None or notice_expiry is None or clock() >= min(expires, release_expiry, notice_expiry):
        raise NotAvailable("release_state_expired")
    return Scope(permit["sha256"], min(expires, release_expiry, notice_expiry))
