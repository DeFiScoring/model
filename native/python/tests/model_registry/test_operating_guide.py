"""The guide of the operator names only commands and options that exist."""

from __future__ import annotations

import re
from pathlib import Path

from model_registry.registry_support import Shelf

import dsi_intelligence.model_registry as package
from dsi_intelligence.entrypoints import cli
from dsi_intelligence.model_registry.documents import Catalogue

GUIDE = (Path(package.__file__).parent / "OPERATING.md").read_text("utf-8")


def help_of(name: str) -> str:
    out: list[str] = []
    assert cli.main(["help", name], cli.IO(out.append, out.append)) == 0
    return "".join(out)


def test_every_command_and_option_of_the_guide_exists() -> None:
    lines = re.findall(r"dsi-intelligence ([a-z]+) ([a-z]+)([^\n`]*)", GUIDE)
    assert len(lines) == 11
    for name, verb, rest in lines:
        text = help_of(name)
        assert re.search(rf"\b{verb}\b", text), f"{name} {verb}"
        for option in re.findall(r"--[a-z-]+", rest):
            assert option in text, f"{name} {verb} {option}"
    for option in ("--request-ms", "--startup-ms", "--total-ms", "--min-version"):
        assert option in GUIDE and option in help_of("trial")


def test_going_back_needs_a_higher_version_and_keeps_the_identity(tmp_path: Path) -> None:
    s = Shelf(tmp_path)
    old, s.version = Catalogue(s.catalogue()), 7
    new = Catalogue(s.catalogue())
    assert new.version > old.version and [*new.by["profiles"]] == [*old.by["profiles"]]
