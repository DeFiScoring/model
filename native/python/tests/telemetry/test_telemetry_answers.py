"""Known answers of the legacy reference. They stay after it is gone."""

from __future__ import annotations

from pathlib import Path

from inference.inference_support import Answers
from legacy import needs_legacy

from dsi_intelligence.telemetry.economics import accepted_tasks, cost_report, percentile
from dsi_intelligence.telemetry.jsontext import parse_json
from dsi_intelligence.telemetry.ledger import open_ledger

ANSWERS = Answers(Path(__file__).with_name("fixtures") / "known-answers.v1.json")


def test_known_answers() -> None:
    ANSWERS.check({"costReport": lambda e, r, o: cost_report(e, r, **o), "acceptedTasks": lambda e, o: accepted_tasks(e, **o), "percentile": percentile})


def test_a_ledger_gets_the_bytes_that_the_legacy_wrote(tmp_path: Path) -> None:
    text, file = ANSWERS.data["ledger"], tmp_path / "copy.jsonl"
    ledger = open_ledger(file=file)
    for line in text.splitlines():
        ledger.append(parse_json(line)["event"])
    ledger.close()
    assert file.read_text() == text


@needs_legacy
def test_the_known_answers_are_those_of_the_legacy() -> None:
    ANSWERS.check_legacy()
