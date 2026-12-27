import copy

from dsi_eval.coverage.evidence import DOCUMENT, check_evidence, load_record, render
from tests.coverage.cases import Case


class Evidence(Case):
    def test_the_record_is_complete_and_matches_its_document(self):
        record = check_evidence(load_record())
        self.assertEqual(record["core"], ["ethereum", "base", "arbitrum-one", "solana", "bitcoin"])
        self.assertEqual(len(record["dimensions"]), 12)
        self.assertEqual(DOCUMENT.read_bytes(), render(record).encode())

    def test_a_record_that_scores_activates_overstates_or_hides_a_gap_is_refused(self):
        def base(r):
            return r["networks"]["base"]["finality"]

        cases = [
            ("record_cannot_activate", lambda r: r.update(activates_source=True)),
            ("record_cannot_activate", lambda r: r.update(activates_source=0)),  # 0 == False in Python
            ("no_combined_score", lambda r: r.update(combined_score=7)),
            ("no_combined_score", lambda r: r.update(combined_score=0)),
            ("bad_record", lambda r: r.update(score=7)),
            ("bad_record", lambda r: r.update(purpose="score")),
            ("bad_record", lambda r: r.update(as_of="2026-12-26\n")),
            ("bad_evidence", lambda r: base(r).update(score=7)),
            ("claim_needs_source", lambda r: base(r).update(sources=[])),
            ("claim_needs_source", lambda r: base(r).update(finding=None)),
            ("bad_evidence", lambda r: base(r).update(sources=["invented"])),
            ("bad_evidence", lambda r: base(r).update(limitation="")),
            ("core_network_incomplete", lambda r: r["networks"]["bitcoin"].pop("lending_relevance")),
            ("restricted_figure", lambda r: r["networks"]["base"]["defi_activity"].update(finding="About $1 billion.")),
            ("restricted_figure", lambda r: r["networks"]["base"]["defi_activity"].update(limitation="About 4 %.")),
            ("bad_source", lambda r: r["sources"]["cf-net"].update(read="2027-01-01")),
            ("bad_source", lambda r: r["sources"]["cf-net"].update(rights="free")),
            ("bad_source", lambda r: r["sources"]["cf-net"].update(url="http://x.invalid")),
            ("unused_source", lambda r: r["sources"].update(extra=r["sources"]["cf-net"])),
            ("recommendation_overstated", lambda r: r["research_order"][0].update(confidence="high")),
            ("recommendation_without_evidence", lambda r: r["research_order"][0]["order"].append("bitcoin")),
            ("bad_recommendation", lambda r: r["research_order"][0].update(rights="")),
            ("bad_recommendation", lambda r: r["research_order"][0].pop("as_of")),
        ]
        for i, (code, change) in enumerate(cases):
            with self.subTest(f"{i} {code}"):
                record = copy.deepcopy(load_record())
                change(record)
                self.fails(code, check_evidence, record)
