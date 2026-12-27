"""Connects the readers of the frozen JavaScript runtime to the audits, through the bridge of `tests/legacy.py`.

They go with that runtime at cutover (#110). Three readers of the marker trial take functions as arguments and cannot
be reached through a bridge that passes JSON: repository-search, research-release and engineering-memory.
"""

import json
import tempfile
from pathlib import Path

from dsi_eval.protocol.marker_trial import AT
from dsi_eval.protocol.zones import asked
from tests import legacy


def _ask(module, export, args, then=None):
    return {"module": module, "export": export, "args": args, "then": then or []}


def _results(calls):
    found = legacy.call(calls)
    if errors := [r["error"] for r in found if "error" in r]:
        raise AssertionError(f"the reference raised {errors[0]}")
    return [r["ok"] for r in found]


# Path rules ---------------------------------------------------------------------------------------------------------


def code_index(paths):
    def entry(path):
        return {"path": path, "validPath": True, "mode": "100644", "type": "blob", "bytes": 1}

    refused = _results([_ask("src/index/policy.mjs", "compilePolicy", [], [["excluded", [entry(p)]]]) for p in paths])
    return {p for p, reason in zip(paths, refused, strict=True) if reason is None}


def _unless(module, export):
    def reader(paths):
        refused = _results([_ask(module, export, [p]) for p in paths])
        return {p for p, is_refused in zip(paths, refused, strict=True) if not is_refused}

    return reader


def search(*, clone, revision, path, question):
    given = {"clone": str(clone), "repo": "probe/probe", "scope": [path], "now": AT}
    items = _results([_ask("src/assistant/evidence.mjs", "createGitEvidence", [given], [["search", [{"question": question, "revision": revision}]]])])[0]["items"]
    return {c["path"] for i in items for c in i["evidence"]["citations"]}


PATH_RULES = {
    "code-index": code_index,
    "knowledge-and-memory": _unless("src/intake/kit.mjs", "evaluationPath"),
    "planning": _unless("src/planning/repository.mjs", "excluded"),
    "ask-path-search": asked(search),
}


# Marker trial -------------------------------------------------------------------------------------------------------


def _built(trial):
    return _results([_ask("src/index/index.mjs", "buildIndex", [{"repo": str(trial.clone), "name": trial.name, "rev": trial.revision}])])[0]


def _cache(trial):
    with tempfile.TemporaryDirectory() as store:
        _results([_ask("src/index/store.mjs", "saveIndex", [store, _built(trial)])])
        return "\n".join(f.read_text("utf-8") for f in Path(store).rglob("*") if f.is_file())


def _planning(trial, **over):
    given = {"clone": str(trial.clone), "name": trial.name, "rev": trial.revision, **over}
    return json.dumps(_results([_ask("src/planning/repository.mjs", "readRepository", [given])])[0]["data"])


def _evidence(trial):
    scope = sorted({c.path.split("/")[0] + "/" for c in trial.copies})
    source = {"clone": str(trial.clone), "repo": trial.name, "scope": scope, "now": AT, "limit": 50}
    asks = [{"question": c.marker, "revision": trial.revision, "release": "none", "as_of": AT} for c in trial.copies]
    found = _results([_ask("src/assistant/evidence.mjs", "createGitEvidence", [source], [["search", [a]]]) for a in asks])
    return "\n".join(json.dumps(r["items"]) for r in found)


def _tree(trial):
    return json.dumps(_results([_ask("src/engineering/replica.mjs", "readTree", [str(trial.clone), trial.revision])])[0]["files"])


TRIAL_READERS = {
    "code-index": lambda trial: json.dumps(_built(trial)["index"]),
    "code-index-cache": _cache,
    "assistant-evidence": _evidence,
    "planning-facts": lambda trial: _planning(trial, index=_built(trial)["index"]),
    "planning-facts-without-index": _planning,
    "repair-writer": _tree,
}
