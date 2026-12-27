from __future__ import annotations

import itertools
from collections.abc import Callable
from pathlib import Path

import pytest
from approvals.approval_support import BIN, Rust, StandIn, World

rust = pytest.param(Rust, id="rust", marks=pytest.mark.skipif(not BIN, reason="set DSI_AUTHORITY_BIN to the built dsi-authority"))


@pytest.fixture(params=[pytest.param(StandIn, id="stand-in"), rust])
def worlds(request: pytest.FixtureRequest, tmp_path: Path) -> Callable[..., World]:
    """Each call gives a new authority: the stand-in, or the real program."""
    number = itertools.count()

    def make(**o: object) -> World:
        root = tmp_path / f"authority-{next(number)}"
        root.mkdir()
        return request.param(root, **o)

    return make


@pytest.fixture
def world(worlds: Callable[..., World]) -> World:
    return worlds()
