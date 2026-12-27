"""Starts a local model server bound to loopback, with the hub offline.

The caller supplies a binary and weights that are already on disk. Nothing here downloads anything.
"""

from __future__ import annotations

import asyncio
import atexit
import os
import re
import signal
import stat
import subprocess
import threading
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from ..core.kit import is_int
from .errors import InferenceError
from .ports import deadline_in, now_ms
from .preflight import matches, resolve_inside
from .providers.loopback import SOCKET_TOO_LONG, check_health, parse_endpoint, socket_too_long

_SOCKET = re.compile(r"/[^\n\r\u2028\u2029]{1,100}\.sock")
_EXTRA = re.compile(
    r"--(?:threads|n-gpu-layers|flash-attn|cache-type-k|cache-type-v|embeddings|reasoning|chat-template-args|kv-bits)(?:=[A-Za-z0-9._:{}\",-]+)?"
)


def _within(n: object, low: int, high: int) -> bool:
    return is_int(n, low) and n <= high


def sidecar_args(
    *, dialect: str, model_path: str, port: int | None = None, socket: str | None = None, alias: str, context_tokens: int, parallel: int = 1,
    batch_tokens: int = 512, prompt_cache_mb: int = 0, extra: Sequence[str] = (),
) -> list[str]:
    """The exact arguments of the server. Only a few known options can be added."""
    place_ok = _SOCKET.fullmatch(socket) is not None if socket else _within(port, 1024, 65535)
    sizes_ok = all(_within(n, low, high) for n, low, high in (
        (context_tokens, 1, 10_000_000), (parallel, 1, 64), (batch_tokens, 32, 8192), (prompt_cache_mb, 0, 1_000_000)
    ))
    if isinstance(socket, str) and socket_too_long(socket):
        raise InferenceError("invalid_request", SOCKET_TOO_LONG)
    if not os.path.isabs(model_path) or not place_ok or not sizes_ok:
        raise InferenceError("invalid_request", "sidecar")
    if not all(isinstance(a, str) and _EXTRA.fullmatch(a) for a in extra):
        raise InferenceError("invalid_request", "sidecar option not allowed")
    more = [part for a in extra for part in a.split("=", 1)]
    if dialect == "llama.cpp":
        # --ctx-size is the total over all slots. --fit off: fail, do not shrink.
        # --cache-ram: by default the server keeps up to 8 GiB of earlier prompts beside its slots. That is outside the
        # memory reservation and holds text of finished tasks, so it is off unless the caller reserves for it.
        # --batch-size: the server looks at new and cancelled requests between batches. It also looks for a closed
        # connection only once a second, so a cancelled prompt can keep the processor busy for about that long.
        place = ["--host", socket] if socket else ["--host", "127.0.0.1", "--port", str(port)]
        return [
            "--model", model_path, "--alias", alias, *place, "--ctx-size", str(context_tokens * parallel), "--parallel", str(parallel), "--fit", "off",
            "--no-context-shift", "--no-ui", "--offline", "--jinja", "--no-slots", "--cache-ram", str(prompt_cache_mb), "--batch-size", str(batch_tokens),
            *more,
        ]
    if dialect == "mlx-lm" and not socket:
        return [
            "-m", "mlx_lm.server", "--model", model_path, "--host", "127.0.0.1", "--port", str(port), "--decode-concurrency", str(parallel),
            "--prompt-concurrency", str(parallel), *more,
        ]
    raise InferenceError("invalid_request", "dialect has no sidecar")


def sidecar_env(env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Only what a server needs: no credentials, proxies or tokens are inherited."""
    env = os.environ if env is None else env
    kept = {k: env[k] for k in ("PATH", "HOME", "TMPDIR", "LANG", "LD_LIBRARY_PATH") if env.get(k)}
    return {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "HF_HUB_DISABLE_TELEMETRY": "1", "NO_PROXY": "*", **kept}


class _Process:
    """A child process whose end is a future. A thread waits for it, so the end is seen in every kind of event loop."""

    def __init__(self, argv: Sequence[str], on_log: Callable[[bytes], object]) -> None:
        self._loop = asyncio.get_running_loop()
        self.exit: asyncio.Future[dict[str, Any]] = self._loop.create_future()
        self.exited: dict[str, Any] | None = None
        try:
            self._child = subprocess.Popen(argv, env=sidecar_env(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=0)
        except OSError:
            raise InferenceError("backend_unavailable", "exited during startup") from None
        self.pid = self._child.pid
        # A server that outlives this process keeps its memory and its endpoint. This covers a normal end and an uncaught
        # error. It cannot cover a signal that ends this process at once: use a container or a systemd unit for that.
        atexit.register(self.kill)
        for work in (self._wait, lambda: self._read(on_log)):
            threading.Thread(target=work, name="dsi-sidecar", daemon=True).start()

    def _wait(self) -> None:
        code = self._child.wait()
        atexit.unregister(self.kill)
        self.exited = {"code": code, "signal": None} if code >= 0 else {"code": None, "signal": signal.Signals(-code).name}
        self._tell(lambda: None if self.exit.done() else self.exit.set_result(self.exited))

    def _read(self, on_log: Callable[[bytes], object]) -> None:
        # The pipe is always read. A full one would stop the server.
        while data := self._child.stdout.read(65536):
            self._tell(lambda data=data: on_log(data))
        self._child.stdout.close()

    def _tell(self, f: Callable[[], object]) -> None:
        try:
            self._loop.call_soon_threadsafe(f)
        except RuntimeError:
            return  # the loop has ended, so nobody listens

    def kill(self) -> None:
        self._child.kill()

    def terminate(self) -> None:
        self._child.terminate()


class Sidecar:
    """A running server. exit is a future with {code, signal}, and exited() gives the same or None."""

    def __init__(self, process: _Process, endpoint: str, cold_load_ms: float) -> None:
        self._process = process
        self.endpoint, self.pid, self.cold_load_ms, self.exit = endpoint, process.pid, cold_load_ms, process.exit

    def exited(self) -> dict[str, Any] | None:
        return self._process.exited

    async def stop(self, *, grace_ms: float = 5000) -> dict[str, Any]:
        """Asks the server to end, and kills it after grace_ms. Returns when the process is gone."""
        return await _stop(self._process, grace_ms)


async def _stop(process: _Process, grace_ms: float) -> dict[str, Any]:
    if process.exited is None:
        process.terminate()
        try:
            await asyncio.wait({process.exit}, timeout=grace_ms / 1000)
        finally:
            if process.exited is None:
                process.kill()
        await asyncio.wait({process.exit})
    return process.exited


async def _healthy(endpoint: str, limit_ms: float) -> InferenceError | None:
    """None when the server is up, otherwise the reason."""
    deadline = deadline_in(limit_ms)
    try:
        await check_health(endpoint, signal=deadline.signal)
    except InferenceError as e:
        return e
    finally:
        deadline.clear()
    return None


async def _checked_program(binary: str, binary_sha256: str | None) -> str:
    """A bare name would be looked up in PATH, so the file that was hashed might not be the one that runs."""
    try:
        program = os.path.realpath(binary, strict=True) if os.path.isabs(binary) else None
    except (OSError, ValueError, TypeError):
        program = None
    if program is None or not await matches(program, binary_sha256):
        raise InferenceError("backend_identity_mismatch", "runtime binary")
    return program


def _remove_socket(socket: str) -> None:
    """A stopped server leaves its socket file behind, and the next one cannot bind to it."""
    try:
        if stat.S_ISSOCK(os.lstat(socket).st_mode):
            os.unlink(socket)
    except FileNotFoundError:
        return


async def start_sidecar(
    *, dialect: str, binary: str, binary_sha256: str | None, model_root: str | Path, model_file: str, port: int | None = None, socket: str | None = None,
    alias: str, context_tokens: int, parallel: int = 1, batch_tokens: int = 512, prompt_cache_mb: int = 0, extra: Sequence[str] = (),
    startup_ms: float = 120_000, on_log: Callable[[bytes], object] = lambda _: None,
) -> Sidecar:
    """Starts the server and returns when it answers. Every other end leaves no process behind."""
    program = await _checked_program(binary, binary_sha256)
    model_path = resolve_inside(model_root, model_file)
    if model_path is None:
        raise InferenceError("invalid_request", "model path")
    args = sidecar_args(
        dialect=dialect, model_path=model_path, port=port, socket=socket, alias=alias, context_tokens=context_tokens, parallel=parallel,
        batch_tokens=batch_tokens, prompt_cache_mb=prompt_cache_mb, extra=extra,
    )
    endpoint = f"unix:{socket}" if socket else f"http://127.0.0.1:{port}"
    parse_endpoint(endpoint)
    # Another process that already answers here would be mistaken for ours.
    answer = await _healthy(endpoint, 2000)
    if answer is None or answer.code != "backend_unavailable":
        raise InferenceError("backend_error", "endpoint in use")
    if socket:
        _remove_socket(socket)
    t0 = now_ms()
    process = _Process([program, *args], on_log)
    try:
        while process.exited is None:
            left = max(1.0, startup_ms - (now_ms() - t0))
            if await _healthy(endpoint, min(2000.0, left)) is None and process.exited is None:
                return Sidecar(process, endpoint, now_ms() - t0)
            if now_ms() - t0 > startup_ms:
                raise InferenceError("timeout", "startup")
            await asyncio.wait({process.exit}, timeout=0.025)
    except BaseException:
        process.kill()
        await asyncio.wait({process.exit}, timeout=5)
        raise
    raise InferenceError("backend_unavailable", "exited during startup")
