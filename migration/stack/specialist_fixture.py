"""Private synthetic inputs for the installed-process drill, made with the installed Python interpreter."""

import json
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

from dsi_intelligence.assistant.retrieval import release_id
from dsi_intelligence.core.canonical import digest
from guard import ACTOR, PLACES, opened
from research import USE, Channel, admitted, at
from specialist_corpus import PURPOSE, observe, withdrawn
from specialist_corpus import prepare as prepare_corpus


def prepare(folder: Path, authority: str, tools: str, note: str, profile: str) -> None:
    office, channel_dir = folder / "office", folder / "channel"
    office.mkdir(mode=0o700)
    channel_dir.mkdir(mode=0o700)
    pin = json.loads(subprocess.run([tools, "pin"], check=True, capture_output=True, env={}, cwd="/", timeout=30).stdout)
    actor = {**ACTOR, "role": "quant-researcher"}
    task = "task.synthetic-calculation"
    _, session = opened(office, authority, pin, actor=actor, purpose="study", task_id=task)
    (office / "domain-tools.json").touch(0o600)
    (office / "domain-tools.json").write_text(json.dumps({
        "program": tools, **{n: str(office / f) for n, f in (*PLACES, ("tools", "tools.json"))},
        "sessions": [{"actor": actor["id"], "role": actor["role"], "purpose": "study", "task_id": task, "session": session}],
    }))
    channel = Channel(channel_dir)
    channel.notice({})
    channel.release(admitted(channel_dir, "public", [note], purposes=("engineering", PURPOSE)))
    channel.close()
    view = channel.store.view(**USE)
    passage, = view["passages"]
    as_of = at(0)
    observed = datetime.fromisoformat(as_of) - timedelta(minutes=1)
    intelligence = Path(tools).with_name("dsi-intelligence")
    request = prepare_corpus(intelligence, folder, channel)
    corpus, ready = observe(intelligence, folder, request, profile=profile, task="liquidity_liquidation")
    print(json.dumps({
        "release": release_id(view["release"]), "source": passage["citation"]["source_id"],
        "as_of": as_of, "observed_at": observed.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "corpus_digest": corpus["digest"], "corpus_evidence": corpus["evidence_digest"], "release_digest": digest(view["release"]),
        "readiness": ready,
    }))


if __name__ == "__main__":
    if sys.argv[1] == "withdrawal":
        work = Path(sys.argv[2])
        print(json.dumps(withdrawn(Path(sys.argv[3]), work, str(work / "dataset-summary.json"), restored=sys.argv[4] == "restored")))
    else:
        prepare(Path(sys.argv[1]), *sys.argv[2:])
