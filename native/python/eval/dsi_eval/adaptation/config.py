"""The written-down configuration of one possible experiment: a small classifier, LoRA or QLoRA.

It is checked and its size is calculated. No function starts anything, and `training_authorized` can only be false.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..core.canonical import CanonicalError, digest, is_digest, loads, seal
from ..core.exact import exact, fixed
from ..protocol.values import among, exactly, get, is_count, is_list, is_number, text

Json = dict[str, Any]
SCHEMA = "dsi.adaptation-experiment/1"
METHODS = ("classifier", "lora", "qlora")
FIELDS = ("schema", "id", "method", "proposal", "base", "settings", "data", "budget", "stop_rules", "speed", "training_authorized")
#: An experiment has to stop when one of these happens. A configuration that leaves one out is refused.
STOP_RULES = (
    "budget_reached", "loss_not_finite", "validation_not_better", "mandatory_case_lost", "guarded_kind_lost", "sealed_data_touched", "right_withdrawn", "authorization_ended",
)  # fmt: skip
_SETTINGS = {
    "classifier": ("features", "classes", "epochs", "batch_size", "learning_rate", "patience", "seed"),
    "lora": ("rank", "alpha", "dropout", "epochs", "batch_size", "max_tokens", "learning_rate", "patience", "seed"),
}
_SETTINGS["qlora"] = _SETTINGS["lora"]
_BASE = ("weights", "parameters", "bits", "layers", "modules")
_BUDGET = ("max_hours", "max_memory_bytes", "max_cost_usd")
#: One trained number with its gradient and the two moments of Adam, in 32 bits each.
_BYTES_PER_TRAINED = 16


def _positive(value: Any) -> bool:
    return is_number(value) and 0 < value < float("inf")


def _settings_problems(method: str, s: Any) -> list[str]:
    if not exactly(s, _SETTINGS[method]):
        return ["settings_fields"]
    whole = [k for k in _SETTINGS[method] if k not in ("alpha", "dropout", "learning_rate", "seed")]
    found = [f"setting:{k}" for k in whole if not is_count(s[k], 1)]
    found += [] if _positive(s["learning_rate"]) and s["learning_rate"] < 1 else ["setting:learning_rate"]
    found += [] if is_count(s["seed"]) else ["setting:seed"]
    if method == "classifier":
        return found + ([] if is_count(s["classes"], 2) else ["setting:classes"])
    found += [] if _positive(s["alpha"]) else ["setting:alpha"]
    return found + ([] if is_number(s["dropout"]) and 0 <= s["dropout"] < 1 else ["setting:dropout"])


def _base_problems(method: str, b: Any) -> list[str]:
    if not exactly(b, _BASE):
        return ["base_fields"]
    found = [] if is_digest(b["weights"]) else ["base_not_pinned"]
    if not is_count(b["parameters"], 1) or not is_count(b["bits"], 1):
        return [*found, "base_size_unknown"]
    if method == "qlora" and b["bits"] > 8:
        found.append("base_not_quantized")
    if method != "classifier" and not (is_count(b["layers"], 1) and is_list(b["modules"]) and b["modules"] and all(_module(m) for m in b["modules"])):
        found.append("modules_unknown")
    return found


def _module(m: Any) -> bool:
    return exactly(m, ("name", "in", "out")) and text(m["name"]) and is_count(m["in"], 1) and is_count(m["out"], 1)


def _data_problems(d: Any) -> list[str]:
    """Whole families go to one side. The sealed set appears only as a digest and a holder."""
    if not exactly(d, ("records_digest", "examples", "train_families", "validation_families", "sealed")):
        return ["data_fields"]
    train, validation = d["train_families"], d["validation_families"]
    if not is_digest(d["records_digest"]) or not is_count(d["examples"], 1):
        return ["data_not_pinned"]
    if not all(is_list(x) and x and all(map(text, x)) and len(set(x)) == len(x) for x in (train, validation)):
        return ["families_unknown"]
    found = ["family_in_both_parts"] if set(train) & set(validation) else []
    if not exactly(d["sealed"], ("digest", "held_by")) or not is_digest(d["sealed"]["digest"]) or not text(d["sealed"]["held_by"]):
        found.append("sealed_set_unknown")
    return found


def _budget_problems(b: Any) -> list[str]:
    ok = exactly(b, _BUDGET) and _positive(b["max_hours"]) and is_count(b["max_memory_bytes"], 1) and is_number(b["max_cost_usd"]) and b["max_cost_usd"] >= 0
    return [] if ok else ["budget_undeclared"]


def estimate(c: Json) -> Json:
    """Exact counts from the configuration. Hours stay unknown until somebody has measured the speed on the machine."""
    s, b = c["settings"], c["base"]
    if c["method"] == "classifier":
        trained, work = (s["features"] + 1) * s["classes"], c["data"]["examples"] * s["epochs"]
    else:
        trained = b["layers"] * sum(s["rank"] * (m["in"] + m["out"]) for m in b["modules"])
        work = c["data"]["examples"] * s["epochs"] * s["max_tokens"]
    speed = get(c, "speed", "units_per_second")
    hours = float(fixed(exact(work) / exact(str(speed)) / 3600, 3)) if is_count(speed, 1) and is_digest(get(c, "speed", "receipt")) else None
    # Activations and the runtime come on top, so this can only rule a machine out.
    memory = -(-b["parameters"] * b["bits"] // 8) + trained * _BYTES_PER_TRAINED
    return {"trained_parameters": trained, "work_units": work, "hours": hours, "memory_bytes_at_least": memory}


def config_problems(c: Any) -> list[str]:
    if not exactly(c, FIELDS) or c["schema"] != SCHEMA or not text(c["id"]):
        return ["config_fields"]
    if c["training_authorized"] is not False:  # permission is a decision of a person, and never a field
        return ["config_authorizes_itself"]
    if not among(c["method"], METHODS):
        return ["method_unknown"]
    found = [] if is_digest(c["proposal"]) else ["proposal_missing"]
    found += _base_problems(c["method"], c["base"]) + _settings_problems(c["method"], c["settings"]) + _data_problems(c["data"]) + _budget_problems(c["budget"])
    rules = c["stop_rules"]
    found += [f"stop_rule_missing:{r}" for r in STOP_RULES if not is_list(rules) or r not in rules]
    if found:
        return found
    size = estimate(c)
    if size["hours"] is None:
        found.append("compute_cost_unknown")
    elif size["hours"] > c["budget"]["max_hours"]:
        found.append("over_budget:max_hours")
    if size["memory_bytes_at_least"] > c["budget"]["max_memory_bytes"]:
        found.append("over_budget:max_memory_bytes")
    return found


def preflight(c: Any) -> Json:
    """The dry run of a configuration. It reads no data and opens no model."""
    try:
        name, problems = digest(c), config_problems(c)
    except (CanonicalError, TypeError):  # an infinite number has no exact form
        name, problems = None, ["config_not_exact"]
    sized = not problems or all(p == "compute_cost_unknown" or p.startswith("over_budget") for p in problems)
    return seal(
        {
            "schema": "dsi.adaptation-preflight/1",
            "id": get(c, "id"),
            "config_digest": name,
            "status": "blocked" if problems else "complete",
            "problems": problems,
            "estimate": estimate(c) if sized else None,
            "training_performed": False,
            "training_authorized": False,
        }
    )


def drafts() -> list[Json]:
    """The committed drafts. What nobody has chosen or measured is null, so each of them is blocked."""
    found: list[Json] = loads(Path(__file__).with_name("experiments.v1.json").read_bytes())["experiments"]
    return found
