from __future__ import annotations

import json
import shutil
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from intake.intake_support import command, make_export, refused

from dsi_intelligence.core.times import iso
from dsi_intelligence.intake.importer import list_candidates
from dsi_intelligence.intake.operator import approved_manifest, check_review, review_queue
from dsi_intelligence.intake.store import Store, index_digest, open_store

OPEN = {"disposition": "import", "access_class": "programme-internal", "source_state": "proposed"}
Edit = Callable[[dict[str, Any]], dict[str, Any]]


def test_old_review_cannot_reopen_bytes_now_classified_as_evaluation() -> None:
    made = make_export([
        {"path": "notes.md", "data": "synthetic restricted fixture", "disposition": "hold"},
        {"path": "evals/cases.json", "data": "synthetic restricted fixture", "disposition": "hold"},
    ])
    draft = made["manifest"]
    alias, _ = draft["members"]
    reviewed = {**OPEN, "source_key": alias["source_key"], "sha256": alias["sha256"], "reason": "earlier review"}
    log = [{"at": draft["exported_at"], "review": {"reviewer": "reviewer-one", "decided_at": draft["exported_at"], "items": [reviewed]}}]
    result = approved_manifest(draft=draft, log=log)
    assert all(m["disposition"] == "hold" and m["eval_holdout"] for m in result["members"])
    queue = review_queue(draft=draft, report={"lines": []}, change={"lines": [], "duplicates": []}, log=log)
    assert next(i for i in queue["items"] if i["source_key"] == alias["source_key"])["status"] == "kept_closed"
    assert all(i["evaluation_material"] for i in queue["items"])


def test_review_does_not_open_an_alias_of_previously_sealed_bytes() -> None:
    text = "synthetic restricted fixture"
    previous = make_export([{"path": "old.md", "data": text, "disposition": "hold"}])["manifest"]
    current = make_export([{"path": "renamed.md", "data": text, "disposition": "hold"}])["manifest"]
    [protected], [alias] = previous["members"], current["members"]
    marked = {**OPEN, "source_key": protected["source_key"], "sha256": protected["sha256"], "reason": "reserved", "disposition": "hold", "eval_holdout": True}
    earlier = {"schema": "dsi.intake-review.v1", "reviewer": "reviewer-one", "decided_at": previous["exported_at"], "items": [marked]}
    log = [{"at": previous["exported_at"], "review": earlier}]
    proposed = {**OPEN, "source_key": alias["source_key"], "sha256": alias["sha256"], "reason": "request"}
    with refused("evaluation_material"):
        check_review({**earlier, "items": [proposed]}, current, log)
    [member] = approved_manifest(draft=current, log=log)["members"]
    assert member["disposition"] == "hold" and member["eval_holdout"] is True


def now() -> str:
    return iso(time.time() * 1000)


class Desk:
    """A private home and a downloaded folder. go() runs one command and returns its exit code, text and report."""

    def __init__(self, dir: Path) -> None:
        self.dir, self.home, self.folder, self.research = dir, dir / "home", dir / "download", dir / "home" / "research"
        self.folder.mkdir(parents=True)

    def put(self, name: str, text: str) -> None:
        (self.folder / name).write_text(text, "utf-8")

    def file(self, name: str) -> Any:
        return json.loads((self.research / name).read_text("utf-8"))

    def go(self, *argv: Any) -> tuple[int, str, dict[str, Any]]:
        return command(self.home, *argv)

    def report(self, *argv: Any) -> dict[str, Any]:
        return self.go(*argv)[2]

    def inventory(self, by: str = "owner") -> None:
        self.go("inventory", self.folder, "--exported-by", by)

    def import_approved(self) -> dict[str, Any]:
        return self.report("import", self.folder, "--approved")

    def decide(self, edit: Edit, who: str = "reviewer-one") -> tuple[int, str, dict[str, Any]]:
        """Fills in the template as a person would."""
        self.go("review")
        queue = {i["source_key"]: i for i in self.file("review-queue.json")["items"]}
        r = {**self.file("review-template.json"), "reviewer": who, "decided_at": now()}
        r["items"] = [{**x, "reason": "looked at it", **edit(queue[x["source_key"]])} for x in r["items"]]
        return self.send(r)

    def send(self, review: dict[str, Any]) -> tuple[int, str, dict[str, Any]]:
        (self.dir / "review.json").write_text(json.dumps(review), "utf-8")
        return self.go("decide", self.dir / "review.json")

    def store(self) -> Store:
        return open_store(self.research)

    def candidates(self) -> list[dict[str, Any]]:
        return list_candidates(self.store())


@pytest.fixture
def desk(tmp_path: Path) -> Desk:
    return Desk(tmp_path / "desk")


def test_from_a_download_to_an_approved_import_one_file_at_a_time(desk: Desk) -> None:
    desk.put("Bridge PRIVATE-NAME.md", "Bridges can halt. PRIVATE-TEXT")
    desk.put("Oracle.md", "Prices can be stale.")
    desk.inventory()
    assert desk.report("review")["counts"] == {"to_review": 2}
    desk.import_approved()
    assert desk.candidates() == []
    _, text, said = desk.decide(lambda i: OPEN if i["path"] == "Oracle.md" else {})
    assert (said["review"], said["open_for_import"], said["counts"]) == ("recorded", 1, {"opened": 1, "kept_closed": 1})
    assert "PRIVATE" not in text
    done = desk.import_approved()
    assert (done["counts"]["candidate"], done["counts"]["held"]) == (1, 1)
    [c] = desk.candidates()
    assert c["text"] == "Prices can be stale."
    assert desk.import_approved()["status"] == "already_imported"
    _, text, status = desk.go("status")
    assert status["by_outcome"] == {"candidate": 1, "held": 1}
    assert status["last_import"]["changes"] == {"reclassified": 1}
    assert "PRIVATE" not in text
    history = desk.report("history", c["candidate_id"])["versions"]
    assert [(v["change"], v["outcome"]) for v in history] == [("added", "held"), ("reclassified", "candidate")]


def test_an_import_names_the_newest_index_outside_the_store_and_the_documented_undo_still_works(desk: Desk) -> None:
    mark = desk.home / "watermarks" / "research-index.json"
    desk.put("Oracle.md", "Prices can be stale.")
    desk.inventory()
    desk.decide(lambda _: OPEN)
    assert not mark.exists()
    desk.import_approved()
    assert json.loads(mark.read_text()) == {"index": index_digest(desk.research), "next": None}
    before = (desk.research / "index.json").read_bytes()
    desk.put("Oracle.md", "Prices can be stale for an hour.")
    desk.inventory()
    desk.import_approved()
    assert desk.candidates() == []
    (desk.research / "index.json").write_bytes(before)
    assert len(desk.candidates()) == 1
    assert desk.import_approved()["status"] == "imported"
    assert json.loads(mark.read_text()) == {"index": index_digest(desk.research), "next": None}


def test_a_changed_file_closes_itself_until_someone_reviews_the_new_bytes(desk: Desk) -> None:
    desk.put("Oracle.md", "Prices can be stale.")
    desk.inventory()
    desk.decide(lambda _: OPEN)
    desk.import_approved()
    desk.put("Oracle.md", "Prices can be stale for an hour.")
    desk.inventory()
    assert desk.report("review")["counts"] == {"changed_since_review": 1}
    desk.import_approved()
    assert desk.candidates() == []
    desk.decide(lambda _: OPEN)
    desk.import_approved()
    [c] = desk.candidates()
    assert c["text"] == "Prices can be stale for an hour."
    assert [v["outcome"] for v in desk.report("history", c["candidate_id"])["versions"]] == ["candidate", "held", "candidate"]


def test_closing_a_file_again_ends_its_text(desk: Desk) -> None:
    desk.put("a.md", "Text.")
    desk.inventory()
    desk.decide(lambda _: OPEN)
    desk.import_approved()
    assert len(desk.candidates()) == 1
    [item] = desk.file("review-queue.json")["items"]
    review = {"schema": "dsi.intake-review.v1", "reviewer": "reviewer-two", "decided_at": now(), "items": [
        {"source_key": item["source_key"], "sha256": item["sha256"], **OPEN, "disposition": "hold", "reason": "rights withdrawn"}]}
    desk.send(review)
    assert desk.send(review)[2]["review"] == "already_recorded"
    desk.import_approved()
    assert desk.candidates() == []


def test_sealing_previously_imported_bytes_ends_their_candidate_after_restart(desk: Desk) -> None:
    desk.put("a.md", "synthetic restricted fixture")
    desk.inventory()
    desk.decide(lambda _: OPEN)
    previous = desk.import_approved()
    assert previous["counts"]["candidate"] == 1
    [item] = desk.file("review-queue.json")["items"]
    desk.send({"schema": "dsi.intake-review.v1", "reviewer": "reviewer-two", "decided_at": now(), "items": [{
        **OPEN, "source_key": item["source_key"], "sha256": item["sha256"],
        "disposition": "hold", "eval_holdout": True, "reason": "reserved for evaluation",
    }]})
    result = desk.import_approved()
    assert result["counts"]["held"] == 1
    assert desk.candidates() == []


def test_a_review_is_refused_unless_a_second_person_reviewed_these_bytes(desk: Desk) -> None:
    """Refused from the exporter, for other bytes, for unknown files, for the evaluation and without a reason."""
    desk.put("a.md", "Text.")
    (desk.folder / "holdout").mkdir()
    desk.put("holdout/answers.md", "x")
    with refused("no_inventory"):
        desk.go("review")
    desk.inventory("Owner")
    assert "a.md" not in desk.go("review")[1]
    assert len(desk.file("review-template.json")["items"]) == 1
    with refused("self_review"):
        desk.decide(lambda _: OPEN, " owner ")
    evaluated = next(i for i in desk.file("review-queue.json")["items"] if i.get("evaluation_material"))
    for change, code in (
        ({"sha256": "0" * 64}, "review_of_other_bytes"), ({"source_key": f"src_{'0' * 32}"}, "review_of_unknown_file"), ({"reason": " "}, "review_malformed"),
        ({"rights": "all"}, "review_malformed"), ({"eval_holdout": True}, "evaluation_material"),
        ({"source_key": evaluated["source_key"], "sha256": evaluated["sha256"]}, "evaluation_material"), ({"original_ids": "x"}, "manifest_malformed"),
        ({"source_key": ["x"]}, "review_of_unknown_file"),
    ):
        with refused(code):
            desk.decide(lambda _, change=change: {**OPEN, **change})
    assert desk.report("review")["counts"] == {"to_review": 2}


def test_discovery_sorts_the_inbox_and_refuses_what_leads_out_of_it(desk: Desk) -> None:
    inbox = desk.research / "inbox"
    assert desk.report("discover")["counts"] == {}
    for n in ("one", "two", "broken"):
        x = make_export([{"path": "a.md", "data": f"Text {n}."}], id=f"exp-{n}")
        (inbox / n).mkdir()
        (inbox / n / "manifest.json").write_bytes(x["manifest_bytes"])
        (inbox / n / "a.md").write_bytes(b"Other." if n == "broken" else x["files"]["a.md"])
    (inbox / "raw").mkdir()
    (inbox / "raw" / "x.md").write_text("x")
    (inbox / "none").mkdir()
    (inbox / "r.xlsx").write_text("x")
    desk.go("import", inbox / "one")
    code, _, report = desk.go("discover")
    assert code == 1
    assert report["counts"] == {"invalid": 1, "download": 1, "empty": 1, "imported": 1, "ready": 1, "loose_file": 1}
    assert report["problems"] == ["member_size_mismatch"]
    (inbox / "link").symlink_to("/etc")
    assert desk.report("discover")["counts"]["refused"] == 1
    assert next(e for e in desk.file("discovery.json")["entries"] if e["name"] == "link")["code"] == "export_special_file"


def test_options_that_do_not_belong_to_an_action_are_refused(desk: Desk) -> None:
    for argv in (["import", "x", "--approved", "--manifest", "y"], ["status", "x"], ["decide"], ["review", "--approved"], ["history", "a", "b"],
                 ["inventory", "x", "--exported-by", " "], ["status", "--unknown"]):
        with refused("invalid_arguments"):
            desk.go(*argv)
    for argv in (["toString"], []):
        with refused("unknown_action"):
            desk.go(*argv)
    with refused("unknown_candidate"):
        desk.go("history", "cnd_none")


def test_an_exporter_an_older_decision_and_a_mark_of_the_evaluation_open_nothing(tmp_path: Path) -> None:
    d = Desk(tmp_path / "d")
    d.put("a.md", "Text.")
    d.inventory()
    d.decide(lambda _: OPEN)
    d.inventory(" Reviewer-One")
    assert d.import_approved()["counts"]["candidate"] == 0
    assert d.report("review")["counts"] == {"to_review": 1}

    e = Desk(tmp_path / "e")
    e.put("a.md", "Text.")
    e.inventory()
    e.go("review")
    [item] = e.file("review-queue.json")["items"]

    def send(day: int, **o: Any) -> int:
        line = {"source_key": item["source_key"], "sha256": item["sha256"], **OPEN, "reason": "x", **o}
        return e.send({"schema": "dsi.intake-review.v1", "reviewer": "r", "decided_at": f"2026-01-0{day}T00:00:00Z", "items": [line]})[2]["open_for_import"]

    assert send(2, disposition="hold") == 0
    assert send(1) == 0, "an older decision"
    with refused("review_malformed"):
        send(3, disposition="hold", eval_holdout="true")
    assert send(4) == 1
    shutil.copy(e.research / "approved-manifest.json", e.dir / "old.json")
    send(5, disposition="hold", eval_holdout=True)
    with refused("evaluation_material"):
        send(6)
    shutil.copy(e.dir / "old.json", e.research / "approved-manifest.json")
    e.import_approved()
    assert e.candidates() == [], "the log decides and not an old file"


def test_a_copy_of_evaluation_material_cannot_be_opened(tmp_path: Path) -> None:
    named = Desk(tmp_path / "named")
    named.put("answers.json", '{"a": "the answer"}')
    named.put("notes.json", '{"a": "the answer"}')
    named.inventory()
    named.go("review")
    items = named.file("review-queue.json")["items"]
    assert [i.get("evaluation_material") for i in items] == [True, True]
    line = [{"source_key": i["source_key"], "sha256": i["sha256"], **OPEN, "reason": "x"} for i in items if i["path"] == "notes.json"]
    with refused("evaluation_material"):
        named.send({"schema": "dsi.intake-review.v1", "reviewer": "r", "decided_at": now(), "items": line})
    # Nothing in a name says so here. The reviewer marks one of the two.
    by_hand = Desk(tmp_path / "hand")
    for name in ("one.md", "two.md"):
        by_hand.put(name, "the answer")
    by_hand.inventory()
    first: list[str] = []

    def edit(q: dict[str, Any]) -> dict[str, Any]:
        first.append(q["source_key"])
        return {**OPEN, "disposition": "hold", "eval_holdout": True} if q["source_key"] == first[0] else OPEN

    with refused("evaluation_material"):
        by_hand.decide(edit)


def test_a_review_from_the_future_is_refused(desk: Desk) -> None:
    desk.put("a.md", "Text.")
    desk.inventory()
    desk.go("review")
    r = {**desk.file("review-template.json"), "reviewer": "r", "decided_at": iso(time.time() * 1000 + 3_600_000)}
    r["items"] = [{**r["items"][0], "reason": "x"}]
    with refused("review_from_future"):
        desk.send(r)


def test_discovery_knows_an_approved_download_by_its_bytes(desk: Desk) -> None:
    folder = desk.research / "inbox" / "pack"
    folder.mkdir(parents=True)
    for n in ("a", "b"):
        (folder / f"{n}.md").write_text(n)
    status = lambda: desk.report("discover")["counts"]
    assert status() == {"download": 1}
    desk.go("inventory", folder, "--exported-by", "owner")
    desk.decide(lambda _: OPEN)
    desk.go("import", folder, "--approved")
    assert status() == {"imported": 1}
    (folder / "b.md").write_text("changed")
    assert status() == {"changed": 1}


def test_review_rejects_an_alias_from_a_draft_without_current_evaluation_flags(desk: Desk) -> None:
    desk.put("answers.json", '{"invented":"marker"}')
    desk.put("notes.json", '{"invented":"marker"}')
    desk.inventory()
    draft = desk.file("draft-manifest.json")
    for row in draft["members"]:
        row.pop("eval_holdout", None)
    copied = next(row for row in draft["members"] if row["path"] == "notes.json")
    review = {
        "schema": "dsi.intake-review.v1", "reviewer": "reviewer", "decided_at": now(),
        "items": [{"source_key": copied["source_key"], "sha256": copied["sha256"], **OPEN, "reason": "synthetic"}],
    }
    with refused("evaluation_material"):
        check_review(review, draft)
