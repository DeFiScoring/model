from __future__ import annotations

from typing import Any

import pytest

from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.knowledge.release.exclusion import exclusion_list


@pytest.mark.parametrize("values", ["src_heldout", b"src", [1], [None], ["a", ["b"]]])
@pytest.mark.parametrize("name", ["ids", "digests", "families"])
def test_a_list_that_would_exclude_nothing_is_refused(name: str, values: Any) -> None:
    with pytest.raises(DsiError, match="exclusion_malformed"):
        exclusion_list(version="v1", **{name: values})
