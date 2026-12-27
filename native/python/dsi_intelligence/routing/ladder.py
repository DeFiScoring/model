"""Works through the routes for one task under one budget:

    deterministic tool -> cheapest qualified model -> next qualified model -> independent review -> or abstain

Each step needs a route from the router and enough budget left. The whole ladder shares the budget of one task, so more
steps never mean more spending. No step here can reach a hosted model.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..core.errors import fail
from ..core.kit import is_int
from ..inference.ports import now_ms, value_of
from ..telemetry.economics import finite


class _Climb:
    """The steps that were taken and what they used."""

    def __init__(self, budget: dict[str, Any], now: Callable[[], float]) -> None:
        self.budget, self._now = budget, now
        self.steps: list[dict[str, Any]] = []
        self.tokens = 0
        self.wall_ms: float = 0

    def tokens_left(self) -> int:
        return self.budget["tokens"] - self.tokens

    def wall_left(self) -> float:
        return max(0, self.budget["wall_ms"] - self.wall_ms)

    def over(self) -> bool:
        return self.tokens > self.budget["tokens"] or self.wall_ms > self.budget["wall_ms"]

    def end(self, outcome: str, reason: str, output: Any = None, review: str | None = None) -> dict[str, Any]:
        return {
            "schema": "dsi.ladder-result.v1", "outcome": outcome, "reason": reason, "output": output, "review": review,
            "used": {"tokens": self.tokens, "wall_ms": self.wall_ms}, "budget": self.budget, "steps": self.steps,
        }

    async def step(self, kind: str, decision: dict[str, Any], allowed: int, work: Callable[[], Any]) -> dict[str, Any]:
        """A missing count is charged at what the step was allowed, never as nothing."""
        t0 = self._now()
        try:
            r = await value_of(work())
            if not isinstance(r, dict):
                raise TypeError("step result")
        except Exception:
            r = {"status": "failed", "reason": "step_threw"}
        tokens = r["tokens"] if is_int(r.get("tokens"), 0) else 0 if kind == "tool" else allowed
        wall_ms = r["wall_ms"] if finite(r.get("wall_ms")) and r["wall_ms"] >= 0 else self._now() - t0
        self.tokens += tokens
        self.wall_ms += wall_ms
        self.steps.append({
            "kind": kind, "route": decision["route"], "model_id": decision["model_id"], "status": r.get("status"), "reason": r.get("reason"),
            "tokens": tokens, "wall_ms": wall_ms,
        })
        return r


async def climb(
    *, router: Any, run: Any, task: dict[str, Any], at: str, budget_bytes: int | None = None, budget: dict[str, int], step_tokens: int,
    review_tokens: int = 0, needs_review: bool = False, max_models: int = 2, now: Callable[[], float] = now_ms,
) -> dict[str, Any]:
    """run.tool(decision, task) and run.model(decision, task, {tokens, wall_ms}) -> {status, output?, tokens, wall_ms, reason?}

    status: "answered", "abstained" or "failed". A tool may omit tokens.
    run.review(decision, task, output, {tokens, wall_ms}) -> {status: "agreed", "objected" or "unsure", tokens, wall_ms}
    budget: {tokens, wall_ms}. step_tokens is what a model step may need at most. review_tokens is kept back when a review is
    required.
    """
    sizes = (budget.get("tokens"), budget.get("wall_ms")) if isinstance(budget, dict) else (None,)
    if not all(is_int(n, 1) for n in (*sizes, step_tokens)) or (needs_review and not is_int(review_tokens, 1)):
        fail("usage", "ladder_budget")
    c, tried = _Climb(budget, now), []

    def choose(**changes: Any) -> dict[str, Any]:
        return router.choose({**task, **changes}, at=at, budget_bytes=budget_bytes)

    decision = choose()
    while decision["decision"] == "route" and decision["executor"] == "tool":
        tool = decision
        r = await c.step("tool", tool, 0, lambda tool=tool: run.tool(tool, task))
        if c.over():
            return c.end("abstained", "budget_exceeded")
        if r.get("status") == "answered":
            return c.end("answered", "deterministic_tool", r.get("output"))
        tried.append(tool["route"])
        # "Not found" is the answer of the tool. Only a tool that does not cover the question hands it on.
        if r.get("status") == "abstained" and r.get("final") is True:
            return c.end("abstained", "tool_abstained" if r.get("reason") is None else r["reason"])
        decision = choose(exclude=list(tried))

    for _ in range(max_models):
        if decision["decision"] != "route":
            break
        if c.tokens_left() - (review_tokens if needs_review else 0) < step_tokens or c.wall_left() < 1:
            return c.end("abstained", "budget_exhausted")
        author, reviewer = decision, None
        if needs_review:
            # Without an independent reviewer the answer could not be used, so the model is not run at all.
            other = {k: v for k, v in task.items() if k != "model_id"} | {"kind": "independent_review", "author_family": author["family"]}
            reviewer = router.choose(other, at=at, budget_bytes=budget_bytes)
            if reviewer["decision"] != "route":
                return c.end("abstained", "no_independent_reviewer")
        r = await c.step("model", author, step_tokens, lambda a=author: run.model(a, task, {"tokens": step_tokens, "wall_ms": c.wall_left()}))
        if c.over():
            return c.end("abstained", "budget_exceeded")
        if r.get("status") == "answered":
            return await _reviewed(c, run, task, r.get("output"), reviewer, review_tokens) if reviewer else c.end("answered", "model", r.get("output"))
        tried.append(author["route"])
        decision = choose(exclude=list(tried))
    last = next((s for s in reversed(c.steps) if s["kind"] == "model"), None)
    return c.end("abstained", f"model_{last['status']}" if last else decision["reason"])


async def _reviewed(c: _Climb, run: Any, task: dict[str, Any], output: Any, reviewer: dict[str, Any], review_tokens: int) -> dict[str, Any]:
    v = await c.step("review", reviewer, review_tokens, lambda: run.review(reviewer, task, output, {"tokens": review_tokens, "wall_ms": c.wall_left()}))
    if c.over():
        return c.end("abstained", "budget_exceeded")
    # A second model that agrees is no proof. The answer stays open for a person either way.
    if v.get("status") == "agreed":
        return c.end("answered", "model_needs_person", output, "no_objection")
    return c.end("abstained", "reviewer_objected" if v.get("status") == "objected" else "review_failed")
