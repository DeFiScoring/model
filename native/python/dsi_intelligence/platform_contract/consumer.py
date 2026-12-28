"""What a platform has to check before it shows a result. A model for the consumer that the product may write one day."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ..core.canonical import digest
from ..core.errors import fail
from ..core.times import utc_ms
from .contract import Json, check_result, digest_of_request

#: How far the clock of the publisher may be ahead.
SKEW_MS = 5000


def accept(output: Any, request: Mapping[str, Any], *, now: float) -> Json:
    """The result, when it answers this request, is whole, and is still current. Otherwise nothing of it may be shown."""
    r = check_result(output)
    if r["request"] != digest_of_request(request):
        fail("drift", "result_for_another_request")
    if any(r[k] != request[k] for k in ("kind", "report", "audience", "network", "revision")):
        fail("drift", "result_does_not_fit_request")
    issued, until, as_of = (utc_ms(r[k]) or 0 for k in ("issued_at", "expires_at", "as_of"))
    if until > as_of + request["max_age_ms"]:
        fail("drift", "result_lives_too_long")
    if issued > now + SKEW_MS:
        fail("drift", "result_from_the_future")
    if now >= until:
        fail("drift", "stale_report")
    return r


def cache_key(request: Mapping[str, Any], *, publisher: str) -> str:
    """publisher: the digest of the program that answers. The audience is part of the request, so two audiences never share an entry."""
    return digest(["dsi.platform-result.v1", publisher, dict(request)])


def _incident(i: Mapping[str, Any]) -> str:
    more = [f", {k} {v}" for k, v in (("cause", i["cause"]), ("providers", " ".join(i["providers"])), ("certainty", i["certainty"])) if v]
    if i["provisional"]:
        more.append(", provisional")
    return f"- {i['subject']} {i['metric']}: {i['category']} from {i['from']} to {i['to']}{''.join(more)} [{i['evidence']}]"


def _place(x: Mapping[str, Any]) -> str:
    return f"{x['repo']}@{x['commit']} {x['path']}:{x['start_line']}-{x['end_line']}" if x["kind"] == "git" else x["source_id"]


def render(r: Mapping[str, Any]) -> str:
    """Plain text of an accepted result. Every line comes from the result, and the limits come first."""
    calculation = r["method"]["calculation"]
    lines = [
        "Development result on synthetic data. No person and no independent evaluator has checked it. It gives no score.",
        f"As of {r['as_of']}. Not current after {r['expires_at']}.", f"Network {r['network']}, source revision {r['revision']}.", ""]
    for s in r["statements"] or ():
        lines += [s["text"].rstrip("\n"), f"[{s['evidence']}]", ""]
    if r["incidents"] is not None:
        lines += [f"Incidents: {len(r['incidents'])}", *map(_incident, r["incidents"]), ""]
    lines += [f"Withheld: {w['count']} {w['what']} ({w['reason']})" for w in r["withheld"]]
    lines += [f"Gap: {g}" for g in r["gaps"]]
    lines += [f"Program {calculation['tool']} {calculation['program_sha256']}", f"Model: {r['method']['model']['state']}", "Evidence:"]
    lines += [f"- {e['id']} {e['kind']}, {e['trust']}: {'; '.join(map(_place, e['locators']))}" for e in r["evidence"]]
    return "\n".join([*lines, *(f"Limit: {x}" for x in r["limitations"])]) + "\n"
