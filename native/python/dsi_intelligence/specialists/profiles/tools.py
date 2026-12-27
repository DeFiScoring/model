"""The port to deterministic tools, and the check of what comes back.

A task names the methods and their inputs. A model never does. The figures stay the text that the tool has returned: this
module renders them and calculates nothing. rust.py connects the Rust program of #214, and quant_lab/tool.py an experiment.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from ...core.canonical import digest, sha256
from ...core.contracts import assert_contract
from ...core.errors import fail
from ...core.jsre import js
from ...core.kit import has_exactly, is_digest
from ...core.times import iso, utc_ms

Json = dict[str, Any]
#: call(request) -> receipt. "partial", "unknown" and "refused" are answers. A process that fails raises DsiError.
DomainTools = Callable[[Json], Mapping[str, Any]]
REQUEST, RECEIPT = "dsi.specialist-tool-request.v1", "dsi.specialist-tool-receipt.v1"
_REQUEST = ("method", "chain_id", "numeraire", "inputs", "evidence_digests")
_RECEIPT = (
    "schema", "method", "engine", "request_digest", "status", "reason", "output", "units", "notes", "basis", "output_digest", "synthetic", "origin")
_CODE, _WORD = js(r"^[a-z][a-z0-9_]{0,63}$"), js(r"^[^\u0000-\u001f\u007f-\u009f\u2028\u2029]{0,300}$")
MAX_LINES, MAX_CHARS = 200, 12_000
_FIGURES = "\nfigures:\n"


def domain_request(asked: Mapping[str, Any], task: Mapping[str, Any]) -> Json:
    """What the task asks of a tool, with the time, revision, age limit, access class and chains of the task."""
    of_task = {k: task[k] for k in ("as_of", "revision", "max_age_seconds", "classification")}
    return {"schema": REQUEST, **{k: asked[k] for k in _REQUEST}, **of_task, "subject_chains": task["subject"]["chain_ids"]}


def request_problem(asked: Any) -> str | None:
    if not has_exactly(asked, _REQUEST) or not isinstance(asked["method"], str) or not isinstance(asked["inputs"], Mapping):
        return "bad_tool_request"
    if any(asked[k] is not None and not isinstance(asked[k], str) for k in ("chain_id", "numeraire")):
        return "bad_tool_request"
    if not isinstance(asked["evidence_digests"], list) or not all(map(is_digest, asked["evidence_digests"])):
        return "bad_tool_request"
    return "inexact_number" if _inexact(asked["inputs"]) else None


def _inexact(v: Any) -> bool:
    """A float has lost digits already. Exact values travel as text."""
    if isinstance(v, Mapping):
        return any(map(_inexact, v.values()))
    if isinstance(v, list | tuple):
        return any(map(_inexact, v))
    return isinstance(v, float)


def _leaves(v: Any, at: str = "") -> list[tuple[str, str]]:
    if v in ({}, [], ()):
        return [(at, "none")]  # an empty list is a finding, so it must not vanish
    if isinstance(v, Mapping):
        return [x for k in sorted(v) for x in _leaves(v[k], f"{at}.{k}" if at else str(k))]
    if isinstance(v, list | tuple):
        return [x for i, one in enumerate(v) for x in _leaves(one, f"{at}.{i}")]
    text = {None: "not given", True: "true", False: "false"}[v] if v is None or isinstance(v, bool) else str(v)
    return [(at, text)]


def check_receipt(r: Any, request: Json) -> Json:
    """The receipt, when it answers this request and is whole. Anything else ends the run: a damaged result is no gap."""
    if not has_exactly(r, _RECEIPT) or r["schema"] != RECEIPT:
        fail("drift", "tool_receipt_malformed")
    if r["method"] != request["method"] or r["request_digest"] != digest(request):
        fail("drift", "tool_receipt_of_another_request")
    engine = r["engine"]
    if not has_exactly(engine, ("name", "version", "build_digest")) or not is_digest(engine["build_digest"]):
        fail("drift", "tool_engine_unknown")
    if not isinstance(r["synthetic"], bool) or not isinstance(r["units"], Mapping) or r["basis"] not in ("observed", "scenario"):
        fail("drift", "tool_receipt_malformed")
    if not isinstance(r["notes"], list) or not all(isinstance(x, str) and _WORD.search(x) for x in r["notes"]):
        fail("drift", "tool_receipt_malformed")
    if r["origin"] is not None and not isinstance(r["origin"], Mapping):
        fail("drift", "tool_receipt_malformed")
    # Everything but a whole result says why.
    if r["status"] not in ("ok", "partial", "unknown", "refused") or (r["reason"] is None) != (r["status"] == "ok"):
        fail("drift", "tool_receipt_malformed")
    if r["reason"] is not None and (not isinstance(r["reason"], str) or not _CODE.search(r["reason"])):
        fail("drift", "tool_receipt_malformed")
    if r["status"] in ("unknown", "refused"):
        return dict(r) if r["output"] is None else fail("drift", "tool_receipt_malformed")
    if not isinstance(r["output"], Mapping) or not r["output"]:
        fail("drift", "tool_receipt_malformed")
    if _inexact(r["output"]):
        fail("drift", "tool_output_not_exact")
    if r["output_digest"] != digest(r["output"]):
        fail("drift", "tool_output_altered")
    if too_long(r["output"]) or any(not _WORD.search(x) for pair in _leaves(r["output"]) for x in pair):
        fail("drift", "tool_output_not_readable")
    return dict(r)


def too_long(output: Any) -> bool:
    """A result that no model could read as a whole. It is never cut, because a cut one looks whole."""
    leaves = _leaves(output)
    return len(leaves) > MAX_LINES or sum(len(a) + len(b) + 3 for a, b in leaves) > MAX_CHARS


def render_result(r: Mapping[str, Any], request: Mapping[str, Any]) -> str:
    """One line for each value, in a fixed order. A model sees this text and nothing else of the result."""
    kind = f"{'synthetic ' if r['synthetic'] else ''}{'scenario ' if r['basis'] == 'scenario' else ''}result"
    where = f", chain {request['chain_id']}" if request["chain_id"] else ""
    unit = f", in {request['numeraire']}" if request["numeraire"] else ""
    lines = [f"{kind} of {r['method']}, computed for {request['as_of']}{where}{unit}"]
    lines += [f"this result is incomplete: {r['reason']}"] if r["status"] == "partial" else []
    lines += [*r["notes"], _FIGURES.strip("\n")]
    for path, value in _leaves(r["output"]):
        unit = r["units"].get(path)
        lines.append(f"{path}: {value} {unit}" if unit else f"{path}: {value}")
    return "\n".join(lines) + "\n"


def figures_of(text: str) -> str:
    """The first line and the values of a rendered result. A number in a unit or an assumption is no result."""
    return f"{text.partition(chr(10))[0]}\n{text.partition(_FIGURES)[2]}"


def as_evidence(r: Mapping[str, Any], request: Mapping[str, Any], *, classification: str) -> Json:
    """An evidence item for ask(). Its citation names the engine build, the request and the output, so the result can be repeated."""
    text = render_result(r, request)
    name = f"computation.{digest([r['request_digest'], r['output_digest'], r['engine']['build_digest']])[:24]}"
    citation = {
        "schema": "dsi.citation.v1", "kind": "document", "source_id": name, "revision": f"{r['engine']['name']}@{r['engine']['version']}"[:128],
        "object_digest": r["output_digest"], "text_digest": sha256(text), "locator": {"start_char": 0, "end_char": len(text)},
    }
    return {
        "text": text, "proposal": None,
        "evidence": assert_contract("evidence", {
            "schema": "dsi.evidence.v1", "id": f"evidence.{name}", "kind": "computation", "trust": "deterministic", "admission": "admitted",
            "classification": classification, "summary": f"Result of {r['method']}", "content_digest": sha256(text), "citations": [citation],
            "produced_by": {"id": "tool.domain", "role": "financial-mathematician", "kind": "tool"}, "produced_at": iso(utc_ms(request["as_of"]) or 0),
            "parents": [],
        }),
    }


def not_final(r: Mapping[str, Any]) -> bool:
    """Whether a result rests on a block that may still be replaced: its input does, or a replay was read beyond the finalized block.

    A method that names the finality itself, such as `chain.finality`, needs no second hint. Without a receipt of the program nothing is known.
    """
    if any(e.get("block") is not None and e.get("finality") != "final" for e in (r["origin"] or {}).get("evidence", ())):
        return True
    if r["method"] != "chain.replay" or r["output"] is None:
        return False
    tip = (r["output"].get("projection") or {}).get("tip")
    return tip is not None and tip["position"] > r["output"]["finalized"]["position"]


def method_problem(methods: Sequence[str], family: Mapping[str, Any]) -> str | None:
    allowed = [*family["one_tool_of"], *family["optional_tools"]]
    if any(m not in allowed for m in methods):
        return "tool_not_allowed"
    return "required_tool_not_requested" if family["one_tool_of"] and not any(m in family["one_tool_of"] for m in methods) else None
