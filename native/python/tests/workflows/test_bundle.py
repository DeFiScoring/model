import os
from pathlib import Path

import pytest

from dsi_intelligence.core.cancel import CancelToken
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.workflows import bundle


def fixture_files() -> dict[str, bytes]:
    return {name: b"{}\n" for name in bundle.NAMES if name not in ("calculation.ndjson", "specialist.json")} | {
        "cohort.json": b"x" * (2 * 1024 * 1024),
    }


def test_status_read_never_materializes_the_cohort(tmp_path, monkeypatch):
    files = fixture_files()
    id = bundle.save(tmp_path, files)

    def unexpected(path):
        pytest.fail(f"whole-file read of {path.name}")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_bytes", unexpected)
        snapshot = bundle.read_selected(tmp_path, id, {"report.json"})
    assert snapshot.files == {"report.json": files["report.json"]}
    assert snapshot.entries["cohort.json"]["bytes"] == len(files["cohort.json"])
    assert bundle.read(tmp_path, id) == files


def test_cancelled_verification_of_an_unrequested_member_returns_no_report(tmp_path, monkeypatch):
    id = bundle.save(tmp_path, fixture_files())
    token = CancelToken()
    read = os.read

    def stop_after_chunk(fd, size):
        data = read(fd, size)
        if size == bundle.CHUNK:
            token.cancel()
        return data

    monkeypatch.setattr(os, "read", stop_after_chunk)
    with pytest.raises(DsiError, match="bundle_verification_cancelled"):
        bundle.read_selected(tmp_path, id, {"report.json"}, signal=token)


@pytest.mark.parametrize(("damage", "reason"), [
    ("corrupt", "member_digest"),
    ("missing", "missing_member"),
    ("unexpected", "unexpected_member"),
    ("oversized", "bundle_too_large"),
    ("symlink", "member_type"),
])
def test_status_refuses_damage_in_unselected_members(tmp_path, damage, reason):
    id = bundle.save(tmp_path, fixture_files())
    directory = tmp_path / id
    input_file = directory / "cohort.json"
    if damage == "missing":
        input_file.unlink()
    elif damage == "unexpected":
        (directory / "unknown.json").touch()
    elif damage == "symlink":
        input_file.unlink()
        input_file.symlink_to(directory / "report.json")
    else:
        input_file.chmod(0o600)
        with input_file.open("r+b") as f:
            if damage == "corrupt":
                f.write(b"y")
            else:
                f.truncate(128 * 1024 * 1024)
    with pytest.raises(DsiError, match=reason):
        bundle.read_selected(tmp_path, id, {"report.json"})


def test_manifest_limit_applies_before_any_member_is_opened(tmp_path, monkeypatch):
    id = bundle.save(tmp_path, fixture_files())
    manifest_path = tmp_path / id / bundle.MANIFEST
    manifest_path.chmod(0o600)
    with manifest_path.open("r+b") as f:
        f.truncate(1024 * 1024)

    def unexpected(*_args):
        pytest.fail("an oversized manifest was read")

    monkeypatch.setattr(os, "read", unexpected)
    with pytest.raises(DsiError, match="bundle_too_large"):
        bundle.read_selected(tmp_path, id, {"report.json"})
