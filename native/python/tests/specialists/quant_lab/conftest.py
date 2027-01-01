"""Rebind exact observation identities when a regression deliberately changes its synthetic tape."""

from __future__ import annotations

import pytest

from dsi_intelligence.datasets.facts import observation_id


@pytest.fixture()
def reidentify_rows():
    return _reidentify


def _reidentify(rows):
    ids = {}
    for row in rows:
        prior = row["id"]
        if row["correction_of"] in ids:
            row["correction_of"] = ids[row["correction_of"]]
        row["id"] = observation_id(row)
        ids[prior] = row["id"]
