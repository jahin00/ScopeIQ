"""ScopeIQ Phase 2 tests: seeded-defect traceability/AC validation."""
import copy
import io
import unittest
import zipfile

import scope_engine as se
from traceability import (
    assign_stable_ids, backlog_azure_csv, backlog_jira_csv,
    check_cross_file_counts, check_documents_number_provenance,
    document_control, lint_ac, validate_graph, PACK_TIERS, TBC,
)

SAMPLE = open("sample_brief.txt", encoding="utf-8").read()
META = {"client_name": "HomeCare BD (sample)", "currency": "BDT",
        "day_rate": 8000, "team_size": 3}


def codes(graph):
    return {i["code"] for i in validate_graph(graph)["issues"]}


class SampleHealth(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = se.analyse_brief(SAMPLE, dict(META))
        cls.graph = cls.res["traceability_graph"]
        cls.health = cls.res["traceability_health"]

    def test_sample_counts_and_coverage(self):
        self.assertEqual(self.health["counts"],
                         {"objectives": 2, "br": 6, "fr": 11, "nfr": 8,
                          "ac": 41, "tc": 41, "features": 11})
        self.assertEqual(self.health["fr_coverage_pct"], 100.0)
        self.assertEqual(self.health["ac_tc_coverage_pct"], 100.0)
        self.assertEqual(self.health["orphan_count"], 0)
        self.assertEqual(self.health["dev_total_days"], 66.0)

    def test_sample_honest_gaps_not_hidden(self):
        # 6 of 8 NFRs have no number+unit; 3 Must FRs lack a negative AC.
        self.assertEqual(self.health["unmeasurable_nfr_count"], 6)
        self.assertEqual(self.health["must_fr_no_negative_ac"], 3)
        self.assertEqual(self.health["error_count"], 6)
        self.assertGreater(self.health["warning_count"], 0)

    def test_phase1_numbers_unchanged(self):
        self.assertEqual(self.res["estimate"]["p50_days"], 113.92)
        self.assertEqual(self.res["estimate"]["p80_days"], 121.19)

    def test_model_carries_graph_health_registers(self):
        m = self.res["project_model"]
        for k in ("traceability_graph", "traceability_health",
                  "adr_register", "benefits_register", "pack_tiers"):
            self.assertIn(k, m)
        self.assertTrue(all(a["status"].startswith("Proposed")
                            for a in m["adr_register"]))
        for b in m["benefits_register"]:
            self.assertIn("Unknown", b["baseline"])
            self.assertEqual(b["target"], TBC)

    def test_pack_tiered_doc_control_backlog(self):
        pack = se.build_handover_pack(self.res, dict(META), SAMPLE)
        z = zipfile.ZipFile(io.BytesIO(pack))
        names = z.namelist()
        for tier in PACK_TIERS.values():
            for f in tier["files"]:
                self.assertIn(f, names)
        index = z.read("00_pack_index.md").decode()
        for tier in ("decision", "ba_architecture", "delivery"):
            self.assertIn(tier, index)
        health = z.read("17_traceability_health.md").decode()
        self.assertIn("Document control:", health)
        self.assertIn("brief_sha256=", health)
        self.assertIn("status=Draft", health)
        jira = z.read("18_backlog_jira.csv").decode()
        self.assertIn("Summary,Issue Type,Priority", jira)
        self.assertIn("FR-001", jira)
        azure = z.read("19_backlog_azure_devops.csv").decode()
        self.assertIn("Work Item Type", azure)
        adr = z.read("16_adr_and_benefits_registers.md").decode()
        self.assertIn("TO CONFIRM", adr)
        self.assertIn("Baseline: Unknown", adr)


class SeededDefects(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = se.analyse_brief(SAMPLE, dict(META))["traceability_graph"]

    def mutated(self, fn):
        g = copy.deepcopy(self.base)
        fn(g)
        return g

    def test_duplicate_and_malformed_id(self):
        g = self.mutated(lambda g: g["objectives"].append(dict(g["objectives"][0])))
        self.assertIn("duplicate_id", codes(g))
        g = self.mutated(lambda g: g["objectives"][0].update(id="OBJECTIVE-1"))
        self.assertIn("malformed_id", codes(g))

    def test_dangling_reference(self):
        g = self.mutated(lambda g: g["requirements"][0].update(br_ids=["BR-999"]))
        self.assertIn("dangling_reference", codes(g))

    def test_forward_coverage(self):
        g = self.mutated(lambda g: g["objectives"].append(
            {"id": "OBJ-099", "objective": "x", "source": "client-provided"}))
        self.assertIn("objective_uncovered", codes(g))
        g = self.mutated(lambda g: g["requirements"][0].update(ac_ids=[]))
        self.assertIn("requirement_no_ac", codes(g))
        g = self.mutated(lambda g: g.update(
            test_cases=[t for t in g["test_cases"] if t["ac_id"] != "AC-001"]))
        self.assertIn("ac_no_tc", codes(g))

    def test_backward_orphans_and_legitimate_source(self):
        g = self.mutated(lambda g: g["requirements"][0].update(br_ids=[]))
        self.assertIn("orphan_requirement", codes(g))
        g = self.mutated(lambda g: g["requirements"][0].update(
            br_ids=[], legitimate_source="regulatory constraint (TO CONFIRM)"))
        result = validate_graph(g)
        self.assertIn("legitimate_orphan", {i["code"] for i in result["issues"]})
        self.assertNotIn("orphan_requirement", {i["code"] for i in result["issues"]})
        g = self.mutated(lambda g: g["business_requirements"][0].update(objective_ids=[]))
        self.assertIn("orphan_br", codes(g))
        g = self.mutated(lambda g: g["acceptance_criteria"][0].update(requirement_id=""))
        self.assertIn("orphan_ac", codes(g))
        g = self.mutated(lambda g: g["test_cases"][0].update(ac_id=""))
        self.assertIn("orphan_tc", codes(g))

    def test_priority_consistency(self):
        def fn(g):
            for b in g["business_requirements"]:
                b["moscow"] = "Could"
        self.assertIn("priority_inconsistency", codes(self.mutated(fn)))

    def test_estimate_mapping(self):
        g = self.mutated(lambda g: g["features"][0].update(requirement_id="FR-999"))
        self.assertIn("feature_unmapped", codes(g))
        self.assertIn("fr_unestimated", codes(g))
        g = self.mutated(lambda g: g["features"][0].update(moscow="Won't"))
        self.assertIn("wont_has_days", codes(g))
        g = self.mutated(lambda g: g.update(dev_total_days=999))
        self.assertIn("dev_total_mismatch", codes(g))

    def test_cycle(self):
        g = self.mutated(lambda g: g.update(extra_edges=[["OBJ-001", "TC-001"]]))
        self.assertIn("cycle", codes(g))

    def test_id_stability_registry(self):
        items = [{"name": "alpha"}, {"name": "beta"}]
        out, reg = assign_stable_ids(items, "FR", {}, lambda x: x["name"])
        self.assertEqual([o["id"] for o in out], ["FR-001", "FR-002"])
        # Regenerate reordered + one removed + one added: IDs stable, no reuse.
        out2, reg2 = assign_stable_ids(
            [{"name": "beta"}, {"name": "gamma"}], "FR", reg, lambda x: x["name"])
        self.assertEqual(out2[0]["id"], "FR-002")
        self.assertEqual(out2[1]["id"], "FR-003")  # FR-001 retired, not reused

    def test_cross_file_counts(self):
        good = {"a.md": "Counts: FR: 11, NFR: 8, AC: 41"}
        self.assertEqual(check_cross_file_counts(good, self.base), [])
        bad = {"a.md": "Counts: FR: 99"}
        self.assertEqual(check_cross_file_counts(bad, self.base)[0]["code"],
                         "cross_file_count_mismatch")

    def test_number_provenance_all_docs(self):
        res = se.analyse_brief(SAMPLE, dict(META))
        docs = {"ok.md": se.build_proposal_md(res, dict(META), SAMPLE),
                "bad.md": "Market size 999999 and price 123456."}
        flagged = check_documents_number_provenance(docs, res["project_model"], SAMPLE)
        self.assertEqual(flagged["ok.md"], [])
        self.assertIn("999999", flagged["bad.md"])


class AcLint(unittest.TestCase):
    def test_weasel_circular_unmeasurable(self):
        fr = {"id": "FR-001", "kind": "FR", "text": "booking caregiver visit scheduling"}
        issues = lint_ac({"id": "AC-001", "text": "system is fast and user-friendly"}, fr)
        self.assertIn("ac_weasel_word", {i["code"] for i in issues})
        issues = lint_ac({"id": "AC-002", "text": "booking caregiver visit scheduling works"}, fr)
        self.assertIn("ac_circular", {i["code"] for i in issues})
        nfr = {"id": "NFR-001", "kind": "NFR", "text": "Performance"}
        issues = lint_ac({"id": "AC-003", "text": "pages respond quickly"}, nfr)
        self.assertIn("nfr_unmeasurable", {i["code"] for i in issues})
        self.assertIn(TBC, issues[0]["message"])
        issues = lint_ac({"id": "AC-004", "text": "p95 response within 2 seconds"}, nfr)
        self.assertNotIn("nfr_unmeasurable", {i["code"] for i in issues})

    def test_multiple_behaviours_and_empty(self):
        self.assertIn("ac_multiple_behaviours",
                      {i["code"] for i in lint_ac({"id": "AC-1", "text": "a; b; c"})})
        self.assertIn("ac_empty", {i["code"] for i in lint_ac({"id": "AC-1", "text": ""})})

    def test_backlog_exports(self):
        res = se.analyse_brief(SAMPLE, dict(META))
        jira = backlog_jira_csv(res["traceability_graph"])
        self.assertIn("AC candidate", jira)
        self.assertIn(TBC, jira)
        self.assertIn("User Story", backlog_azure_csv(res["traceability_graph"]))

    def test_document_control(self):
        dc = document_control("11_traceability_matrix.md", "abc123")
        self.assertIn("tier=ba_architecture", dc)
        self.assertIn("brief_sha256=abc123", dc)
        self.assertIn("status=Draft", dc)


if __name__ == "__main__":
    unittest.main()
