from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.options import OptionError, parse
from dsi_intelligence.entrypoints import cli


def run(*argv: str) -> tuple[int, str, str]:
    out: list[str] = []
    err: list[str] = []
    return cli.main(argv, cli.IO(out.append, err.append)), "".join(out), "".join(err)


def test_help_lists_every_command_and_shows_one() -> None:
    code, out, _ = run("help")
    assert code == 0 and "  status  " in out
    assert run()[0] == 2
    code, out, _ = run("help", "status")
    assert code == 0 and out.startswith("dsi-intelligence status\n\n") and run("status", "--help") == (code, out, "")


def test_a_refused_argument_is_never_repeated() -> None:
    key = "ghp_" + "a" * 36
    for argv in ((key,), ("help", key), ("status", key), ("status", f"--{key}"), ("status", f"--{key}=x")):
        code, out, err = run(*argv)
        assert code == 2 and key not in out + err, argv
    assert "did you mean: status" in run("statsu")[2]


def test_status_names_what_is_missing(tmp_path: Path, repo, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DSI_HOME", str(tmp_path / "home"))
    code, out, _ = run("status")
    r = json.loads(out)
    assert code == 0 and r["authority"] == "unavailable" and r["model"] == "none qualified" and r["hosted_fallback"] == "disabled"
    assert not (tmp_path / "home").exists(), "a report creates nothing"
    (tmp_path / "home" / "research").mkdir(parents=True, mode=0o755)
    code, out, _ = run("status")
    assert code == 3 and json.loads(out)["private_state"]["readable_by_others"] == ["research"]
    monkeypatch.setenv("DSI_HOME", str(repo.dir / "x"))
    code, out, _ = run("status")
    assert code == 3 and json.loads(out)["private_state"]["reason"] == "state_dir_inside_checkout"


def test_an_internal_error_does_not_show_its_text(monkeypatch: pytest.MonkeyPatch) -> None:
    from dsi_intelligence.entrypoints import command

    def broken(*_: object) -> int:
        raise ValueError("private words")

    monkeypatch.setattr(command, "run", broken)
    code, _, err = run("status")
    assert code == 70 and "ValueError" in err and "private words" not in err

    def refused(*_: object) -> int:
        raise DsiError("drift", "index_corrupt")

    monkeypatch.setattr(command, "run", refused)
    assert run("status") == (4, "", "drift: index_corrupt\n")


def test_options_are_strict() -> None:
    kinds = {"at": "text", "all": "flag", "id": "many"}
    assert parse(["--at", "x", "--id=a", "--id", "b", "--all"], kinds) == ({"at": "x", "id": ["a", "b"], "all": True}, [])
    assert parse(["a", "--", "--all"], kinds, positionals=True) == ({}, ["a", "--all"])
    for bad in (["--at"], ["--at", "--all"], ["--all=1"], ["--other"], ["-a"], ["word"]):
        with pytest.raises(OptionError):
            parse(bad, kinds)


def test_the_installed_command_starts_without_node() -> None:
    r = subprocess.run([sys.executable, "-m", "dsi_intelligence", "--version"], capture_output=True, text=True, env={"PATH": "/nonexistent"}, check=False)
    assert r.returncode == 0 and r.stdout.startswith("dsi-intelligence 0.1.0 (Python 3.")


def test_help_keeps_the_options_of_one_form_together() -> None:
    from types import SimpleNamespace

    text = cli._usage(SimpleNamespace(NAME="x", SUMMARY="Does: x a [--b | --c FILE] | x d"))  # type: ignore[arg-type]
    assert text == "dsi-intelligence x\n\nDoes\n\n  x a [--b | --c FILE]\n  x d\n"
