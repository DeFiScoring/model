"""Work through local routes with one task deadline and one aggregate allowance."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from copy import deepcopy
from functools import partial
from math import floor
from typing import Any

from ..core.cancel import Cancelled, CancelToken, guarded
from ..core.errors import fail
from ..core.kit import is_int
from ..core.times import iso, utc_ms
from ..inference.ports import AnyOf, deadline_in, now_ms, value_of
from ..telemetry.economics import finite

Json = dict[str, Any]


class RunBudget:
    """One clock, timer, spend total and step history across lookup, fallback and review."""

    def __init__(self, budget: Mapping[str, int], *, now: Callable[[], float] = now_ms, signal: CancelToken | None = None) -> None:
        sizes = (budget.get("tokens"), budget.get("wall_ms")) if isinstance(budget, Mapping) else (None,)
        if not all(is_int(n, 1) for n in sizes):
            fail("usage", "ladder_budget")
        self.budget, self.now = dict(budget), now
        self.started = now()
        self.deadline = self.started + self.budget["wall_ms"]
        self.timer = deadline_in(self.budget["wall_ms"])
        self.signal = AnyOf(signal, self.timer.signal)
        self.steps: list[Json] = []
        self.tokens = 0
        self.reported_wall = 0.0
        self.latest_approval_at = 0
        self.overrun = False

    def close(self) -> None:
        self.timer.clear()
        self.signal.close()

    def elapsed(self) -> float:
        return max(0, self.now() - self.started)

    def wall_left(self) -> float:
        return min(self.deadline - self.now(), self.budget["wall_ms"] - self.reported_wall)

    def check(self, tokens: int = 0) -> str | None:
        left = self.wall_left()
        if self.overrun or self.tokens > self.budget["tokens"] or left < 0 or self.signal.reason == "timeout":
            return "budget_exceeded"
        if self.signal.cancelled:
            return "cancelled"
        if left < 1 or self.tokens + tokens > self.budget["tokens"]:
            return "budget_exhausted"
        return None

    def end(self, outcome: str, reason: str, output: Any = None, review: str | None = None) -> Json:
        return {
            "schema": "dsi.ladder-result.v1", "outcome": outcome, "reason": reason, "output": output, "review": review,
            "used": {"tokens": self.tokens, "wall_ms": max(self.elapsed(), self.reported_wall)}, "budget": self.budget, "steps": list(self.steps),
        }

    async def step(self, kind: str, decision: Json, allowed: int, work: Callable[[], Any], *, authorize: Callable[[], str | None]) -> Json:
        t0 = self.now()
        boundary_refusal = None
        started = False

        async def execute() -> Any:
            nonlocal boundary_refusal, started
            try:
                boundary_refusal = authorize()
            except Exception:
                boundary_refusal = "dispatch_check_failed"
            if boundary_refusal is not None:
                return {}
            started = True
            return await value_of(work())

        try:
            r = await guarded(execute(), self.signal)
            if not isinstance(r, dict):
                raise TypeError("step result")
        except Cancelled:
            r = {"status": "failed", "reason": self.check() or "cancelled"}
        except Exception:
            r = {"status": "failed", "reason": "step_threw"}
        if boundary_refusal is not None:
            return {"status": "refused", "reason": boundary_refusal}
        tokens = r["tokens"] if is_int(r.get("tokens"), 0) else 0 if kind == "tool" or not started else allowed
        reported = r.get("wall_ms")
        wall = max(self.now() - t0, reported if finite(reported) and reported >= 0 else 0)
        self.tokens += tokens
        self.reported_wall += wall
        self.overrun |= kind != "tool" and tokens > allowed
        self.steps.append({
            "kind": kind, "route": decision["route"], "model_id": decision["model_id"], "status": r.get("status"), "reason": r.get("reason"),
            "tokens": tokens, "wall_ms": wall,
        })
        return r


async def climb(
    *, router: Any, run: Any, task: Json, at: str, budget_bytes: int | Callable[[], int] | None = None, budget: Mapping[str, int], step_tokens: int,
    review_tokens: int = 0, needs_review: bool = False, max_models: int = 2, now: Callable[[], float] = now_ms, signal: CancelToken | None = None,
    account: RunBudget | None = None, approval_time: Callable[[], str] | None = None,
) -> Json:
    """Run each callback only while the whole task can afford it, rechecking live routing eligibility at dispatch."""
    if not is_int(step_tokens, 1) or (needs_review and not is_int(review_tokens, 1)):
        fail("usage", "ladder_budget")
    start_at = utc_ms(at)
    if start_at is None:
        fail("usage", "bad_time")
    c = account or RunBudget(budget, now=now, signal=signal)
    try:
        return await _climb(c, router, run, deepcopy(task), start_at, approval_time, budget_bytes, step_tokens, review_tokens, needs_review, max_models)
    finally:
        if account is None:
            c.close()


async def _climb(
    c: RunBudget, router: Any, run: Any, task: Json, at: int, approval_time: Callable[[], str] | None, budget_bytes: Any,
    step_tokens: int, review_tokens: int, needs_review: bool, max_models: int,
) -> Json:
    tried = list(task.get("exclude", ()))
    attempted = list(task.get("exclude_model_digests", ()))

    def choose(asked: Json) -> Json:
        wall = utc_ms(approval_time()) if approval_time is not None else at
        if wall is None:
            fail("usage", "bad_time")
        c.latest_approval_at = max(c.latest_approval_at, at + floor(c.elapsed()), wall)
        return router.choose(asked, at=iso(c.latest_approval_at), budget_bytes=budget_bytes() if callable(budget_bytes) else budget_bytes)

    def authorized(decision: Json, asked: Json, tokens: int) -> str | None:
        if why := c.check(tokens):
            return why
        exact = {**asked, "model_id": decision["model_id"]} if decision["executor"] == "model" else asked
        fresh = choose(exact)
        identity = ("decision", "route", "executor", "model_id", "model_digest", "family")
        if any(fresh.get(k) != decision.get(k) for k in identity):
            return "dispatch_no_longer_eligible"
        return c.check(tokens)

    def allowance(decision: Json, asked: Json, tokens: int) -> Json:
        return {"tokens": tokens, "wall_ms": c.wall_left(), "remaining_ms": c.wall_left, "signal": c.signal,
                "authorize": lambda: authorized(decision, asked, tokens)}

    def authorize_author(author: Json, asked: Json, reviewer: Json | None, other: Json, reserve: int) -> str | None:
        if why := authorized(author, asked, reserve):
            return why
        if reviewer is not None:
            why = authorized(reviewer, other, reserve)
            return "reviewer_no_longer_eligible" if why == "dispatch_no_longer_eligible" else why
        return None

    if why := c.check():
        return c.end("abstained", why)
    decision = choose(task)
    while decision["decision"] == "route" and decision["executor"] == "tool":
        tool = decision
        asked_tool = {**task, "exclude": list(tried)}
        check_tool = partial(authorized, tool, asked_tool, 0)
        r = await c.step("tool", tool, 0, lambda tool=tool: run.tool(tool, task), authorize=check_tool)
        if why := c.check():
            return c.end("abstained", why)
        if r.get("status") == "refused":
            return c.end("abstained", r.get("reason") or "step_refused")
        if r.get("status") == "answered":
            if why := check_tool():
                return c.end("abstained", why)
            return c.end("answered", "deterministic_tool", r.get("output"))
        if r.get("status") == "abstained" and r.get("final") is True:
            return c.end("abstained", r.get("reason") if r.get("reason") is not None else "tool_abstained")
        tried.append(tool["route"])
        decision = choose({**task, "exclude": tried})

    for _ in range(max_models):
        if decision["decision"] != "route":
            break
        reserve = step_tokens + (review_tokens if needs_review else 0)
        if why := c.check(reserve):
            return c.end("abstained", why)
        author, reviewer = decision, None
        other = {k: v for k, v in task.items() if k not in ("model_id", "exclude")} | {
            "kind": "independent_review", "author_family": author["family"], "author_model_id": author["model_id"],
        }
        if needs_review:
            reviewer = choose(other)
            if reviewer["decision"] != "route" or reviewer["executor"] != "model" or reviewer["model_digest"] == author["model_digest"]:
                return c.end("abstained", "no_independent_reviewer")
        asked = {**task, "exclude": list(tried), "exclude_model_digests": list(attempted)}
        recheck = partial(authorize_author, author, asked, reviewer, other, reserve)
        allowed = allowance(author, asked, step_tokens)
        allowed["authorize"] = recheck
        r = await c.step("model", author, step_tokens, lambda a=author, limits=allowed: run.model(a, task, limits), authorize=recheck)
        if why := c.check():
            return c.end("abstained", why)
        if r.get("status") == "refused":
            return c.end("abstained", r.get("reason") or "step_refused")
        if r.get("status") == "answered":
            if reviewer is None:
                if why := authorized(author, asked, 0):
                    return c.end("abstained", why)
                return c.end("answered", "model", r.get("output"))
            allowed = allowance(reviewer, other, review_tokens)
            standing = partial(authorize_author, author, asked, reviewer, other)
            allowed["authorize"] = partial(standing, review_tokens)
            return await _reviewed(c, run, task, r.get("output"), reviewer, review_tokens, allowed, standing)
        tried.append(author["route"])
        attempted.append(author["model_digest"])
        decision = choose({**task, "exclude": tried, "exclude_model_digests": attempted})
    if why := c.check():
        return c.end("abstained", why)
    last = next((s for s in reversed(c.steps) if s["kind"] == "model"), None)
    return c.end("abstained", f"model_{last['status']}" if last else decision["reason"])


async def _reviewed(
    c: RunBudget, run: Any, task: Json, output: Any, reviewer: Json, review_tokens: int, allowed: Json,
    standing: Callable[[int], str | None],
) -> Json:
    v = await c.step("review", reviewer, review_tokens, lambda: run.review(reviewer, task, output, allowed), authorize=allowed["authorize"])
    if why := c.check():
        return c.end("abstained", why)
    if v.get("status") == "refused":
        return c.end("abstained", v.get("reason") or "step_refused")
    if v.get("status") == "agreed":
        if why := standing(0):
            return c.end("abstained", why)
        return c.end("answered", "model_needs_person", output, "no_objection")
    return c.end("abstained", "reviewer_objected" if v.get("status") == "objected" else "review_failed")
