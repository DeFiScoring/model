"""Bound the process boundary for the benchmark commands."""

from __future__ import annotations

import hashlib
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from uuid import uuid4

from ..core.canonical import digest, is_digest, loads, seal, sealed
from ..core.errors import fail
from ..protocol.values import equal, exactly, is_count, is_number
from ..runner.process import ProcessFailure, call_json

PROTOCOL = "dsi.benchmark-process.v1"
WORKER = Path(__file__).resolve().parents[2] / "adapters" / "benchmark_runtime.py"
ACTIONS = ("runtime", "reliability", "rates", "specialists", "trial", "mixed")
MIXED_MODEL = digest({"model": "bench-control", "reply": "stand-in"})
MIXED_IDENTITY = ("host_fingerprint", "visible_cpus", "cpu_quota_millicores", "memory_ceiling_bytes", "model_digest", "quantization", "fixture_policy_sha256")


def mixed_registration(config: dict[str, Any]) -> dict[str, Any]:
    """The host and scripted fixture declared by the pinned worker before a sweep starts."""
    identity = config.get("mixed_identity")
    if (
        not isinstance(identity, dict)
        or not exactly(identity, MIXED_IDENTITY)
        or not is_digest(identity["host_fingerprint"])
        or not is_digest(identity["fixture_policy_sha256"])
        or identity["model_digest"] != MIXED_MODEL
        or identity["quantization"] is not None
        or any(identity[k] is not None and not is_count(identity[k], 1) for k in ("visible_cpus", "cpu_quota_millicores", "memory_ceiling_bytes"))
    ):
        fail("usage", "missing_mixed_registration")
    return dict(identity)


def same_mixed_identity(identity: Any, registered: dict[str, Any]) -> bool:
    return isinstance(identity, dict) and exactly(identity, MIXED_IDENTITY) and all(equal(identity[k], registered[k]) for k in MIXED_IDENTITY)


def _sha(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


class NativeBench:
    """An explicitly named installed Python and the checked-in worker. No evaluator import in the worker."""

    def __init__(self, config: dict[str, Any]) -> None:
        executable = config.get("executable")
        pins = ("executable_sha256", "runtime_sha256", "worker_sha256")
        if (
            config.get("schema") != PROTOCOL
            or not isinstance(executable, str)
            or not Path(executable).is_absolute()
            or not all(is_digest(config.get(k)) for k in pins)
            or not is_count(config.get("timeout_ms"), 20)
            or config["timeout_ms"] > 120_000
        ):
            fail("usage", "bad_benchmark_process_spec")
        self.config = dict(config)
        self.command = [executable, "-I", str(WORKER)]

    def _checked_command(self) -> None:
        try:
            if _sha(Path(self.command[0])) != self.config["executable_sha256"] or _sha(WORKER) != self.config["worker_sha256"]:
                fail("drift", "benchmark_binary_changed")
        except OSError:
            fail("unavailable", "benchmark_process_unavailable")

    def call(self, action: str, spec: dict[str, Any]) -> dict[str, Any]:
        if action not in ACTIONS:
            fail("usage", "benchmark_action")
        self._checked_command()
        request = {"schema": PROTOCOL, "request_id": uuid4().hex, "action": action, "work": spec, "runtime_sha256": self.config["runtime_sha256"]}
        started = time.monotonic_ns()
        try:
            with TemporaryDirectory(prefix="dsi-benchmark-worker-") as scratch:
                reply = call_json(self.command, request, timeout_s=self.config["timeout_ms"] / 1000, env={"TMPDIR": scratch})
        except ProcessFailure as e:
            fail("unavailable" if e.code == "tool_unavailable" else "failed", f"benchmark_{e.code}")
        except OSError:
            fail("unavailable", "benchmark_scratch_unavailable")
        elapsed_ms = (time.monotonic_ns() - started) / 1_000_000
        self._checked_command()
        if (
            not sealed(reply)
            or reply.get("schema") != PROTOCOL
            or reply.get("request_digest") != digest(request)
            or reply.get("request_id") != request["request_id"]
            or reply.get("runtime_sha256") != self.config["runtime_sha256"]
            or reply.get("worker_sha256") != self.config["worker_sha256"]
            or reply.get("action") != action
        ):
            fail("drift", "benchmark_reply_binding")
        if reply.get("source") not in ("scripted", "trial_receipt") or (reply["source"] == "trial_receipt") != (action == "trial"):
            fail("refused", "benchmark_source_type")
        wall = reply.get("wall_ms")
        peak = reply.get("process_peak_bytes")
        cpu, visible, identify = reply.get("cpu_ms"), reply.get("visible_cpus"), reply.get("identify_ms")
        if (
            not is_number(wall)
            or not 0 <= wall <= elapsed_ms
            or (peak is not None and not is_count(peak, 1))
            or (visible is not None and not is_count(visible, 1))
            or (cpu is not None and (not is_number(cpu) or cpu < 0 or (visible is not None and cpu > visible * (wall + 1))))
            or (identify is not None and (not is_number(identify) or identify < 0 or identify + wall > elapsed_ms))
            or reply.get("gpu_peak_bytes") is not None
        ):
            fail("failed", "impossible_process_measurement")
        result = reply.get("result")
        if not isinstance(result, dict):
            fail("failed", "benchmark_result_structure")
        if action == "trial":
            if result.get("receipt_digest") != digest(spec["receipt"]) or result.get("receipt_result") != spec["receipt"].get("result"):
                fail("drift", "trial_receipt_binding")
        elif action == "mixed":
            registered = mixed_registration(self.config)
            if (
                not same_mixed_identity(result.get("mixed_identity"), registered)
                or not equal(visible, registered["visible_cpus"])
                or not equal(result.get("parallel"), spec.get("parallel"))
                or not equal(result.get("context_tokens"), spec.get("context_tokens"))
                or result.get("warm") is not spec.get("warm")
                or not equal(result.get("repeat"), spec.get("repeat"))
                or result.get("lookup_mode") != spec.get("lookup_mode")
            ):
                fail("drift", "mixed_result_identity")
            work, work_cpu = result.get("work_ms"), result.get("work_cpu_ms")
            warmup = result.get("warmup_ms")
            if (
                not is_number(work)
                or not 0 < work <= wall
                or not is_number(work_cpu)
                or cpu is None
                or not 0 <= work_cpu <= cpu
                or (spec["warm"] and (not is_number(warmup) or not 0 < warmup <= wall - work + 0.01))
                or (not spec["warm"] and warmup is not None)
            ):
                fail("failed", "impossible_process_measurement")
        else:
            _scripted_result(result, spec)
        return seal(
            {
                "schema": "dsi.benchmark-observation.v1",
                "source": reply["source"],
                "action": action,
                "worker_receipt_digest": reply["digest"],
                "runtime_sha256": reply["runtime_sha256"],
                "executable_sha256": self.config["executable_sha256"],
                "worker_sha256": reply["worker_sha256"],
                "request_digest": reply["request_digest"],
                "external_ms": elapsed_ms,
                "worker_ms": wall,
                "process_cpu_ms": cpu,
                "visible_cpus": visible,
                "identify_ms": identify,
                "process_peak_bytes": peak,
                "gpu_peak_bytes": None,
                "result": result,
                "accepted_tasks": None,
                "cost_per_accepted_micros": None,
            }
        )


def _scripted_result(result: dict[str, Any], spec: dict[str, Any]) -> None:
    outcomes = result.get("outcomes")
    if (
        not isinstance(outcomes, dict)
        or set(outcomes) - {"completed", "failed", "cancelled", "rejected"}
        or not all(is_count(x, 0) for x in outcomes.values())
        or not is_count(result.get("submitted"), 1)
        or sum(outcomes.values()) != result["submitted"]
        or not is_count(result.get("ledger_settlements"), 0)
        or not is_count(result.get("ledger_reservations"), 0)
        or result["ledger_reservations"] != result["ledger_settlements"]
        or result["ledger_settlements"] > result["submitted"]
        or not is_count(result.get("tokens_charged"), 0)
        or result.get("open_reservations") != 0
    ):
        fail("failed", "benchmark_counts_do_not_reconcile")

    if (
        result.get("parallel") != spec.get("parallel", 1)
        or result.get("context_tokens") != spec.get("context_tokens", 2048)
        or result.get("model_digest") != digest({"model": "bench-control", "reply": "stand-in"})
    ):
        fail("drift", "benchmark_model_or_load_changed")
    samples = result.get("measurements")
    if not isinstance(samples, list) or len(samples) != result["submitted"] or any(not isinstance(s, dict) for s in samples):
        fail("failed", "benchmark_sample_count")
    indices = [s.get("index") for s in samples]
    if not all(is_count(i, 0) for i in indices) or sorted(indices) != list(range(result["submitted"])):
        fail("failed", "benchmark_sample_identity")
    used = 0
    for sample in samples:
        wall = sample.get("wall_ms")
        counts = [sample.get(k) for k in ("prompt_tokens", "output_tokens")]
        if not is_number(wall) or wall is None or wall < 0:
            fail("failed", "invalid_benchmark_duration")
        if any(c is not None and not is_count(c, 0) for c in counts):
            fail("failed", "invalid_benchmark_tokens")
        used += sum(c for c in counts if c is not None)
    if used > result["tokens_charged"]:
        fail("failed", "benchmark_tokens_do_not_reconcile")


def run(action: str, file: str, spec: dict[str, Any]) -> dict[str, Any]:
    try:
        config = loads(Path(file).read_bytes())
    except (OSError, ValueError):
        fail("usage", "bad_benchmark_process_file")
    if not isinstance(config, dict):
        fail("usage", "bad_benchmark_process_spec")
    if action == "trial":
        if config.get("trial_receipt_digest") != digest(spec):
            fail("refused", "trial_receipt_digest_required")
        spec = {"receipt": spec}
    return NativeBench(config).call(action, spec)
