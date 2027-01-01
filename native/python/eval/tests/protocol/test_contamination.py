"""Overlap between splits, leaks into a corpus, and the assignment of splits."""

import json
import re
import unittest
from collections import defaultdict

from dsi_eval.core.canonical import sealed
from dsi_eval.protocol.contamination import code_windows, normalise, scan, skeleton
from dsi_eval.protocol.split import assign_splits, components
from dsi_eval.protocol.suite import development_records, suite

from .helpers import EARLY, LATE, case, codes, words


def pair(a, b):
    return codes(scan(cases=[case("a", "development", **a), case("b", "heldout", **b)]))


class Cases(unittest.TestCase):
    def test_independent_cases_scan_clean_and_an_empty_suite_does_not(self):
        report = scan(cases=[case("a", "development"), case("b", "heldout")])
        self.assertIs(report["clean"], True)
        self.assertTrue(sealed(report))
        self.assertEqual(codes(scan(cases=[])), ["input_invalid"])
        self.assertEqual(codes(scan(cases=[case("a", "development", as_of="2026-02-31T00:00:00Z")])), ["input_invalid"])

    def test_scan_time_is_sealed_when_supplied_and_invalid_dates_block(self):
        cases = [case("a", "development"), case("b", "heldout")]
        report = scan(cases=cases, scanned_at=LATE)
        self.assertEqual(report["scanned_at"], LATE)
        self.assertTrue(report["clean"])
        self.assertTrue(sealed(report))
        invalid = scan(cases=cases, scanned_at="2026-02-31T00:00:00Z")
        self.assertFalse(invalid["clean"])
        self.assertEqual(codes(invalid), ["input_invalid"])

    def test_copies_across_splits_are_found(self):
        code = "export function pageCount(total, size) {\n  return Math.floor(total / size) + 1;\n}\n"
        renamed = "// tidy\nexport function nPages(count, per) { return Math.floor(count / per) + 7; }"
        self.assertEqual(skeleton(code), skeleton(renamed))
        self.assertEqual(pair({"text": "same text here"}, {"text": "same text here"}), ["exact_duplicate"])
        self.assertEqual(pair({"text": "Same  text, here!"}, {"text": "same text here"}), ["normalized_duplicate"])
        self.assertEqual(pair({"code": [code], "text": "alpha"}, {"code": [renamed], "text": "beta"}), ["renamed_duplicate"])
        long = "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen"
        self.assertEqual(pair({"text": long}, {"text": f"{long} seventeen"}), ["near_duplicate"])

    def test_siblings_and_time_order(self):
        def siblings(**over):
            return codes(scan(cases=[case("a", "development", **over), case("b", "heldout", **over, text="entirely different words for this one")]))

        self.assertEqual(siblings(family="f"), ["shared_family"])
        self.assertEqual(siblings(root_cause="f"), ["shared_root_cause"])
        self.assertEqual(siblings(lineage="f"), ["shared_lineage"])
        self.assertEqual(siblings(as_of=EARLY), ["temporal_order"])

    def test_disguised_siblings_are_found(self):
        long, body = words("base"), "export function f(a, b) { const c = a * b; if (c > 9) return c - a; return c + b; }"
        other = "export const g = (xs) => xs.filter((x) => x.ok).map((x) => x.id);"
        self.assertEqual(pair({"text": long}, {"text": f"{words('p')} {long} {words('q')}"}), ["near_duplicate"])
        self.assertEqual(pair({"text": "same text over here"}, {"text": "s\u0430me text \u043ever h\u0435re"}), ["normalized_duplicate"])
        self.assertEqual(pair({"code": [body, other]}, {"code": [other.replace("xs", "rows"), body.replace(";", "", 1)]}), ["renamed_duplicate"])
        self.assertEqual(pair({"code": [body]}, {"code": [f"{other}\n{re.sub(r'\bc\b', 'zz', body)}"]}), ["renamed_duplicate"])
        self.assertEqual(pair({"family": "fam X"}, {"family": "Fam  x "}), ["shared_family"])
        self.assertEqual(pair({"prompt": long}, {"prompt": f"{long} again"}), ["shared_prompt"])
        self.assertEqual(pair({"code": "text"}, {}), ["input_invalid"])

    def test_every_real_sibling_pair_is_caught_after_relabelling(self):
        families, pairs = defaultdict(list), 0
        for c in development_records():
            families[c["family"]].append(c)

        def relabel(c, split, n):
            return {**c, "split": split, "family": f"f{n}", "root_cause": f"r{n}", "lineage": f"l{n}", "as_of": LATE if split == "heldout" else EARLY}

        for first, *others in families.values():
            for other in others:
                self.assertFalse(scan(cases=[relabel(first, "development", 1), relabel(other, "heldout", 2)])["clean"], other["id"])
                pairs += 1
        self.assertEqual(pairs, 36)

    def test_a_scan_that_could_not_look_is_not_clean(self):
        cases = [case("a", "development"), case("b", "heldout")]
        for over in (
            {"corpora": None},
            {"corpora": [{"id": "c", "text": " "}]},
            {"corpora": [{"id": "c"}]},
            {"corpora": "text"},
            {"answers": [{"id": "a"}]},
            {"answers": [{"id": "zz", "type": "json", "expected": {}}]},
            {"answers": [None]},
            {"answers": [{"id": ["a"], "type": "json", "expected": {"v": 1}}]},
        ):
            self.assertEqual(codes(scan(cases=cases, **over)), ["input_invalid"], over)
        for bad in (None, 5, "cases", [None], [{}], [{**cases[0], "id": ["a"]}], [{**cases[0], "text": 5}]):
            self.assertIn("input_invalid", codes(scan(cases=bad)))

    def test_text_without_ascii_words_is_compared_too(self):
        self.assertNotEqual(normalise("\u4f60\u597d \u4e16\u754c"), "")
        self.assertEqual(pair({"text": "\u4f60\u597d \u4e16\u754c"}, {"text": "\u4f60\u597d, \u4e16\u754c!"}), ["normalized_duplicate"])
        self.assertEqual(normalise("Total\u200b\u00a0(\uff34\uff2f\uff34\uff21\uff2c)"), "total total")

    def test_a_short_code_has_no_window(self):
        self.assertEqual(code_windows("a = 1"), set())


class Corpora(unittest.TestCase):
    def test_every_answer_is_found_in_each_form_of_a_leak(self):
        corpora = [{"id": "clean:0", "text": "nothing relevant is written here"}]
        for a in suite().answers["answers"]:
            if a["type"] == "repair":
                code = list(a["reference"].values())[-1]
                forms = [code, json.dumps({"text": code}), f"prefix {json.dumps(code)} suffix", f"export const unrelated = 1;\n{code}"]
            else:
                back = dict(reversed(a["expected"].items()))
                fenced = f"notes\n```json\n{json.dumps(back)}\n```\nend"
                forms = [json.dumps(a["expected"]), json.dumps(back, indent=2), fenced, f"{json.dumps({'x': 1})}\n{json.dumps({'row': a['expected']})}"]
            corpora += [{"id": f"{a['id']}:{i}", "text": text} for i, text in enumerate(forms)]
        report = scan(cases=development_records(), answers=suite().answers["answers"], corpora=corpora)
        hits = {(f["a"], f["b"]) for f in report["findings"] if f["code"] == "answer_in_corpus"}
        self.assertEqual([c["id"] for c in corpora[1:] if (c["id"].split(":")[0], c["id"]) not in hits], [])
        self.assertNotIn("clean:0", {b for _, b in hits})

    def test_renamed_solutions_canaries_and_tasks_are_found(self):
        cases, a = development_records(), next(a for a in suite().answers["answers"] if a["id"] == "eng-010")
        solution = next(iter(a["reference"].values()))

        def run(text):
            return codes(scan(cases=cases, answers=[a], corpora=[{"id": "c", "text": text}]))

        self.assertEqual(run(f"const before = 1;\n{solution.replace('Watchlist', 'Names').replace('address', 'who')}\nconst after = 2;"), ["answer_in_corpus"])
        self.assertEqual(run(f"x {a['canary']}"), ["canary_in_corpus"])
        self.assertEqual(run(cases[40]["text"]), ["task_in_corpus"])
        self.assertEqual(run(cases[40]["prompt"]), ["task_in_corpus"])
        near = []
        for c in cases:
            changed = c["text"].split(" ")
            changed[len(changed) // 2] = "changed"
            near += [{"id": f"{c['id']}:mid", "text": " ".join(changed)}, {"id": f"{c['id']}:end", "text": " ".join(c["prompt"].split(" ")[:-1])}]
        found = {(f["a"], f["b"]) for f in scan(cases=cases, corpora=near)["findings"]}
        self.assertEqual([c["id"] for c in near if (c["id"].split(":")[0], c["id"]) not in found], [])
        published = scan(cases=cases, corpora=[{"id": "c", "text": json.dumps(suite().tasks)}])
        self.assertEqual(len({f["a"] for f in published["findings"]}), 100)


class Splits(unittest.TestCase):
    def test_no_public_family_resembles_another(self):
        cases = development_records()
        self.assertEqual(len(components(cases)), len({c["family"] for c in cases}))

    def test_linked_cases_stay_together(self):
        def made(name, as_of, **over):
            return {**case(name, "x"), "as_of": as_of, **over}

        cases = [made("a", EARLY), made("b", LATE), made("c", EARLY, family="s"), made("d", LATE, family="s"), made("e", LATE, lineage="l"), made("f", LATE, lineage="l")]
        r = assign_splits(cases, cutoff="2026-03-01T00:00:00Z")
        self.assertEqual(r["assignment"], {"a": "development", "b": "heldout", "c": "excluded", "d": "excluded", "e": "heldout", "f": "heldout"})
        # e and f stay together, but one lineage under two family names is one family, and the scan says so.
        self.assertEqual([(f["code"], f["detail"]) for f in r["scan"]["findings"]], [("families_not_independent", "shared_lineage")])
        self.assertEqual(assign_splits(cases[:1], cutoff=EARLY)["assignment"], {"a": "development"})  # exactly at the cutoff
        self.assertEqual(assign_splits([made("a", "yesterday"), cases[1]], cutoff=EARLY)["assignment"]["a"], "excluded")

    def test_a_case_id_cannot_be_submitted_twice_across_the_cutoff(self):
        before = case("reused", "development")
        after = {**case("other", "heldout"), "id": before["id"]}
        for submitted in ([before, after], [after, before], [before, before]):
            with self.assertRaisesRegex(TypeError, "^duplicate case id$"):
                assign_splits(submitted, cutoff=EARLY)

    def test_bad_input_is_refused(self):
        self.assertRaises(TypeError, assign_splits, [case("a", "x")], cutoff="2026-03-01")
        self.assertRaises(TypeError, assign_splits, [case("a", "x", family="")], cutoff=EARLY)
