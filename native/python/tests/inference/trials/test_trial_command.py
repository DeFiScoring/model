from __future__ import annotations

import asyncio
import json
import os
import signal
import stat
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from inference.test_local import gone
from inference.trials.trial_support import ID, Bench

from dsi_intelligence.core.errors import EXIT, DsiError
from dsi_intelligence.inference.trials import command
from dsi_intelligence.model_registry import command as models
from dsi_intelligence.telemetry.kill_switch import set_switch


class Desk:
    def __init__(self, base: Path, monkeypatch: pytest.MonkeyPatch, *, rehearsal: bool = True) -> None:
        self.bench, self.home = Bench(base), base / "home"
        monkeypatch.setattr(models, "connect", lambda **_: self.bench.world.service)
        if rehearsal:
            # Only the synthetic CLI rehearsal exercises accepted ledger standing; production rejects test principals.
            class RehearsalDecisions(models.ModelDecisions):
                def standing(self, request: dict[str, Any]) -> str | None:
                    return self._service.standing(request)

            monkeypatch.setattr(models, "ModelDecisions", RehearsalDecisions)
        (self.home / "attempts").mkdir(parents=True, mode=0o700)
        self.home.chmod(0o700)
        set_switch(self.home / "attempts" / "inference.switch", "enabled")
        c, p = self.bench.shelf.write()
        self.model = ["--catalogue", c, "--places", p, "--authority", self.bench.office.file(), "--memory-bytes", 10**9, "--repeats", 2]

    def __call__(self, *argv: Any) -> tuple[int, Any, str]:
        out: list[str] = []
        err: list[str] = []
        io = SimpleNamespace(out=out.append, err=err.append)
        code = asyncio.run(command.run([str(a) for a in argv], io, env={"DSI_HOME": str(self.home)}))
        return code, json.loads("".join(out) or "null"), "".join(err)


@pytest.fixture
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Desk:
    return Desk(tmp_path, monkeypatch)


def test_check_and_run_go_from_the_files_of_an_operator_to_a_receipt(desk: Desk, tmp_path: Path) -> None:
    code, out, _ = desk("check", ID, *desk.model)
    assert (code, out["ready"], out["reasons"], desk.bench.lines("pids")) == (0, True, [], [])
    file = tmp_path / "receipt.json"
    code, out, err = desk("run", ID, *desk.model, "--out", file)
    r = json.loads(file.read_text())
    assert (code, out, r["result"], r["registry_digest"]) == (0, None, "completed", desk.bench.shelf.open().digest)
    assert "still unqualified" in err and stat.S_IMODE(file.stat().st_mode) == 0o600
    before = file.read_bytes()
    with pytest.raises(DsiError) as e:
        desk("control", "--repeats", 1, "--out", file)
    assert e.value.code == "receipt_not_written" and file.read_bytes() == before, "evidence is never overwritten"


def test_test_authority_cannot_admit_a_cli_trial(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desk = Desk(tmp_path, monkeypatch, rehearsal=False)
    code, out, _ = desk("check", ID, *desk.model)
    assert (code, out["ready"], out["reasons"]) == (EXIT["unavailable"], False, ["test_authority_only"])
    assert desk.bench.lines("pids") == []


def test_the_pin_is_what_the_authority_compares(desk: Desk) -> None:
    code, out, _ = desk("pin", ID, *desk.model[:2])
    assert (code, out) == (0, json.loads(desk.bench.office.places["tools"].read_text()))


def test_without_a_model_the_control_runs_and_the_next_steps_are_printed(desk: Desk) -> None:
    code, r, err = desk("run", "tiny-latest", *desk.model)
    assert (code, r["result"], r["reasons"], r["profile"], r["arms"]["candidate"]) == (EXIT["unavailable"], "blocked", ["model_not_registered"], None, None)
    assert r["arms"]["control"]["loads"][1]["structured"] == {"asked": 8, "valid": 8, "right": 8}
    assert "models describe gguf" in err and "trial run ID" in err and desk.bench.lines("pids") == []
    code, r, _ = desk("control", "--repeats", 1)
    assert (code, r["reasons"], r["synthetic"]) == (EXIT["unavailable"], ["no_model_requested"], True)


def test_check_says_what_is_missing(desk: Desk) -> None:
    code, out, _ = desk("check", ID, *desk.model[:4], *desk.model[6:])
    assert (code, out["ready"], out["reasons"]) == (EXIT["unavailable"], False, ["authority_unavailable", "session_missing"])


@pytest.mark.parametrize("name", ["SIGINT", "SIGTERM"])
def test_a_signal_ends_the_server_and_still_gives_a_receipt(desk: Desk, name: str) -> None:
    def send() -> None:
        while len(desk.bench.lines("asked")) < 3:
            time.sleep(0.005)
        os.kill(os.getpid(), getattr(signal, name))

    threading.Thread(target=send, daemon=True).start()
    code, r, err = desk("run", ID, *desk.model, "--repeats", 300)
    assert (code, r["result"], r["cleanup"]["prompts_erased"]) == (1, "cancelled", True) and err.startswith("cancelled: ")
    assert [gone(int(p)) for p in desk.bench.lines("pids")] == [True]


def test_a_trial_that_is_killed_outright_leaves_no_server(desk: Desk) -> None:
    """In a program of its own, because nothing of the trial runs after SIGKILL."""
    pid = os.fork()
    if pid == 0:
        try:
            desk("run", ID, *desk.model, "--repeats", 300)
        finally:
            os._exit(1)
    left = time.monotonic() + 20
    while len(desk.bench.lines("asked")) < 3 and time.monotonic() < left:
        time.sleep(0.005)
    asked = len(desk.bench.lines("asked"))
    os.kill(pid, signal.SIGKILL)
    os.waitpid(pid, 0)
    server = int(desk.bench.lines("pids")[0])
    while not gone(server) and time.monotonic() < left:
        time.sleep(0.005)
    ended = gone(server)
    if not ended:
        os.kill(server, signal.SIGKILL)
    assert ended and asked >= 3


@pytest.mark.parametrize("argv", [
    [], ["run"], ["run", ID], ["nothing"], ["control", "--repeats", "0"], ["control", "--repeats", "x"], ["control", "--repeats", "²"], ["control", "--nothing"],
    ["control", "--memory-bytes", "-1"], ["control", "--rates", "/none"], ["check", ID, "--memory-bytes", "5"],
])
def test_an_unclear_call_is_refused(desk: Desk, argv: list[str]) -> None:
    with pytest.raises(DsiError) as e:
        desk(*argv)
    assert e.value.kind == "usage"


def test_rates_have_known_names(desk: Desk, tmp_path: Path) -> None:
    f = tmp_path / "rates.json"
    f.write_text('{"price": 1}')
    with pytest.raises(DsiError):
        desk("control", "--rates", f)
    f.write_text('{"currency": "EUR", "amortization_micros_per_hour": 1000000, "energy_micros_per_kwh": 300000, "services_micros": 0, "review_micros_per_hour": 0}')
    r = desk("run", ID, *desk.model, "--rates", f)[1]
    assert (r["cost"]["currency"], r["cost"]["per_accepted_status"], r["cost"]["missing"]) == ("EUR", "unknown", ["energy_wh"])
