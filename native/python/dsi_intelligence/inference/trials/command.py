"""`dsi-intelligence trial`: measures one admitted local model against a scripted control, and says exactly what is missing."""

from __future__ import annotations

import asyncio
import os
import signal
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, NoReturn

from ...core.errors import EXIT, DsiError, fail
from ...core.options import OptionError, parse

NAME = "trial"
_MODEL = "--catalogue FILE --places FILE --authority FILE --memory-bytes N"
SUMMARY = (
    "Measures one admitted local model against a scripted control. It downloads nothing, and a result is no qualification: "
    f"trial control [--repeats N] | trial pin ID --catalogue FILE | trial check ID {_MODEL} | "
    f"trial run ID {_MODEL} [--prompt FILE] [--role ROLE] [--repeats N] [--startup-ms N] [--request-ms N] [--total-ms N] [--allow-incomplete] [--rates FILE] "
    "[--min-version N] [--out FILE]"
)
_NUMBERS = {"memory-bytes": "budget_bytes", "repeats": "repeats", "startup-ms": "startup_ms", "request-ms": "request_ms", "total-ms": "total_ms"}
_LIMITS = {"budget_bytes": 2**50, "repeats": 1000, "startup_ms": 3_600_000, "request_ms": 3_600_000, "total_ms": 86_400_000}
_PLACES = ("program", "state", "anchor", "policy", "tools")
_RATES = ("currency", "amortization_micros_per_hour", "energy_micros_per_kwh", "services_micros", "review_micros_per_hour")
_EXIT = {"completed": "ok", "failed": "failed", "cancelled": "failed", "blocked": "unavailable"}


def _usage(detail: str = "dsi-intelligence help trial") -> NoReturn:
    fail("usage", "invalid_arguments", detail)


def _settings(values: Mapping[str, Any], env: Mapping[str, str]) -> Any:
    from ...core.canonical import loads
    from ...telemetry.command import switch_file
    from .trial import Settings

    given: dict[str, Any] = {}
    for option, name in _NUMBERS.items():
        if (v := values.get(option)) is not None:
            if not v.isascii() or not v.isdigit() or not 1 <= int(v) <= _LIMITS[name]:
                _usage(f"--{option}: a whole number from 1 to {_LIMITS[name]}")
            given[name] = int(v)
    if (file := values.get("prompt")) is not None:
        try:
            given["system"] = Path(file).read_text("utf-8")
        except (OSError, ValueError):
            fail("usage", "input_unreadable")
    if (file := values.get("rates")) is not None:
        try:
            given["rates"] = loads(Path(file).read_bytes())
        except (OSError, ValueError, RecursionError):
            fail("usage", "input_unreadable")
        if not isinstance(given["rates"], dict) or not set(given["rates"]) <= set(_RATES):
            _usage(f"--rates: {', '.join(_RATES)}")
    if values.get("role"):
        given["role"] = values["role"]
    return Settings(**{
        "budget_bytes": 0, **given, "allow_incomplete": values.get("allow-incomplete", False), "switch_file": switch_file(env),
    })


def _open(values: Mapping[str, Any]) -> tuple[Any, Any]:
    """The registry with the authority behind it, and the sessions of the model. Both use the one file of --authority."""
    from ...approvals.worker import open_sessions, read_private
    from ...core.canonical import loads
    from ...model_registry.command import registry_from

    if values.get("authority") is None:
        return registry_from(dict(values)), None
    sessions = open_sessions(values["authority"])
    places = loads(read_private(Path(values["authority"])))
    return registry_from({**values, **{k: places[k] for k in _PLACES}}), sessions


def _write(receipt: dict[str, Any], out: str | None, io: Any) -> int:
    from ...core.canonical import pretty

    text = pretty(receipt)
    if out is None:
        io.out(text)
    else:
        try:
            # A receipt is evidence. An older one is never overwritten.
            with open(os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), "w", encoding="utf-8") as f:
                f.write(text)
        except OSError:
            io.out(text)
            fail("failed", "receipt_not_written", "it is printed above")
    io.err(f"{receipt['result']}: {', '.join(receipt['reasons']) or 'see the receipt. The model is still unqualified'}\n")
    return EXIT[_EXIT[receipt["result"]]]


NEXT = f"""\
No model can be tried yet. For a model that is already on this machine, and that you may use:
  1. dsi-intelligence models describe gguf DIR FILE.gguf        and complete the manifest by hand
  2. dsi-intelligence models request admission INPUT.json       and have a person sign it who did not write the profile
  3. dsi-intelligence models apply admission INPUT.json --envelope FILE --program FILE --state DIR --anchor DIR --policy FILE --tools FILE
  4. dsi-intelligence trial pin ID --catalogue FILE             and add the result to the tools file of the authority
  5. dsi-intelligence trial check ID {_MODEL}
  6. dsi-intelligence trial run ID {_MODEL} --out RECEIPT.json
"""


async def _until_stopped(work: Callable[[Any], Any]) -> Any:
    """The first signal stops the trial in order: the server ends and there is still a receipt."""
    from ...core.cancel import CancelToken

    stop, loop, watched = CancelToken(), asyncio.get_running_loop(), []
    for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        try:
            loop.add_signal_handler(s, stop.cancel, "operator")
            watched.append(s)
        except (ValueError, RuntimeError, NotImplementedError):
            continue  # not in the main thread
    try:
        return await work(stop)
    finally:
        for s in watched:
            loop.remove_signal_handler(s)


async def run(
    argv: Sequence[str], io: Any, *, env: Mapping[str, str] | None = None, clock: Callable[[], float] = lambda: time.time() * 1000,
) -> int:
    text = ("catalogue", "places", "authority", "prompt", "role", "rates", "min-version", "out", *_NUMBERS)
    try:
        values, words = parse(argv, {**dict.fromkeys(text, "text"), "allow-incomplete": "flag"}, positionals=True)
    except OptionError:
        _usage()
    from ...core.canonical import pretty
    from ...core.times import iso
    from .trial import pin, refusals, run_control, run_trial

    settings = _settings(values, os.environ if env is None else env)
    match words:
        case ["control"]:
            receipt = await _until_stopped(lambda stop: run_control(settings, reasons=["no_model_requested"], stop=stop, clock=clock))
            return _write(receipt, values.get("out"), io)
        case ["pin", id]:
            io.out(pretty(pin(_open(values)[0].find(id))))
            return EXIT["ok"]
        case [("check" | "run") as action, id]:
            if settings.budget_bytes < 1:
                fail("usage", "option_required", "--memory-bytes")
            registry, sessions = _open(values)
            try:
                m = registry.find(id)
            except DsiError as e:
                io.err(NEXT)
                why = [e.code]
                receipt = await _until_stopped(lambda stop: run_control(settings, reasons=why, stop=stop, clock=clock))
                return _write(receipt, values.get("out"), io)
            if action == "run":
                receipt = await _until_stopped(lambda stop: run_trial(registry, m, settings, sessions=sessions, stop=stop, clock=clock))
                return _write(receipt, values.get("out"), io)
            at = iso(clock())
            await asyncio.to_thread(registry.verify, m)
            why = refusals(registry, m, settings, sessions, at)
            about = {"schema": "dsi.trial-check.v1", "registry_digest": registry.digest, "id": m.id, **m.identity(), "at": at}
            io.out(pretty({**about, "ready": not why, "reasons": why}))
            return EXIT["unavailable" if why else "ok"]
    _usage()
