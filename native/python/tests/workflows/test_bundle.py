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


def test_status_refuses_a_selected_file_replaced_after_it_was_read(tmp_path, monkeypatch):
    files = fixture_files()
    id = bundle.save(tmp_path, files)
    replacement = tmp_path / "replacement"
    replacement.write_bytes(files["report.json"])
    stream = bundle._stream

    def replace_before_finishing(dirfd, name, *args, **kwargs):
        found = stream(dirfd, name, *args, **kwargs)
        if name == "request.json":
            os.replace(replacement, tmp_path / id / "report.json")
        return found

    monkeypatch.setattr(bundle, "_stream", replace_before_finishing)
    with pytest.raises(DsiError, match="snapshot_changed"):
        bundle.read_selected(tmp_path, id, {"report.json"})


@pytest.mark.parametrize(("damage", "reason"), [
    ("corrupt", "member_digest"),
    ("missing", "missing_member"),
    ("unexpected", "unexpected_member"),
    ("oversized", "member_length"),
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


def test_memory_exhaustion_returns_a_typed_error_and_no_selected_payload(tmp_path, monkeypatch):
    id = bundle.save(tmp_path, fixture_files())
    real_read = os.read

    def exhausted(fd, size):
        if size == bundle.CHUNK:
            raise MemoryError
        return real_read(fd, size)

    with monkeypatch.context() as patch:
        patch.setattr(os, "read", exhausted)
        with pytest.raises(DsiError, match="bundle_memory_exhausted"):
            bundle.read_selected(tmp_path, id, {"report.json"})
    assert bundle.read_selected(tmp_path, id, {"report.json"}).files == {"report.json": b"{}\n"}


def test_a_rehashed_noncanonical_manifest_is_rejected_before_streaming_members(tmp_path, monkeypatch):
    from dsi_intelligence.core.canonical import sha256

    id = bundle.save(tmp_path, fixture_files())
    directory = tmp_path / id
    marker = directory / bundle.MANIFEST
    changed = b" " + marker.read_bytes()
    marker.chmod(0o600)
    marker.write_bytes(changed)
    renamed = directory.rename(tmp_path / sha256(changed))
    real_read = os.read

    def manifest_only(fd, size):
        assert size < bundle.CHUNK
        return real_read(fd, size)

    monkeypatch.setattr(os, "read", manifest_only)
    with pytest.raises(DsiError, match="manifest_noncanonical"):
        bundle.read_selected(tmp_path, renamed.name, {"report.json"})


def test_four_status_readers_fit_with_less_address_space_than_one_cohort(tmp_path):
    import subprocess
    import sys

    if not sys.platform.startswith("linux"):
        pytest.skip("address-space limit uses Linux /proc")
    files = fixture_files()
    files["cohort.json"] = b"x" * (64 * 1024 * 1024)
    id = bundle.save(tmp_path, files)
    script = """
import os
import resource
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.workflows import bundle

root, identity = Path(sys.argv[1]), sys.argv[2]
with ThreadPoolExecutor(max_workers=4) as readers:
    ready, read = threading.Barrier(5), threading.Event()
    def verify():
        ready.wait(timeout=10)
        assert read.wait(timeout=10)
        return bundle.read_selected(root, identity, {"report.json"}).files
    waiting = [readers.submit(verify) for _ in range(4)]
    ready.wait(timeout=10)
    pages = int(Path("/proc/self/statm").read_text().split()[0])
    limit = pages * os.sysconf("SC_PAGE_SIZE") + 16 * 1024 * 1024
    resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    read.set()
    assert [f.result(timeout=30) for f in waiting] == [{"report.json": b"{}\\n"}] * 4
    try:
        bundle.read(root, identity)
    except DsiError as error:
        assert error.code == "bundle_memory_exhausted", error
    else:
        raise AssertionError("full read exceeded the configured ceiling")
"""
    subprocess.run([sys.executable, "-c", script, str(tmp_path), id], check=True, timeout=45)
