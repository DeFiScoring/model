"""Connects the nine readers of the marker trial to the native runtime. Each one does its work in a process of its own.

| Reader | What answers | Its whole output |
|---|---|---|
| code-index | `dsi-engineering index build` | the stored index |
| code-index-cache | the same, and one search | every file below `code-index`, with the facts and the word index |
| repository-search | `retrieval.search` of `dsi-intelligence serve` | the answers to one question for each marker |
| planning-facts, -without-index | probe.go | the facts that `plan` works with |
| repair-writer | probe.go | what the workbench hands to its writer |
| assistant-evidence | runtime_parts.py | the passages of the search by path, with their text |
| research-release | runtime_parts.py | the view of a signed release of every file |
| engineering-memory | runtime_parts.py | the lookup in a store with a finding about every file |
"""

import json
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from dsi_eval.protocol.marker_trial import READER_NAMES, Trial, TrialReader

from . import programs


@contextmanager
def _indexed(go: Path, trial: Trial) -> Iterator[tuple[Path, Path]]:
    """A private home with the index of the trial and an exclusion list that names nothing."""
    with tempfile.TemporaryDirectory(prefix="dsi-home-") as made:
        home = Path(made).resolve()
        (home / "research").mkdir()
        (home / "research/exclusion.v1.json").write_text('{"version":"marker-trial"}', "utf-8")
        yield home, programs.build_index(go, home, clone=trial.clone, repo=trial.name, revision=trial.revision)


def _committed_at(trial: Trial) -> str:
    """The runtime refuses to show code from after the date of the question."""
    shown = subprocess.run(["git", "-C", str(trial.clone), "show", "-s", "--format=%ct", trial.revision], capture_output=True, text=True, check=True).stdout
    return datetime.fromtimestamp(int(shown), UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _search(python: Path, home: Path, trial: Trial, marker: str) -> dict:
    return programs.search(python, home, clone=trial.clone, repo=trial.name, revision=trial.revision, as_of=_committed_at(trial), query=marker)


def _question(trial: Trial, **more) -> dict:
    return {"clone": str(trial.clone), "name": trial.name, "revision": trial.revision, **more}


def connect(go: Path | None, python: Path | None) -> dict[str, TrialReader]:
    """The readers whose programs are there. The trial calls every other one unavailable."""

    def index(trial: Trial) -> str:
        with _indexed(go, trial) as (_, file):
            return json.dumps(programs.stored_index(file))

    def index_cache(trial: Trial) -> str:
        with _indexed(go, trial) as (home, _):
            _search(python, home, trial, trial.copies[0].marker)
            files = [f for f in (home / "code-index").rglob("*") if f.is_file()]
            if not any(f.parent.name.endswith(".search") for f in files):
                raise AssertionError("the search stored no word index")
            return "\n".join(f.read_bytes().decode("utf-8", "replace") for f in files)

    def repository_search(trial: Trial) -> str:
        with _indexed(go, trial) as (home, _):
            return "\n".join(json.dumps(_search(python, home, trial, c.marker)) for c in trial.copies)

    def facts(trial: Trial) -> str:
        with _indexed(go, trial) as (_, file):
            return json.dumps(programs.probe(go, "planning.facts", _question(trial, index=str(file))))

    def facts_without_index(trial: Trial) -> str:
        return json.dumps(programs.probe(go, "planning.facts", _question(trial, index=None)))

    def writer(trial: Trial) -> str:
        return json.dumps(programs.probe(go, "repair.writer", _question(trial, index=None)))

    def evidence(trial: Trial) -> str:
        scope = sorted({c.path.split("/")[0] + "/" for c in trial.copies})
        return json.dumps(programs.runtime_part(python, "assistant.evidence", _question(trial, scope=scope, questions=[c.marker for c in trial.copies])))

    def release(trial: Trial) -> str:
        return json.dumps(programs.runtime_part(python, "knowledge.release", _question(trial)))

    def memory(trial: Trial) -> str:
        return json.dumps(programs.runtime_part(python, "engineering.memory", _question(trial)))

    needs_go = {"code-index": index, "planning-facts": facts, "planning-facts-without-index": facts_without_index, "repair-writer": writer}
    needs_python = {"assistant-evidence": evidence, "research-release": release, "engineering-memory": memory}
    needs_both = {"code-index-cache": index_cache, "repository-search": repository_search}
    ready = {**(needs_go if go else {}), **(needs_python if python else {}), **(needs_both if go and python else {})}
    return {name: ready[name] for name in READER_NAMES if name in ready}
