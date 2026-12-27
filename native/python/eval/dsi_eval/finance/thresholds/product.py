"""The threshold checks on the product's own code at one website commit, and what changed between two commits.

Commit, digests, seal and refusals are here. Running the code is the task of a `Runner`: it gets the folder with the
files of that commit and returns the results of the checks. Without one the answer is `unavailable`. Name only commits
of the website that you trust, because a runner executes them.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from ...core.canonical import CanonicalError, digest, seal
from ...core.errors import DsiError
from ..website import file_digests, refusal, tree
from .scenarios import changed_under_one_version

COMMIT = "fe8ebacdc4711d25e405d65d59e47bca9daf757d"
SCORE = "worker/lib/score.js"
FILES = {
    SCORE: "f16c475f47e4ed96b15d76727d57f292e46e05ce8b2c55457c646400ef817940",
    "worker/lib/concentration.js": "479d4270bc74cef670d9880bf41a9890ef6d825e5757ffe900c4b30f83442d1e",
}
Runner = Callable[[Path], Mapping[str, Any]]


def check_product(repo: Path | None, commit: Any = COMMIT, *, run: Runner | None = None) -> dict[str, Any]:
    if repo is None:
        return {"status": "unavailable", "reason": "no_website_clone"}
    try:
        files = file_digests(repo, commit, list(FILES))
        if run is None:
            return {"status": "unavailable", "reason": "no_runner"}
        with tree(repo, commit) as root:
            try:
                results = dict(run(root))
                sealed = digest(results)
            except (OSError, RuntimeError, ValueError, CanonicalError):
                return {"status": "refused", "reason": "product_did_not_run"}
    except DsiError as e:
        return refusal(e)
    same = {"same_score_code_as_pin": files[SCORE] == FILES[SCORE], "same_code_as_pin": files == FILES}
    return seal({"schema": "dsi.threshold-check/1", "status": "completed", "commit": commit, "files": files, **same, "results": results, "results_digest": sealed})


def compare_commits(repo: Path | None, before: Any, after: Any = COMMIT, *, run: Runner | None = None) -> dict[str, Any]:
    """Did the behaviour of a named model version change between two commits?"""
    a, b = (check_product(repo, c, run=run) for c in (before, after))
    for r in (a, b):
        if r["status"] != "completed":
            return {"status": r["status"], "reason": r["reason"]}
    changed = changed_under_one_version(a["results"]["scenarios"], b["results"]["scenarios"])
    status = "changed_under_one_version" if changed else "no_change_shown"
    return seal(
        {"schema": "dsi.version-behaviour/1", "status": status, "before": before, "after": after, "changed": changed, "results": [a["results_digest"], b["results_digest"]]}
    )
