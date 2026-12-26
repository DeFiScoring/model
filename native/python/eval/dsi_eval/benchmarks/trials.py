"""The matrix of trials, the rules that refuse one, and the runner.

A planned row is never a result. A trial without a connected runtime gives an `unrun` row, never a zero.
"""

from __future__ import annotations

import hashlib
import math
import re
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePath
from typing import Any, Protocol

from ..core.canonical import is_digest, order, seal, sealed
from ..core.errors import DsiError, fail
from ..core.exact import fixed, from_double
from .budget import fit
from .costs import percentile
from .sheets import load_candidates, load_hosts, number, part, whole

CONTEXTS = (8192, 32768)
REQUESTS = (1, 2)
TELEMETRY = ("peak_memory", "swap", "energy")
RUNTIMES: dict[str, tuple[str, ...]] = {"unified": ("mlx-lm", "llama.cpp"), "discrete": ("llama.cpp", "vllm"), "hosted": ("vllm",), "unknown": ()}
Row = Mapping[str, Any]


def _files_known(files: Sequence[Row]) -> bool:
    return bool(files) and all(is_digest(f.get("sha256")) and whole(f.get("size_bytes")) for f in files)


def refusals(candidate: Row, host: Row, workload: Row, *, runtime: str | None = None, telemetry: Sequence[str] = (), accept_unknown: Sequence[str] = ()) -> list[str]:
    """Why a trial may not start. An empty list means that it may.

    `accept_unknown` names the meters that the operator agrees to record as unknown.
    """
    licence, files = candidate["licence"], candidate["files"]
    revision = part(candidate, "upstream", "revision")
    memory = fit(candidate, host, workload)
    rules = {
        "feasibility_only": bool(candidate.get("feasibility_only")),
        "terms_incomplete": licence.get("reviewed") is not True or not licence.get("spdx") or not licence.get("obligations"),
        "revision_unknown": not (isinstance(revision, str) and re.fullmatch(r"[0-9a-f]{40}", revision)),
        "weights_digest_unknown": not _files_known(files),
        "template_or_tokenizer_unknown": not (is_digest(candidate.get("tokenizer_sha256")) and is_digest(candidate.get("template_sha256"))),
        # Only llama.cpp loads GGUF here.
        "weights_format_mismatch": runtime != "llama.cpp" and any(f["path"].endswith(".gguf") for f in files),
        # The runner checks one weight file, so a split model would be verified only in part.
        "split_weights_not_supported": len(files) > 1,
        "runtime_support_unknown": runtime is None or candidate["runtimes"].get(runtime) != "source",
        "hosted_transfer_not_approved": host.get("kind") == "hosted",
        f"headroom_{memory['reason']}": memory["fits"] is not True,
        **{f"telemetry_absent_{t}": t not in telemetry and t not in accept_unknown for t in TELEMETRY},
    }
    return sorted((name for name, broken in rules.items() if broken), key=order)


def plan(candidates: Sequence[Row], hosts: Sequence[Row], *, telemetry: Sequence[str] = (), accept_unknown: Sequence[str] = ()) -> list[dict[str, Any]]:
    """Every planned trial with its refusals. "ready" means that it may start, not that it ran."""
    rows = []
    for host in hosts:
        runtimes = (*RUNTIMES[host["kind"]], *(() if host["kind"] == "hosted" else ("transformers",)))
        for candidate in candidates:
            for runtime in runtimes:
                for context_tokens in CONTEXTS:
                    for requests in REQUESTS:
                        workload = {"context_tokens": context_tokens, "requests": requests}
                        why = refusals(candidate, host, workload, runtime=runtime, telemetry=telemetry, accept_unknown=accept_unknown)
                        rows.append(
                            {
                                "kind": "proposed",
                                "candidate": candidate["id"],
                                "host": host["id"],
                                "runtime": runtime,
                                **workload,
                                "status": "refused" if why else "ready",
                                "refusals": why,
                            }
                        )
    return rows


def table(kind: str, rows: Sequence[Row]) -> dict[str, Any]:
    """Proposed and measured rows are separate tables. To mix them is an error."""
    if kind not in ("proposed", "measured"):
        fail("usage", "unknown_table")
    if any(r.get("kind") != kind for r in rows):
        fail("refused", "proposed_and_measured_rows_mixed")
    if kind == "measured":
        if any(r.get("synthetic") is not False for r in rows):
            fail("refused", "synthetic_row_in_measured_table")
        for r in rows:
            digests = (part(r, "identity", "weights_sha256"), part(r, "identity", "runtime_sha256"))
            if not all(map(is_digest, digests)) or not r.get("host") or not sealed(r):
                fail("refused", "measured_row_without_identity")
    return {"kind": kind, "rows": list(rows)}


def gate(spec: Row, candidates: Sequence[Row] | None = None, hosts: Sequence[Row] | None = None) -> list[str]:
    """A trial of a real candidate must pass every rule. A synthetic one only checks the harness."""
    if spec.get("synthetic") is True:
        return []
    candidates = load_candidates()["candidates"] if candidates is None else candidates
    hosts = load_hosts()["hosts"] if hosts is None else hosts
    candidate = next((c for c in candidates if c["id"] == spec.get("candidate")), None)
    host = next((h for h in hosts if h["id"] == spec.get("host")), None)
    if candidate is None or host is None:
        return ["unknown_candidate_or_host"]
    why = refusals(candidate, host, spec, runtime=part(spec, "target", "dialect"), telemetry=spec.get("telemetry") or (), accept_unknown=spec.get("accept_unknown") or ())
    weights = part(spec, "target", "weights_sha256")
    return why if any(f["sha256"] == weights for f in candidate["files"]) else [*why, "weights_not_in_manifest"]


def _gigabytes(size: Any) -> str:
    return "unknown" if size is None else fixed(from_double(size / 1e9), 1)


def feasibility(candidates: Sequence[Row] | None = None, hosts: Sequence[Row] | None = None) -> str:
    candidates = load_candidates()["candidates"] if candidates is None else candidates
    hosts = load_hosts()["hosts"] if hosts is None else hosts
    lines = ["| Host | Candidate | Context x requests | Needs, GB (estimate) | Budget, GB (estimate) | Result |", "|---|---|---|---|---|---|"]
    for host in hosts:
        for candidate in candidates:
            for context_tokens, requests in zip(CONTEXTS, REQUESTS, strict=True):
                result = fit(candidate, host, {"context_tokens": context_tokens, "requests": requests})
                need = result.get("footprint")
                size = "unknown"
                if need:
                    size = f"more than {_gigabytes(need['at_least_bytes'])}" if need["total_bytes"] is None else _gigabytes(need["total_bytes"])
                cells = [host["id"], candidate["id"], f"{context_tokens} x {requests}", size, _gigabytes(result.get("budget_bytes")), result["reason"].replace("_", " ")]
                lines.append(f"| {' | '.join(cells)} |")
    return "\n".join(lines) + "\n"


class Server(Protocol):
    """One started model server. The real one belongs to the runtime (#120)."""

    pid: int | None
    cold_load_ms: float

    def generate(self, prompt: str, max_output_tokens: int) -> Row:
        """Tokens in, tokens out and milliseconds to the first token: tokens_in, tokens_out, ttft_ms."""

    def stop(self) -> None: ...


class Launcher(Protocol):
    """Starts a server for a target. `stub` is True for everything that is not a real runtime."""

    stub: bool

    def launch(self, target: Row, *, context_tokens: int, parallel: int) -> Server: ...


class Meter(Protocol):
    def start(self) -> None: ...

    def stop(self) -> Row | None:
        """{"wh": watt-hours, "method": how} or None when it cannot tell."""


def proc_memory(pid: int | None) -> dict[str, int | None]:
    """Linux only. Elsewhere memory is unknown until an operator supplies a reader."""
    try:
        text = Path(f"/proc/{pid}/status").read_text("utf-8")
    except OSError:
        text = ""

    def size(key: str) -> int | None:
        found = re.search(rf"^{key}:\s+([0-9]+) kB", text, re.M | re.ASCII)
        return int(found[1]) * 1024 if found else None

    return {"peak_bytes": size("VmHWM"), "swap_bytes": size("VmSwap")}


def file_inside(root: Any, name: Any) -> Path | None:
    """The file when it really is inside root, also after links are followed."""
    if not isinstance(name, str) or PurePath(name).is_absolute() or ".." in re.split(r"[\\/]", name):
        return None
    try:
        base = Path(root).resolve(strict=True)
        file = (base / name).resolve(strict=True)
    except (OSError, ValueError, TypeError):
        return None
    return file if file.is_relative_to(base) and file.is_file() else None


def _file_digest(file: Path) -> str:
    with file.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def filler(seed: str, characters: int) -> str:
    """Made-up text of exactly this length. The seed comes first, so no two requests share a prefix."""
    words = [f"{seed} "]
    size = len(words[0])
    while size < characters:
        words.append(f"item {len(words) - 1} is a synthetic line. ")
        size += len(words[-1])
    return "".join(words)[:characters]


def _summary(runs: Sequence[Row]) -> dict[str, Any]:
    decode = [(r["tokens_out"] - 1) * 1000 / (r["wall_ms"] - r["ttft_ms"]) for r in runs if r["ttft_ms"] is not None and r["tokens_out"] > 1 and r["wall_ms"] > r["ttft_ms"]]
    first, wall = [r["ttft_ms"] for r in runs], [r["wall_ms"] for r in runs]
    return {
        "runs": len(runs),
        "ttft_ms_p50": percentile(first, 50),
        "ttft_ms_p95": percentile(first, 95),
        "decode_tokens_per_s_p50": percentile(decode, 50),
        "wall_ms_p50": percentile(wall, 50),
        "wall_ms_p95": percentile(wall, 95),
    }


def _empty_row(target: Row, host: str, context_tokens: int, requests: int, max_output_tokens: int, synthetic: bool) -> dict[str, Any]:
    unknown = ("error", "load_ms", "prompt_tokens", "cold", "warm", "peak_bytes", "swap_bytes", "energy_wh", "energy_method", "accepted_tasks", "energy_per_accepted_wh")
    return {
        "kind": "measured",
        "synthetic": synthetic,
        "host": host,
        "runtime": target.get("dialect"),
        "context_tokens": context_tokens,
        "requests": requests,
        "max_output_tokens": max_output_tokens,
        "identity": {"weights_sha256": target.get("weights_sha256"), "runtime_sha256": target.get("binary_sha256"), "alias": target.get("alias")},
        "page_cache": "not_controlled",
        "outcome": "completed",
        **dict.fromkeys(unknown),
    }


def run_trial(
    launcher: Launcher | None,
    *,
    target: Row,
    host: str,
    context_tokens: int,
    requests: int,
    max_output_tokens: int = 128,
    warm_runs: int = 5,
    energy: Meter | None = None,
    memory: Callable[[int | None], Row] = proc_memory,
    synthetic: bool = False,
    clock: Callable[[], float] = time.perf_counter,
) -> dict[str, Any]:
    """Runs one trial on this machine and returns one sealed row.

    Without a meter the energy stays unknown. `accepted_tasks` stays None: only an independent review can set it.
    """
    row = _empty_row(target, host, context_tokens, requests, max_output_tokens, synthetic)
    if launcher is None:
        return seal({**row, "kind": "unrun", "outcome": "unavailable", "error": "no_runtime_connected"})
    if launcher.stub and synthetic is not True:
        fail("refused", "stub_cannot_measure")
    active: list[Server] = []

    def launch() -> Server:
        active.append(launcher.launch(target, context_tokens=context_tokens, parallel=requests))
        return active[-1]

    def stop() -> None:
        while active:
            active.pop().stop()

    def once(server: Server, seed: str, characters: int, out: int) -> dict[str, Any]:
        started = clock()
        said = server.generate(filler(seed, characters), out)
        return {**{k: said.get(k) for k in ("tokens_in", "tokens_out", "ttft_ms")}, "wall_ms": (clock() - started) * 1000}

    def together(server: Server, n: int, characters: int) -> list[dict[str, Any]]:
        with ThreadPoolExecutor(requests) as pool:
            jobs = [pool.submit(once, server, f"run {n} slot {i}", characters, max_output_tokens) for i in range(requests)]
            return [job.result() for job in jobs]

    try:
        file = file_inside(target.get("model_root"), target.get("model_file"))
        if file is None or _file_digest(file) != target.get("weights_sha256"):
            fail("drift", "weights_digest_mismatch")
        # The prompt is sized on a separate start, so the cold run really is the first request.
        characters = _prompt_size(launch(), once, max(1, context_tokens - max_output_tokens))
        stop()
        server = launch()
        row["load_ms"] = server.cold_load_ms
        if energy:
            energy.start()
        cold = together(server, 0, characters)
        warm = [r for n in range(1, warm_runs + 1) for r in together(server, n, characters)]
        used = energy.stop() if energy else None
        if used and number(used.get("wh")):
            row["energy_wh"], row["energy_method"] = used["wh"], used.get("method")
        row["prompt_tokens"] = cold[0]["tokens_in"]
        row["cold"], row["warm"] = _summary(cold), _summary(warm)
        row.update(memory(server.pid))
    except Exception as error:  # a failed trial is a row too; only its stable code is kept
        row["outcome"] = "load_failed" if row["load_ms"] is None else "run_failed"
        row["error"] = error.code if isinstance(error, DsiError) else "error"
    finally:
        stop()
    return seal(row)


def _prompt_size(server: Server, once: Callable[[Server, str, int, int], Row], tokens: int) -> int:
    """How many characters fill 97% of the wanted tokens, from two short requests."""
    characters = 400
    one, two = once(server, "size", characters, 1), once(server, "size", characters * 2, 1)
    per_step = max(1, two["tokens_in"] - one["tokens_in"])
    return max(1, math.floor(characters + ((tokens * 0.97 - one["tokens_in"]) * characters) / per_step))


def with_reviews(row: Row, accepted: Any) -> dict[str, Any]:
    """Adds the result of a review. Zero accepted tasks leave the unit cost undefined, not zero."""
    if not whole(accepted) or accepted < 0:
        fail("usage", "bad_count")
    if accepted > 0 and row.get("outcome") != "completed":
        fail("refused", "accepted_without_completed_run")
    energy = row.get("energy_wh")
    return seal({**row, "accepted_tasks": accepted, "energy_per_accepted_wh": energy / accepted if accepted > 0 and energy is not None else None})
