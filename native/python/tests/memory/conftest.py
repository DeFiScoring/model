from __future__ import annotations

import itertools
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest
from memory.memory_support import setup


@pytest.fixture
def world(tmp_path: Path) -> Callable[..., SimpleNamespace]:
    """Each call gives a memory in new directories."""
    number = itertools.count()
    return lambda **o: setup(o.pop("base", tmp_path / f"w{next(number)}"), **o)
