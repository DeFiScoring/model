from __future__ import annotations

import os
import struct
from pathlib import Path
from typing import Any

import pytest
from model_registry.registry_support import TEMPLATE, Shelf, file_of, gguf

from dsi_intelligence.core.canonical import sha256
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.model_registry import files
from dsi_intelligence.model_registry.files import check_files, describe, read_owned


def test_only_the_exact_bytes_pass(tmp_path: Path) -> None:
    f = file_of(tmp_path, "a/b.bin", b"12345")
    assert check_files(str(tmp_path), [f]).problems == ()
    assert check_files(str(tmp_path), [{**f, "size_bytes": 4}]).problems == ("size_differs",)
    (tmp_path / "a/b.bin").write_bytes(b"12346")
    assert check_files(str(tmp_path), [f]).problems == ("digest_differs",)
    (tmp_path / "a/b.bin").unlink()
    assert check_files(str(tmp_path), [f]).problems == ("file_missing_or_link",)


def test_no_step_of_the_way_may_be_a_link(tmp_path: Path) -> None:
    root, away = tmp_path / "root", tmp_path / "away"
    f = file_of(away, "w.bin", b"x")
    root.mkdir()
    (root / "w.bin").symlink_to(away / "w.bin")
    (root / "dir").symlink_to(away)
    (tmp_path / "alias").symlink_to(away)
    assert check_files(str(root), [f]).problems == ("file_missing_or_link",)
    assert check_files(str(root), [{**f, "path": "dir/w.bin"}]).problems == ("file_missing_or_link",)
    assert check_files(str(tmp_path / "alias"), [f]).problems == ("root_missing_or_link",)
    assert check_files("relative", [f]).problems == ("root_not_absolute",)
    # A link that stays inside the folder is refused too: it can be turned at any time.
    file_of(root, "real.bin", b"x")
    (root / "inner.bin").symlink_to("real.bin")
    assert check_files(str(root), [{**f, "path": "inner.bin"}]).problems == ("file_missing_or_link",)


def test_a_pipe_a_folder_and_a_file_that_others_can_write_are_refused(tmp_path: Path) -> None:
    f = file_of(tmp_path, "w.bin", b"x")
    (tmp_path / "w.bin").chmod(0o666)
    os.mkfifo(tmp_path / "pipe")
    (tmp_path / "dir").mkdir()
    assert check_files(str(tmp_path), [f]).problems == ("writable_by_others",)
    assert check_files(str(tmp_path), [{**f, "path": "pipe"}]).problems == ("not_a_file",)
    assert check_files(str(tmp_path), [{**f, "path": "dir"}]).problems == ("not_a_file",)


def test_a_folder_that_the_server_reads_whole_may_hold_nothing_else(tmp_path: Path) -> None:
    f = file_of(tmp_path, "model.safetensors", b"x")
    assert check_files(str(tmp_path), [f], exact=True).problems == ()
    file_of(tmp_path, "modeling_x.py", b"print()")
    assert (check_files(str(tmp_path), [f], exact=True).problems, check_files(str(tmp_path), [f]).problems) == (("unlisted_file",), ())
    (tmp_path / "modeling_x.py").unlink()
    (tmp_path / "more").symlink_to(tmp_path)
    assert check_files(str(tmp_path), [f], exact=True).problems == ("unlisted_file",)


def test_a_file_that_changes_after_the_check_is_noticed(tmp_path: Path) -> None:
    f = file_of(tmp_path, "w.bin", b"x")
    checked = check_files(str(tmp_path), [f])
    assert checked.unchanged()
    # The same bytes in another file count as another file.
    (tmp_path / "new").write_bytes(b"x")
    os.replace(tmp_path / "new", tmp_path / "w.bin")
    assert not checked.unchanged()


def test_a_file_that_changes_during_the_check_does_not_pass(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    f, real = file_of(tmp_path, "w.bin", b"x"), files.hashlib.file_digest

    def slow(h: Any, name: str) -> Any:
        d = real(h, name)
        os.utime(tmp_path / "w.bin", ns=(1, 1))
        return d

    monkeypatch.setattr(files.hashlib, "file_digest", slow)
    assert check_files(str(tmp_path), [f]).problems == ("changed_while_reading",)


def test_describe_reads_what_the_file_says_and_leaves_the_rest_unknown(tmp_path: Path) -> None:
    data = gguf()
    file_of(tmp_path, "tiny.gguf", data)
    assert describe(str(tmp_path), ["tiny.gguf"], "gguf") == {
        "format": "gguf", "files": [{"path": "tiny.gguf", "size_bytes": len(data), "sha256": sha256(data)}], "template_sha256": sha256(TEMPLATE),
        "max_context_tokens": 4096, "quantization": {"label": "Q4_K_M", "bits": 4},
    }
    file_of(tmp_path, "other.gguf", gguf(template=None, file_type=999))
    r = describe(str(tmp_path), ["other.gguf"], "gguf")
    assert (r["template_sha256"], r["quantization"]) == (None, {"label": None, "bits": None})


@pytest.mark.parametrize("data", [
    b"", b"GGUF", b"GGML" + gguf()[4:], b"GGUF" + struct.pack("<IQQ", 9, 0, 0), b"GGUF" + struct.pack("<IQQ", 3, 0, 2**60),
    b"GGUF" + struct.pack("<IQQ", 3, 0, 1) + struct.pack("<Q", 2**62), gguf()[:100], b"GGUF" + struct.pack("<IQQ", 3, 0, 1) + struct.pack("<Q", 1) + b"a" + struct.pack("<I", 77),
    b"GGUF" + struct.pack("<IQQ", 3, 0, 1) + struct.pack("<Q", 1) + b"a" + struct.pack("<IIQ", 9, 8, 2**63),
])
def test_a_broken_header_is_refused_and_never_believed(tmp_path: Path, data: bytes) -> None:
    file_of(tmp_path, "x.gguf", data)
    with pytest.raises(DsiError) as e:
        describe(str(tmp_path), ["x.gguf"], "gguf")
    assert e.value.code == "model_header_malformed"


def test_every_cut_of_a_header_is_refused(tmp_path: Path) -> None:
    whole = gguf(tail=b"")
    for n in range(len(whole)):
        file_of(tmp_path, "x.gguf", whole[:n])
        with pytest.raises(DsiError):
            describe(str(tmp_path), ["x.gguf"], "gguf")


def test_a_file_that_picks_programs_belongs_to_its_owner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    f = tmp_path / "places.json"
    f.write_text("{}")
    f.chmod(0o600)
    assert read_owned(str(f)) == b"{}"
    f.chmod(0o620)
    with pytest.raises(DsiError) as e:
        read_owned(str(f))
    assert e.value.code == "file_not_owned"
    (tmp_path / "link").symlink_to(f)
    with pytest.raises(DsiError) as e:
        read_owned(str(tmp_path / "link"))
    assert e.value.code == "input_unreadable"
    f.chmod(0o600)
    monkeypatch.setattr(files.os, "geteuid", lambda: os.getuid() + 1)
    with pytest.raises(DsiError) as e:
        read_owned(str(f))
    assert e.value.code == "file_not_owned"


def test_the_header_has_to_agree_with_the_manifest(tmp_path: Path) -> None:
    s = Shelf(tmp_path)
    s.weights["files"] = [file_of(s.models, "tiny/tiny.gguf", gguf(template="other", context=8192, file_type=7))]
    s.sync()
    r = s.open()
    assert r.file_problems(r.find("triage-tiny")) == [
        "weights:template_sha256_differs_from_file", "weights:max_context_tokens_differs_from_file", "weights:quantization_differs_from_file",
    ]


def test_a_link_in_the_path_to_the_model_or_runtime_root_is_refused(tmp_path: Path) -> None:
    real = tmp_path / "installed"
    model_root = real / "weights"
    runtime_root = real / "runtime"
    model = file_of(model_root, "model.gguf", b"synthetic weights")
    program = file_of(runtime_root, "llama-server", b"synthetic runtime")
    alias = tmp_path / "alias"
    alias.symlink_to(real)

    assert check_files(str(model_root), [model]).problems == ()
    assert check_files(str(runtime_root), [program]).problems == ()
    assert check_files(str(alias / "weights"), [model]).problems == ("root_missing_or_link",)
    assert check_files(str(alias / "runtime"), [program]).problems == ("root_missing_or_link",)


def test_an_owned_catalogue_through_a_link_is_refused(tmp_path: Path) -> None:
    file_of(tmp_path, "real/catalogue.json", b"{}")
    (tmp_path / "alias").symlink_to(tmp_path / "real")
    with pytest.raises(DsiError, match="input_unreadable"):
        read_owned(str(tmp_path / "alias" / "catalogue.json"))


def test_an_owned_catalogue_that_changes_while_reading_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    file_of(tmp_path, "catalogue.json", b"{}")
    path = tmp_path / "catalogue.json"
    real_stat = files.os.fstat
    stamps = 0

    def changing_stat(fd: int) -> os.stat_result:
        nonlocal stamps
        stamp = real_stat(fd)
        stamps += 1
        if stamps == 1:
            os.utime(path, ns=(1, 1))
        return stamp

    monkeypatch.setattr(files.os, "fstat", changing_stat)
    with pytest.raises(DsiError, match="input_changed_while_reading"):
        read_owned(str(path))
