"""Lossless near-duplicate detection and all-or-nothing resource limits."""

from itertools import combinations, pairwise
from random import Random

import pytest

from dsi_intelligence.core.canonical import u16
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.datasets import near


def exhaustive(texts, threshold):
    groups = {}
    for key in sorted(texts, key=u16):
        runs = near.runs_of(texts[key])
        if runs:
            groups.setdefault(runs, []).append(key)
    matches = [(a, b, 100) for ids in groups.values() for a, b in pairwise(ids)]
    for (a, ids), (b, other) in combinations(groups.items(), 2):
        share = 100 * len(a & b) // min(len(a), len(b))
        if share >= threshold:
            matches.append((ids[0], other[0], share))
    return sorted(matches, key=lambda match: (u16(match[0]), u16(match[1])))


def test_scan_refuses_required_output_that_exceeds_budget():
    texts = {str(i): f"this common template goes here with the label {chr(0x410+i)}" for i in range(10)}
    stats = near.ScanStats()
    with pytest.raises(DsiError, match=r"near_scan_incomplete.*matches"):
        near.near_duplicates(texts, limits=near.ScanLimits(max_matches=3), stats=stats)
    assert stats.matches == 3


def test_exact_order_and_percent_match_an_exhaustive_oracle():
    rng = Random(292)
    base = "la réserve ﬁxe garantit les intérêts selon les règles marchés renouvelés".split()
    texts = {"prefix": " ".join(base[:6]), "emoji.😀": " ".join(base), "accent.é": " ".join(base).upper(), "numeric": "1 22 333"}
    for index in range(80):
        sample = base[:]
        for _ in range(index % 6):
            sample[rng.randrange(len(sample))] = rng.choice(("esperanza", "échange", "آخر", "断層", "2026"))
        texts[f"sample.{index}"] = " ".join(sample)
    shuffled = list(texts.items())
    rng.shuffle(shuffled)
    for threshold in (1, 39, 59, 60, 61, 99, 100):
        assert near.near_duplicates(dict(shuffled), limit=threshold) == exhaustive(texts, threshold)


def test_interrupted_scan_raises_before_returning_a_partial_result():
    texts = {str(i): "one two three four five" for i in range(100)}
    checks = 0

    def cancelled():
        nonlocal checks
        checks += 1
        return checks > len(texts) + 2

    with pytest.raises(DsiError, match=r"near_scan_incomplete.*cancelled"):
        near.near_duplicates(texts, cancelled=cancelled)


def test_work_budget_refuses_large_postings_even_if_output_budget_is_free():
    texts = {str(i): f"this common template goes here with the label {chr(0x410+i)}" for i in range(10)}
    stats = near.ScanStats()
    with pytest.raises(DsiError, match=r"near_scan_incomplete.*work"):
        near.near_duplicates(texts, limits=near.ScanLimits(max_work=5), stats=stats)
    assert stats.comparisons == stats.matches == 0


def test_long_runs_are_charged_to_the_index_before_being_kept():
    texts = {"synthetic": "longword " * 4 + "x" * 100}
    with pytest.raises(DsiError, match=r"near_scan_incomplete.*index"):
        near.near_duplicates(texts, limits=near.ScanLimits(max_index_chars=40))


def test_verbatim_copies_share_normalization_but_each_row_counts_toward_the_input_limit(monkeypatch):
    template = "Reserve factors can move when the oracle changes."
    texts = {f"doc.{i:02}": template for i in range(10)}
    texts["variant"] = template.upper()
    expected = exhaustive(texts, 60)
    scanned = []
    original = near.runs_of

    def record(text):
        scanned.append(text)
        return original(text)

    monkeypatch.setattr(near, "runs_of", record)
    assert near.near_duplicates(dict(reversed(list(texts.items())))) == expected
    assert scanned == [template, template.upper()]
    with pytest.raises(DsiError, match=r"near_scan_incomplete.*text"):
        near.near_duplicates(texts, limits=near.ScanLimits(max_chars=len(template) * 2))
