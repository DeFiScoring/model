"""A synthetic question with everything that it needs: code, a signed release, a cohort, a calculator and a scripted model."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from assistant.assistant_support import PRODUCT, Json, heron_repo, home_of
from conftest import Repo
from knowledge.knowledge_support import USE, Channel, iso

from dsi_intelligence.assistant.demo import DEMO_BACKEND
from dsi_intelligence.assistant.retrieval import release_id
from dsi_intelligence.core.canonical import canonical, sha256
from dsi_intelligence.core.times import utc_ms
from dsi_intelligence.inference.providers.scripted import create_scripted_provider
from dsi_intelligence.telemetry.kill_switch import set_switch
from dsi_intelligence.workflows.command import run

#: The built Rust program dsi-anomaly.
ANOMALY = os.environ.get("DSI_ANOMALY_BIN")
MINUTE = 60_000
NOTE = "A provider incident of the Heron market needs a second independent source before anybody acts."
QUESTION = "What does the Heron market runbook say about a provider incident, and which provider incident does the cohort show?"
NETWORK = "net.synthetic"
#: Pseudo noise with a fixed pattern. The sources differ a little, as real ones do, and never all in the same way.
_WAVE = (0, 31, -17, 44, -52, 9, -28, 37, -6, 21, -41, 13)


def tape(end: str, *, ticks: int = 30, before: int = 90, wrong: int = 6) -> Json:
    """Four sources of one level, once a minute. In the last `wrong` minutes the third one is 1.8 percent too high."""
    stop = utc_ms(end) or 0
    start, records = stop - ticks * MINUTE, []
    for i in range(-before, ticks):
        t = start + i * MINUTE
        block = {"number": 18_000_000 + 5 * (i + before), "hash": f"0x{sha256(f'block {i}')}", "time": iso(t)}
        for p, name in enumerate("abcd"):
            level = 190_000_000_000 + 1000 * (40 * _WAVE[i % 12] + 25 * _WAVE[(5 * i + 7 * p) % 12])
            if name == "c" and i >= ticks - wrong:
                level = level * 1018 // 1000
            records.append({
                "type": "observation", "id": f"obs.one.{name}.{i + before}", "network": NETWORK, "protocol": "protocol.synthetic", "subject": "market.one",
                "metric": "metric.level", "provider": f"feed.{name}", "upstream": f"up.{name}", "block": block, "effective_at": iso(t),
                "collected_at": iso(t + 3000 + 100 * p), "first_known_at": iso(t + 4000 + 100 * p), "revision": 0, "correction_of": None, "correction_reason": None,
                "status": "observed", "value": f"{level // 10**8}.{level % 10**8:08d}", "unit": "unit.synthetic", "decimals": 8, "missing_reason": None,
                "completeness": {"received": 100, "expected": 100}, "schema_revision": "schema.v1", "model_revision": None, "finality": "observed"})
    return {"start": iso(start), "end": iso(stop), "calibration": {"from": iso(start - before * MINUTE), "to": iso(start)}, "records": records}


class StandIn:
    """A program with the output of `dsi-anomaly`, whose faults the test chooses."""

    def __init__(self, base: Path) -> None:
        self.mode, self.program = base / "mode", base / "calculator"
        self.mode.write_text("")
        self.program.write_text(f'#!/bin/sh\nexec {sys.executable} {Path(__file__).with_name("calculator_stand_in.py")} {self.mode} "$@"\n')
        self.program.chmod(0o700)


def rust(_: Path) -> Any:
    assert ANOMALY
    return SimpleNamespace(program=Path(ANOMALY).absolute())


def says(*claims: Json) -> Callable[[Json], str]:
    return lambda _: json.dumps({"claims": list(claims), "uncertainty": [], "missing": []})


def label_of(prompt: str, part: str) -> str:
    """The label of the block that holds this text, as a model would read it."""
    return next(b.split('"', 1)[0] for b in prompt.split('<evidence label="')[1:] if part in b)


FOUND = {"text": "The cohort shows a `provider_incident` of feed.c.", "quote": "the category is provider_incident, the cause is diverging, the providers are feed.c"}
READ = {"text": "The runbook asks for a second independent source.", "quote": "needs a second independent source before anybody acts"}


def good_model(call: Json) -> str:
    """Cites the calculation for what happened and the runbook for what to do."""
    prompt = call["messages"][1]["content"]
    return says(*({**c, "evidence": [label_of(prompt, c["quote"])]} for c in (FOUND, READ)))(call)


class Case:
    def __init__(self, repo: Repo, base: Path, make: Callable[[Path], Any] = StandIn, *, access: str = "public", now: int | None = None, reviewed_for: int = 60 * MINUTE,
                 more: Sequence[Json] = ()) -> None:
        self.repo, self.base, self.ch = repo, base, Channel(base / "channel")
        given: Json = {}
        if now:
            given = {"framing": {"review_expires_at": iso(now + reviewed_for)}, "grant": {"expires_at": iso(now + 60 * MINUTE)}}
            # Another program reads the clock of the computer.
            self.ch.time = now
            self.ch.keyring["test-key"].update(not_before=iso(now - 60 * MINUTE), not_after=iso(now + 60 * MINUTE))
        self.store, self.records = self.ch.ready([{"path": "runbook.md", "data": NOTE, "access_class": access, **given}, *more])
        self.release = release_id(self.store.view(**USE)["release"])
        self.revision = heron_repo(repo)
        self.home = home_of(repo, self.revision)
        self.knowledge = self.home / "knowledge.json"
        self.knowledge.write_text(json.dumps({
            "dir": str(self.ch.base / "release"), "watermark": str(self.ch.base / "mark" / "release.json"), "keyring": self.ch.keyring, "channel": "synthetic", **USE}))
        self.backend = self.home / "backend.json"
        self.backend.write_text(json.dumps(dict(DEMO_BACKEND)))
        (self.home / "attempts").mkdir(exist_ok=True)
        set_switch(self.home / "attempts" / "inference.switch", "enabled")
        self.tool = make(base)
        self.as_of = iso(self.ch.time)
        self.tape = tape(self.as_of)
        self.cohort = base / "cohort.json"

    def request(self, **over: Any) -> Json:
        parts = {
            "cohort": {"data": "synthetic", "network": NETWORK, "sha256": sha256(self.cohort.read_bytes()), "max_age_ms": 5 * MINUTE},
            "calculation": {"tool": "dsi-anomaly", "program_sha256": sha256(self.tool.program.read_bytes())},
            "limits": {"calculation_ms": 20_000, "answer_ms": 20_000}}
        parts = {k: {**v, **over.pop(k, {})} for k, v in parts.items()}
        return {
            "schema": "dsi.workflow-request.v1", "question": QUESTION, "specialist": "protocol-researcher", "repo": PRODUCT, "revision": self.revision,
            "release": self.release, "as_of": self.as_of, **parts, **over}

    async def command(self, *argv: str, provider: Any = None) -> tuple[int, str, str]:
        out, err = [], []
        io = SimpleNamespace(out=out.append, err=err.append)
        code = await run(argv, io, env={"DSI_HOME": str(self.home), "DSI_WEBSITE_REPO": str(self.repo.dir)}, clock=lambda: self.ch.time, provider=provider)
        return code, "".join(out), "".join(err)

    def model(self, respond: Any) -> Any:
        return create_scripted_provider(model={"id": "scripted", "context_tokens": 32768, "max_output_tokens": 2048}, respond=respond)

    def written(self, **over: Any) -> list[str]:
        """Writes the cohort and the request. Returns the arguments of `workflow run`."""
        self.cohort.write_bytes(canonical(self.tape).encode())
        file = self.base / "request.json"
        file.write_text(json.dumps(self.request(**over)))
        return ["run", str(file), "--cohort", str(self.cohort), "--calculator", str(self.tool.program), "--knowledge", str(self.knowledge), "--json"]

    def start(self, respond: Any = good_model, *, more: tuple[str, ...] = (), **over: Any) -> Any:
        """The coroutine of `workflow run`."""
        self.provider = None if respond is None else self.model(respond)
        return self.command(*self.written(**over), *more, *(["--backend", str(self.backend)] if respond else []), provider=self.provider)

    def go(self, respond: Any = good_model, **over: Any) -> Json:
        """{code, err, bundle, report, files}"""
        code, out, err = asyncio.run(self.start(respond, **over))
        return self.read(code, out, err)

    def read(self, code: int, out: str, err: str = "") -> Json:
        said = json.loads(out)
        dir = self.home / "receipts" / "workflows" / said["bundle"]
        return {"code": code, "err": err, **said, "dir": dir, "files": {f.name: f.read_bytes() for f in dir.iterdir()}}

    def replay(self, id: str, *more: str) -> tuple[int, Json]:
        code, out, _ = asyncio.run(self.command("replay", id, "--calculator", str(self.tool.program), "--knowledge", str(self.knowledge), "--json", *more))
        return code, json.loads(out)
