"""Finding installed files and planning settings. The files hold a header only, and no model is on this machine."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
from typing import Any

import pytest
from model_registry.registry_support import Shelf, file_of, gguf
from model_registry.test_models_command import run

from dsi_intelligence.inference.trials import machine
from dsi_intelligence.model_registry import files
from dsi_intelligence.model_registry import plan as planning
from dsi_intelligence.model_registry.files import cache_bytes_per_token
from dsi_intelligence.model_registry.plan import plan

SHAPE: dict[str, int | bool] = {
    "synthetic.block_count": 4, "synthetic.embedding_length": 64, "synthetic.attention.head_count": 8, "synthetic.attention.head_count_kv": 2,
}
MIB = 1024 * 1024


def found(*argv: Any) -> list[dict[str, Any]]:
    code, out, _ = run("discover", *argv)
    assert code == 0
    return out["found"]


def test_every_installed_model_and_program_is_named_and_nothing_is_approved(tmp_path: Path) -> None:
    s = Shelf(tmp_path / "shelf")
    c, _ = s.write()
    file_of(tmp_path, "hub/config.json", b'{"architectures": ["SyntheticLM"], "max_position_embeddings": 512}')
    file_of(tmp_path, "hub/model-1.safetensors", b"abc")
    file_of(tmp_path, "hub/model-2.safetensors", b"de")
    for i in (1, 2):
        file_of(tmp_path, f"parts/big-0000{i}-of-00002.gguf", gguf(context=100))
    rows = {(Path(r["folder"]).name, r["kind"]): r for r in found(tmp_path, "--catalogue", c)}
    assert set(rows) == {("tiny", "weights"), ("server", "runtime"), ("hub", "weights"), ("parts", "weights")}
    tiny, hub, parts = rows[("tiny", "weights")], rows[("hub", "weights")], rows[("parts", "weights")]
    assert (tiny["registered_as"], tiny["architecture"], tiny["quantization"], tiny["max_context_tokens"]) == ([s.weights["id"]], "synthetic", "Q4_K_M", 4096)
    assert (hub["architecture"], hub["max_context_tokens"], hub["size_bytes"], hub["registered_as"]) == ("SyntheticLM", 512, 5, [])
    assert parts["files"] == ["big-00001-of-00002.gguf", "big-00002-of-00002.gguf"] and parts["problem"] is None
    assert (rows[("server", "runtime")]["dialect"], rows[("server", "runtime")]["problem"]) == ("llama.cpp", None)
    assert found(tmp_path, "--catalogue", c) == found(tmp_path, tmp_path / "hub", "--catalogue", c), "a folder given twice counts once"
    assert [Path(r["folder"]).name for r in found(tmp_path / "hub", tmp_path / "parts")] == ["hub", "parts"]
    (s.models / "tiny/tiny.gguf").write_bytes(gguf(tail=b"synthetiC"))
    assert [r["registered_as"] for r in found(s.models, "--catalogue", c)] == [[]], "the same size and other bytes"


def test_what_the_registry_would_refuse_is_said_at_once(tmp_path: Path) -> None:
    file_of(tmp_path, "real.gguf", gguf())
    (tmp_path / "link.gguf").symlink_to("real.gguf")
    file_of(tmp_path, "broken.gguf", b"GGUF")
    file_of(tmp_path, "one-00001-of-00002.gguf", gguf())
    file_of(tmp_path, "open.gguf", gguf())
    (tmp_path / "open.gguf").chmod(0o666)
    file_of(tmp_path, "llama-server", b"x")
    os.mkfifo(tmp_path / "vllm")
    assert {(r.get("files") or [r.get("program")])[0]: r["problem"] for r in found(tmp_path)} == {
        "real.gguf": None, "link.gguf": "file_missing_or_link", "broken.gguf": "model_header_malformed", "one-00001-of-00002.gguf": "part_missing",
        "open.gguf": "writable_by_others", "llama-server": "not_executable", "vllm": "not_a_file",
    }
    outside = tmp_path.with_name(tmp_path.name + "-outside")
    file_of(outside, "far.gguf", gguf())
    (tmp_path / "inner").symlink_to(outside)
    assert "far.gguf" not in json.dumps(found(tmp_path)), "a link to a folder is not followed"
    assert run("discover", tmp_path / "none")[0] == 2


@pytest.mark.parametrize("config", [b"[", b"[1]", b'{"architectures": 5, "max_position_embeddings": true}', b"[" * 100_000])
def test_an_odd_config_gives_unknown_facts(tmp_path: Path, config: bytes) -> None:
    file_of(tmp_path, "m.safetensors", b"x")
    file_of(tmp_path, "config.json", config)
    [r] = found(tmp_path)
    assert (r["architecture"], r["max_context_tokens"], r["problem"]) == (None, None, None)


def test_gguf_header_parsing_obeys_a_total_read_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    data = gguf(more=SHAPE)
    monkeypatch.setattr(files, "_MAX_HEADER_BYTES", 32, raising=False)
    with pytest.raises(files.FileProblem, match="model_header_malformed"):
        files.gguf_facts(io.BytesIO(data))


def test_the_cache_of_a_token_comes_from_the_header_or_is_unknown() -> None:
    def cache(**o: int | bool | None) -> int | None:
        more = {**SHAPE, **{f"synthetic.{k}": v for k, v in o.items()}}
        return cache_bytes_per_token(io.BytesIO(gguf(more={k: v for k, v in more.items() if v is not None})))

    # 2 bytes x 4 layers x 2 groups x (8 + 8) numbers, by hand
    assert cache() == 256
    assert cache(**{"attention.head_count_kv": None}) == 1024
    assert cache(**{"attention.key_length": 32, "attention.value_length": 16}) == 768
    assert cache(**{"attention.causal": False}) == 0
    for unknown in ({"block_count": None}, {"attention.head_count": 0}, {"ssm.state_size": 16}, {"attention.key_length_mla": 4}):
        assert cache(**unknown) is None, unknown


def test_a_plan_uses_all_slots_of_a_budget_and_never_more(tmp_path: Path) -> None:
    size = file_of(tmp_path, "m.gguf", gguf(more=SHAPE, context=100_000))["size_bytes"]
    p = plan(str(tmp_path), ["m.gguf"], parallel=2, budget_bytes=20 * MIB, allowance_bytes=MIB, free_bytes=5)
    room = 20 * MIB - MIB - size
    assert [o["parallel"] for o in p["options"]] == [1, 2, 4, 8]
    for o in p["options"]:
        assert o["context_tokens"] == room // (256 * o["parallel"]) // 256 * 256
        assert o["memory_bytes"] == size + MIB + 256 * o["parallel"] * o["context_tokens"] <= 20 * MIB
    assert p["result"] == "fits" and p["serving"] == {**p["options"][1], "memory_basis": "estimated"}
    assert plan(str(tmp_path), ["m.gguf"], budget_bytes=1000 * MIB)["serving"]["context_tokens"] == 100_000 // 256 * 256, "not over the model"
    assert plan(str(tmp_path), ["m.gguf"], budget_bytes=1000 * MIB, max_context=512)["serving"]["context_tokens"] == 512
    p = plan(str(tmp_path), ["m.gguf"], free_bytes=100, allowance_bytes=0)
    assert (p["budget_bytes"], p["result"], p["serving"]) == (80, "does_not_fit", None)


def test_an_unknown_fact_gives_no_plan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    file_of(tmp_path, "m.gguf", gguf())
    p = plan(str(tmp_path), ["m.gguf"], budget_bytes=10**9)
    assert (p["result"], p["missing"], p["options"], p["serving"]) == ("unknown", ["cache_size"], [], None)
    monkeypatch.setattr(planning.machine, "free_memory", lambda: None)
    assert plan(str(tmp_path), ["m.gguf"])["missing"] == ["cache_size", "free_memory"]


def test_sizing_a_sharded_model_requires_every_weight_file(tmp_path: Path) -> None:
    first = file_of(tmp_path, "split-00001-of-00002.gguf", gguf(more={**SHAPE, "split.count": 2, "split.no": 0}))
    second = file_of(tmp_path, "split-00002-of-00002.gguf", gguf(tail=b"invented body", more={"split.count": 2, "split.no": 1}))
    budget = first["size_bytes"] + second["size_bytes"] + 256 * 256
    names = [first["path"], second["path"]]
    wanted = {"parallel": 1, "context_tokens": 256, "memory_bytes": budget, "memory_basis": "estimated"}
    p = plan(str(tmp_path), names, budget_bytes=budget, max_context=256, allowance_bytes=0, free_bytes=budget)
    assert (p["architecture"], p["weights_bytes"], p["serving"]) == ("synthetic", budget - 256 * 256, wanted)
    assert plan(str(tmp_path), names, budget_bytes=budget - 1, max_context=256, allowance_bytes=0)["result"] == "does_not_fit"
    assert plan(str(tmp_path), names[:1], budget_bytes=budget)["missing"] == ["weight_shards"]
    assert plan(str(tmp_path), names[:1] * 2, budget_bytes=budget)["missing"] == ["weight_shards"]
    for header in (b"not GGUF", gguf(more={"split.count": 2, "split.no": 0}), gguf(more={"split.count": 3, "split.no": 1})):
        (tmp_path / second["path"]).write_bytes(header)
        p = plan(str(tmp_path), names, budget_bytes=budget)
        assert (p["result"], p["missing"], p["options"]) == ("unknown", ["weight_shards"], [])


def test_a_context_cap_does_not_replace_missing_architecture_metadata(tmp_path: Path) -> None:
    file_of(tmp_path, "m.gguf", gguf(context=0, more=SHAPE))
    p = plan(str(tmp_path), ["m.gguf"], budget_bytes=10**9, max_context=1024)
    assert (p["result"], p["missing"], p["serving"]) == ("unknown", ["context"], None)


def test_the_command_ends_with_what_it_found(tmp_path: Path) -> None:
    file_of(tmp_path, "m.gguf", gguf(more=SHAPE))
    file_of(tmp_path, "n.gguf", gguf())
    assert run("plan", tmp_path, "m.gguf", "--memory-bytes", 10**9)[0] == 0
    assert run("plan", tmp_path, "m.gguf", "--memory-bytes", 10**9, "--allowance-bytes", 0)[1]["allowance_bytes"] == 0
    assert run("plan", tmp_path, "m.gguf", "--memory-bytes", 5)[0] == 1
    assert run("plan", tmp_path, "n.gguf", "--memory-bytes", 10**9)[0] == 6
    for bad in (["--parallel", "0"], ["--parallel", "65"], ["--parallel", "²"], ["--memory-bytes", "0"], ["--max-context", "5"], ["--memory-bytes", "-1"]):
        assert run("plan", tmp_path, "m.gguf", *bad)[0] == 2, bad
    assert run("plan", tmp_path, "none.gguf")[0] == 3


def test_the_limit_of_a_container_counts_as_the_memory_that_is_free(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def group(folder: str, **files: str) -> None:
        (tmp_path / folder).mkdir(parents=True, exist_ok=True)
        for k, v in files.items():
            (tmp_path / folder / f"memory.{k}").write_text(v)

    own = tmp_path / "own"
    own.write_text("0::/a/b\n")
    room = lambda: machine.group_room(tmp_path, own)
    assert room() is None
    group("a/b", max="max\n", current="10\n")
    assert room() is None
    group("a", max="1000\n", current="700\n", stat="active_file 5\ninactive_file 100\n")
    assert room() == 400, "the limit of the level above"
    group("a/b", max="50\n")
    assert room() == 40
    group("a/b", current="90\n")
    assert room() == 0
    own.write_text("4:memory:/x\n0::/\n")
    group("memory/x", limit_in_bytes="500\n", usage_in_bytes="300\n", stat="total_inactive_file 50\n")
    assert room() == 250
    monkeypatch.setattr(machine, "_available", lambda: 100)
    monkeypatch.setattr(machine, "group_room", lambda: 60)
    assert machine.free_memory() == 60
    monkeypatch.setattr(machine, "group_room", lambda: None)
    assert machine.free_memory() == 100
