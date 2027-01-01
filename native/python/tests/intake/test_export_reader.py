from pathlib import Path

from intake.intake_support import refused

from dsi_intelligence.intake.command import _read_export


def test_disk_export_is_bounded_before_the_importer_sees_its_bytes(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_bytes(b"abc")
    (tmp_path / "b.txt").write_bytes(b"xyz")
    assert _read_export(tmp_path, max_member_bytes=3, max_total_bytes=6) == {"a.txt": b"abc", "b.txt": b"xyz"}
    with refused("bundle_too_large"):
        _read_export(tmp_path, max_member_bytes=2)
    with refused("bundle_too_large"):
        _read_export(tmp_path, max_total_bytes=5)
