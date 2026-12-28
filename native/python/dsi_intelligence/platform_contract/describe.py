"""The contract in the forms that an API and an MCP server need. Made from the one schema, so nothing has to be kept in step."""

from __future__ import annotations

from typing import Any

from .contract import COMMAND, PARTS, REFUSALS, SCHEMA

Json = dict[str, Any]


def _with_defs(form: Json) -> Json:
    """A form that stands alone."""
    needed: dict[str, Json] = {}

    def look(v: Any) -> None:
        if isinstance(v, dict):
            name = v.get("$ref", "").rpartition("/")[2]
            if name and name not in needed:
                needed[name] = SCHEMA["$defs"][name]
                look(needed[name])
            for x in v.values():
                look(x)
        elif isinstance(v, list):
            for x in v:
                look(x)

    look(form)
    return {**form, "$defs": dict(sorted(needed.items()))} if needed else form


def mcp_tool() -> Json:
    """The reader of a tool chooses neither the audience nor the schema. The server adds both."""
    request = SCHEMA["$defs"]["request"]
    chosen = [k for k in request["required"] if k not in ("schema", "audience")]
    return {
        "name": "get_protocol_intelligence", "title": "Protocol intelligence",
        "description": "A stored development report on synthetic data: what an exact calculation found, with its evidence. No score, no advice, no model text.",
        "scope": "intelligence:read",
        "inputSchema": _with_defs({
            "type": "object", "additionalProperties": False, "required": chosen, "properties": {k: request["properties"][k] for k in chosen}}),
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
        "outgoing_fields": SCHEMA["$defs"]["result"]["required"],
    }


def describe() -> Json:
    return {
        "schema": "dsi.platform-interface.v1", "status": "proposed_not_deployed", "command": COMMAND, "transport": "dsi.process-request.v1",
        "request": _with_defs(SCHEMA["$defs"]["request"]), "result": _with_defs(SCHEMA["$defs"]["result"]),
        "parts": {k: ["evidence", *v] for k, v in PARTS.items()}, "refusals": dict(REFUSALS), "mcp_tool": mcp_tool(),
    }
