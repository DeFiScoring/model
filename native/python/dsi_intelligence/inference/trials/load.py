"""The fixed prompts, one load of them through a gateway, and what came out in numbers."""

from __future__ import annotations

import asyncio
import json
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from ...core.cancel import CancelToken
from ...core.canonical import digest, sha256
from ...telemetry.economics import finite, percentile, rounded
from ..ports import AnyOf, now_ms
from ..providers.scripted import ScriptedProvider, create_scripted_provider

Json = dict[str, Any]
PROMPTS: Json = json.loads(Path(__file__).with_name("prompts.v1.json").read_text("utf-8"))
PROMPTS_DIGEST = digest(PROMPTS)
CASES: list[Json] = PROMPTS["cases"]
LONG: Json = PROMPTS["long"]


def messages(case: Json, system: str | None) -> list[Json]:
    return [*([{"role": "system", "content": system}] if system is not None else []), {"role": "user", "content": case["text"]}]


def control_provider(serving: Json, *, latency_ms: float = 0) -> ScriptedProvider:
    """Knows every right answer. So it measures the path around a model, and no model."""
    answers = {c["text"]: json.dumps(c["expected"]) for c in CASES}
    return create_scripted_provider(
        id="control", model={"id": "control", **{k: serving[k] for k in ("context_tokens", "max_output_tokens")}},
        respond=lambda call: answers.get(call["messages"][-1]["content"], "one"), latency_ms=latency_ms,
    )


class Client:
    """Sends requests of one arm. Every request has its own attempt number, because the authority and the meter count each one once."""

    def __init__(
        self, gateway: Any, task: Json, *, model_id: str, system: str | None, most: int, request_ms: int, on_failure: Callable[[Json], object],
    ) -> None:
        self._gateway, self._system, self._most, self._request_ms, self._on_failure = gateway, system, most, request_ms, on_failure
        self._task = {**task, "kind": "model_trial", "risk": "low", "classification": "public", "model_id": model_id}
        self._attempt = 0

    async def ask(self, case: Json, stop: CancelToken, on_text: Callable[[str], object] | None = None) -> Json:
        task, self._attempt = {**self._task, "attempt": self._attempt}, self._attempt + 1
        request = {
            "messages": messages(case, self._system), "max_output_tokens": min(case["max_output_tokens"], self._most), "timeout_ms": self._request_ms,
            "temperature": 0, "seed": 1, **({"schema": case["schema"]} if "schema" in case else {}),
        }
        t0 = now_ms()
        r = await self._gateway.submit(task, request, signal=stop, on_text=on_text)
        total, code = now_ms() - t0, None if r["ok"] else r["error"]["code"]
        if code is not None:
            self._on_failure(r["error"])
        timing = r.get("timing", {})
        return {
            "case": case["id"], "code": code, "total_ms": total, "queue_ms": timing.get("queue_ms"), "ttft_ms": timing.get("ttft_ms"),
            "decode_ms": timing.get("decode_ms"), "tokens_out": r.get("tokens_out"), "output": sha256(r["text"]) if r["ok"] else None,
            "right": r["ok"] and digest(r.get("json")) == digest(case.get("expected")),
        }

    async def load(self, at_once: int, repeats: int, stop: CancelToken) -> Json:
        """The same requests in the same order for every arm. at_once callers take the next one as soon as theirs has ended."""
        work, rows = iter([c for _ in range(repeats) for c in CASES]), []

        async def caller() -> None:
            for case in work:
                if stop.cancelled:
                    return
                rows.append(await self.ask(case, stop))

        t0 = now_ms()
        await asyncio.gather(*(caller() for _ in range(at_once)))
        return {"at_once": at_once, "wanted": repeats * len(CASES), **summary(rows, now_ms() - t0)}

    async def cancelled(self, stop: CancelToken, wait_ms: float) -> Json:
        """Stops one long answer after its first text, or after wait_ms. backend_free_ms: until the gateway saw its backend stop."""
        own, began, stopped = CancelToken(), asyncio.Event(), []
        either = AnyOf(own, stop)

        async def cancel() -> None:
            try:
                await asyncio.wait_for(began.wait(), wait_ms / 1000)
            except TimeoutError:
                pass
            stopped.append(now_ms())
            own.cancel()

        timer = asyncio.ensure_future(cancel())
        try:
            row = await self.ask(LONG, either, lambda _: began.set())
            answered = now_ms()
            await self._gateway.idle()
            at = stopped[0] if stopped else None
        finally:
            timer.cancel()
            either.close()
        return {
            "code": row["code"], "answered_ms": None if at is None else _ms(max(0.0, answered - at)),
            "backend_free_ms": None if at is None else _ms(max(0.0, now_ms() - at)),
        }


def _ms(v: float | None) -> float | None:
    return round(v, 2) if finite(v) else None


def _spread(rows: Sequence[Json], name: str) -> Json:
    known = [r[name] for r in rows if finite(r[name])]
    return {"n": len(known), "p50": _ms(percentile(known, 50)), "p95": _ms(percentile(known, 95))}


def summary(rows: Sequence[Json], ms: float) -> Json:
    good = [r for r in rows if r["code"] is None]
    outputs: dict[str, set[str]] = {}
    for r in good:
        outputs.setdefault(r["case"], set()).add(r["output"])
    counts = Counter(r["code"] or "ok" for r in rows)
    return {
        "requests": len(rows), "results": dict(sorted(counts.items())), "wall_ms": rounded(ms),
        **{k: _spread(good, k) for k in ("total_ms", "queue_ms", "ttft_ms", "decode_ms")},
        "requests_per_second": round(len(good) / ms * 1000, 3) if ms > 0 else None,
        "output_tokens_per_second": round(sum(r["tokens_out"] for r in good) / ms * 1000, 3) if ms > 0 else None,
        # Every case asks for JSON of one form. A request that failed is no valid answer.
        "structured": {"asked": len(rows), "valid": len(good), "right": sum(r["right"] for r in rows)},
        "cases": len(outputs), "cases_with_one_answer": sum(len(v) == 1 for v in outputs.values()),
    }
