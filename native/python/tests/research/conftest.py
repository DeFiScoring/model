from __future__ import annotations

import itertools
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest
from research.maintenance_support import World
from research.research_support import queue


@pytest.fixture
def queues(tmp_path: Path) -> Callable[..., SimpleNamespace]:
    """Each call gives a queue in new directories, or in base."""
    number = itertools.count()
    return lambda **o: queue(o.pop("base", tmp_path / f"q{next(number)}"), **o)


@pytest.fixture
def worlds(tmp_path: Path) -> Callable[[], World]:
    """Each call gives a checkout, a memory and inputs in new directories."""
    number = itertools.count()
    return lambda: World(tmp_path / f"world{next(number)}")
