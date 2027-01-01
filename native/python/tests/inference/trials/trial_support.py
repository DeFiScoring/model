"""A stand-in for everything that a trial needs: a shelf, a server program, a person who signs, and an open session.

Every manifest here is marked synthetic, so no receipt of these tests can be taken for the result of a model.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import signal
import sys
import tempfile
from pathlib import Path
from typing import Any

from approvals.test_sessions import Rust, StandIn
from inference.test_local import gone
from model_registry.registry_support import Shelf, file_of, model_authority

from dsi_intelligence.approvals.worker import Sessions, open_sessions
from dsi_intelligence.core.cancel import CancelToken
from dsi_intelligence.core.canonical import digest
from dsi_intelligence.inference.trials.load import CASES
from dsi_intelligence.inference.trials.trial import Settings, pin, run_trial
from dsi_intelligence.model_registry.registry import Model, Registry

PROGRAM = f"#!{os.path.realpath(sys.executable)} -I\n".encode() + Path(__file__).with_name("stand_in_server.py").read_bytes()
ID = "triage-tiny"


class Bench:
    def __init__(self, base: Path, *, mode: str = "ok", rust: bool = False, dialect: str = "llama.cpp", **serving: Any) -> None:
        self.world = model_authority(base / "people", real=rust)
        self.shelf = s = Shelf(base / "shelf", synthetic=True, program=PROGRAM)
        (s.server / "answers.json").write_text(json.dumps({c["text"]: c["expected"] for c in CASES}))
        self.mode(mode)
        if dialect != "llama.cpp":
            s.weights |= {"format": "safetensors", "files": [file_of(s.models, "model.safetensors", b"synthetic")]}
            (s.models / "tiny" / "tiny.gguf").unlink()
            (s.models / "tiny").rmdir()
            s.runtime["dialect"] = dialect
        s.profile["prompt"] = None
        s.profile["serving"] |= {"memory_bytes": 200_000_000, **serving}
        prompt, s.sync = s.sync, lambda: None  # type: ignore[method-assign]
        prompt()
        s.profile["prompt"] = None
        (base / "office").mkdir()
        self.office = (Rust if rust else StandIn)(base / "office")
        self.settings: dict[str, Any] = {"budget_bytes": 10**9, "repeats": 2, "request_ms": 5000, "startup_ms": 10_000, "total_ms": 30_000}
        self.admit()

    def admit(self) -> None:
        self.shelf.admissions = []
        self.shelf.sign(self.world, "admission", self.shelf.admission(issued_at="2020-01-01T00:00:00Z", expires_at="2099-01-01T00:00:00Z"))
        registry = self.shelf.open(self.world, verify=False)
        self.office.pin(pin(registry.find(ID)))

    def mode(self, name: str) -> None:
        (self.shelf.server / "mode").write_text(name)

    def open(self) -> tuple[Registry, Model, Sessions]:
        registry = self.shelf.open(self.world, verify=False)
        return registry, registry.find(ID), open_sessions(self.office.file())

    def lines(self, name: str) -> list[str]:
        f = self.shelf.server / name
        return f.read_text().split("\n")[:-1] if f.exists() else []

    def run(self, *, stop_when: Any = None, sessions: Any = True, **o: Any) -> Any:
        """stop_when() is asked every few milliseconds. When it is true, the operator stops the trial."""
        registry, m, opened = self.open()

        async def go() -> Any:
            stop = CancelToken()

            async def watch() -> None:
                while not stop_when():
                    await asyncio.sleep(0.005)
                stop.cancel("operator")

            watching = asyncio.ensure_future(watch()) if stop_when else None
            try:
                r = await run_trial(registry, m, Settings(**{**self.settings, **o}), sessions=opened if sessions is True else sessions, stop=stop)
                # Here, and not after the event loop: its end would stop what the trial forgot.
                assert all(gone(int(pid)) for pid in self.lines("pids")), "the receipt came before the end of the server"
                return r
            finally:
                if watching:
                    watching.cancel()

        # A folder of its own with a short name, because the path of a socket has a limit.
        old, tempfile.tempdir = tempfile.tempdir, tempfile.mkdtemp(prefix="t")
        try:
            receipt = asyncio.run(go())
            assert os.listdir(tempfile.tempdir) == [], "a folder is still there"
            assert all(gone(int(pid)) for pid in self.lines("pids")), "a process is still there"
        finally:
            shutil.rmtree(tempfile.tempdir)
            tempfile.tempdir = old
            for pid in self.lines("pids"):
                if not gone(int(pid)):
                    os.kill(int(pid), signal.SIGKILL)
        assert receipt["cleanup"] == {"server_started": receipt["cleanup"]["server_started"], "server_gone": True, "prompts_erased": True}
        text = json.dumps(receipt)
        assert str(self.shelf.base) not in text and self.office.token not in text and CASES[0]["text"][:30] not in text
        assert receipt["qualification"] == "unqualified" and receipt["synthetic"] is True and receipt["profile"] == digest(self.shelf.profile)
        return receipt
