"""One signed research-use rehearsal through the Rust authority."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ..approvals.adapters import request_of
from ..approvals.operation import Visit, run
from ..approvals.service import AuthorityService, Json
from ..core.canonical import digest
from ..core.errors import refuse
from ..core.kit import has_exactly, is_digest, is_int
from ..core.times import utc_ms
from .build import HISTORICAL_SCHEMA, check_dataset
from .use import require_recheck, use_subject

OPERATION = "dataset_use"
PURPOSE = "dataset_research"
_CONTEXT = ("actor", "task_id", "issue", "purpose", "repo", "revision")
_RELEASE = ("channel", "generation", "manifest_sha256")


class DatasetDecisions:
    """The operator supplies the authority, request context and exact end of the use window."""

    def __init__(self, service: AuthorityService, *, context: Mapping[str, Any], expires_at: str) -> None:
        if not has_exactly(context, _CONTEXT) or context["purpose"] != PURPOSE:
            refuse("dataset_use_context_malformed")
        if utc_ms(expires_at) is None:
            refuse("dataset_use_expiry_malformed")
        self._service, self._context, self._expires_at = service, dict(context), expires_at

    def _subject(self, manifest: Any, notice: Any, built_by: str) -> Json:
        m = check_dataset(manifest)
        if m["purpose"] != "research" or m["grant_purpose"] != "research":
            refuse("dataset_use_purpose_denied")
        release = m["release"]
        if not has_exactly(release, _RELEASE) or not is_int(release["generation"], 1) or not is_digest(release["manifest_sha256"]):
            refuse("dataset_use_release_required")
        if release["channel"] != "synthetic":
            refuse("test_authority_only")
        if m["schema"] == HISTORICAL_SCHEMA:
            refuse("historical_release_unverified")
        if not has_exactly(notice, ("sequence", "sha256")) or not is_int(notice["sequence"], 1) or not is_digest(notice["sha256"]):
            refuse("dataset_use_notice_required")
        return {**use_subject(m), "schema": "dsi.dataset-use-subject.v2", "synthetic": True, "builder": built_by, "release": dict(release),
                "notice": dict(notice), "expires_at": self._expires_at, "context_digest": digest(self._context)}

    def request_for(self, manifest: Any, *, notice: Any, built_by: str) -> Json:
        """The human signs this request for the exact release and notice verified by the consumer."""
        return self._request(self._subject(manifest, notice, built_by), built_by)

    def _request(self, subject: Json, built_by: str) -> Json:
        return request_of(OPERATION, "datasets", self._context, subject, [built_by])

    def _check_time(self, at: str, rights_expire_at: str) -> None:
        now, end, rights = utc_ms(at), utc_ms(self._expires_at), utc_ms(rights_expire_at)
        if now is None or end is None or now >= end:
            refuse("dataset_use_expired")
        if rights is None or end > rights:
            refuse("dataset_use_outlives_rights")

    def _require_standing(self, request: Json) -> None:
        if reason := self._service.standing(request):
            refuse(reason)

    def record(self, manifest: Any, recheck: Any, envelope: Any, *, at: str, rights_expire_at: str, notice: Any, built_by: str) -> Json:
        """Consume once. The result is a test permit for aggregate evidence only."""
        subject = self._subject(manifest, notice, built_by)
        require_recheck(recheck, subject["manifest_digest"], at)
        self._check_time(at, rights_expire_at)
        request = self._request(subject, built_by)

        def perform(visit: Visit) -> Json:
            decision = visit.authenticate(envelope, subject)
            if decision["kind"] != "human-approval":
                refuse("wrong_decision_kind")
            if decision["expires_at"] != self._expires_at:
                refuse("dataset_use_expiry_changed")
            return {"decision_digest": digest(decision)}

        out = run(self._service, request, envelope, perform=perform, probe=lambda _: "not_done")
        if out["status"] != "done":
            replay = out["status"] in ("already_done", "in_progress")
            refuse(out["code"] or ("dataset_use_already_consumed" if replay else "authority_outcome_unknown"))
        self._require_standing(request)
        return {"schema": "dsi.dataset-test-permit.v1", "synthetic": True, "subject": subject, "op_key": out["op_key"],
                "expires_at": self._expires_at, **out["result"]}

    def require_current(self, manifest: Any, *, at: str, rights_expire_at: str, notice: Any, built_by: str) -> None:
        """Rebuild the subject from current facts and ask the durable ledger. A permit file is never accepted as authority."""
        self._check_time(at, rights_expire_at)
        self._require_standing(self.request_for(manifest, notice=notice, built_by=built_by))
