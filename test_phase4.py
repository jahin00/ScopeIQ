"""Phase 4 workflow UX: stepper mapping, fact review persistence, diff."""
import copy
import unittest

from project_model import analyse, model_from_json, model_to_json
from workflow import (STEPS, STEP_SECTIONS, apply_fact_review, diff_markdown,
                      diff_models, fact_id_for, fact_review_summary,
                      facts_markdown, with_fact_review_defaults)

META = {"client_name": "HomeCare BD", "industry": "Auto", "currency": "BDT",
        "day_rate": 8000, "team_size": 3, "focus_factor": 0.8, "stated_weeks": 6}
OLD_TABS = ["Overview", "Research", "Solution Plan", "Industry Pack",
            "Features & Scope", "Traceability", "Process & Stakeholders",
            "User Flows", "Gaps & Risks", "Estimate", "AI Enrichment",
            "Scope & Approach & Handover"]
NEW_SECTIONS = ["Intake & Project File", "Facts Review", "Brief v1→v2 Diff"]


def sample_model():
    with open("sample_brief.txt", encoding="utf-8") as fh:
        return analyse(fh.read(), META)


class StepperMapping(unittest.TestCase):
    def test_steps_order(self):
        self.assertEqual(STEPS, ["Intake", "Understand", "Gaps", "Scope",
                                 "Estimate", "Review", "Export"])

    def test_every_old_tab_mapped_exactly_once_nothing_lost(self):
        sections = [s for step in STEPS for s in STEP_SECTIONS[step]]
        for tab in OLD_TABS:
            self.assertEqual(sections.count(tab), 1, tab)
        self.assertEqual(sorted(set(sections) - set(OLD_TABS)),
                         sorted(NEW_SECTIONS))


class FactReview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = with_fact_review_defaults(sample_model())

    def test_generated_facts_start_unreviewed_never_confirmed(self):
        summary = fact_review_summary(self.model)
        self.assertEqual(summary["confirmed"], 0)
        self.assertEqual(summary["unreviewed"], summary["total"])
        self.assertTrue(all(f["provenance"] != "confirmed"
                            for f in self.model["facts"]))

    def test_stable_fact_ids(self):
        again = with_fact_review_defaults(sample_model())
        self.assertEqual([f["id"] for f in self.model["facts"]],
                         [f["id"] for f in again["facts"]])
        self.assertEqual(fact_id_for("Industry: Healthcare"),
                         fact_id_for("Industry: Healthcare"))

    def test_confirm_only_by_human_action_and_persists(self):
        fid = self.model["facts"][0]["id"]
        reviewed = apply_fact_review(self.model, fid, "confirm")
        fact = next(f for f in reviewed["facts"] if f["id"] == fid)
        self.assertEqual(fact["review_status"], "confirmed")
        self.assertEqual(fact["provenance"], "confirmed")
        # Original model untouched; save/load round-trip keeps the review.
        self.assertEqual(fact_review_summary(self.model)["confirmed"], 0)
        loaded = with_fact_review_defaults(model_from_json(model_to_json(reviewed)))
        self.assertEqual(fact_review_summary(loaded)["confirmed"], 1)

    def test_edit_stays_unconfirmed_original_preserved(self):
        fid = self.model["facts"][0]["id"]
        edited = apply_fact_review(self.model, fid, "edit",
                                   edited_text="Industry: Healthcare (verified with client)")
        fact = next(f for f in edited["facts"] if f["id"] == fid)
        self.assertEqual(fact["review_status"], "edited_unconfirmed")
        self.assertNotEqual(fact["provenance"], "confirmed")
        self.assertIn("Healthcare", fact["original_fact"])
        md = facts_markdown(edited)
        self.assertIn("verified with client", md)
        self.assertIn("EDITED — UNCONFIRMED", md)
        self.assertIn("Original generated wording", md)

    def test_reject_excluded_from_relied_on_and_reset(self):
        fid = self.model["facts"][1]["id"]
        rejected = apply_fact_review(self.model, fid, "reject")
        md = facts_markdown(rejected)
        relied, _, rejected_section = md.partition("## Rejected")
        self.assertNotIn(self.model["facts"][1]["fact"], relied)
        self.assertIn(self.model["facts"][1]["fact"], rejected_section)
        reset = apply_fact_review(rejected, fid, "reset")
        self.assertEqual(fact_review_summary(reset)["rejected"], 0)

    def test_invalid_review_inputs_raise_plainly(self):
        with self.assertRaises(ValueError):
            apply_fact_review(self.model, "FACT-nope", "confirm")
        with self.assertRaises(ValueError):
            apply_fact_review(self.model, self.model["facts"][0]["id"], "approve")
        with self.assertRaises(ValueError):
            apply_fact_review(self.model, self.model["facts"][0]["id"], "edit",
                              edited_text="  ")


class SaveLoad(unittest.TestCase):
    def test_invalid_json_friendly_error(self):
        with self.assertRaisesRegex(ValueError, "not valid JSON"):
            model_from_json("{not json")

    def test_wrong_schema_friendly_error(self):
        with self.assertRaisesRegex(ValueError, "schema_version"):
            model_from_json('{"schema_version": 99}')


class BriefDiff(unittest.TestCase):
    def test_diff_on_synthetic_models(self):
        v1 = {"completeness": {"estimability_verdict": "Not estimable",
                               "coverage_label": "5/15",
                               "elements": [{"key": "budget", "element": "Budget",
                                             "status": "absent"}]},
              "features": [{"key": "auth", "feature": "Login", "moscow": "Must",
                            "dev_days": 5},
                           {"key": "chat", "feature": "Chat", "moscow": "Could",
                            "dev_days": 4}],
              "elicitation_register": [{"element_key": "budget", "element": "Budget",
                                        "status": "absent"}],
              "estimate": {"p50_days": 50, "p80_days": 60,
                           "cost": {"p50_cost": 400000, "p80_cost": 480000}},
              "traceability_health": {"orphan_count": 2, "error_count": 3},
              "risks": [{"risk": "Old risk"}]}
        v2 = copy.deepcopy(v1)
        v2["completeness"]["elements"][0]["status"] = "specified"
        v2["completeness"]["estimability_verdict"] = "Estimable"
        v2["features"] = [{"key": "auth", "feature": "Login", "moscow": "Must",
                           "dev_days": 6},
                          {"key": "pay", "feature": "Payments", "moscow": "Must",
                           "dev_days": 8}]
        v2["elicitation_register"] = []
        v2["estimate"]["p80_days"] = 72
        v2["traceability_health"]["orphan_count"] = 0
        v2["risks"] = [{"risk": "New risk"}]
        diff = diff_models(v1, v2)
        self.assertEqual(diff["elements_changed"][0]["key"], "budget")
        self.assertEqual(diff["features_added"], ["Payments"])
        self.assertEqual(diff["features_removed"], ["Chat"])
        self.assertEqual(diff["features_changed"][0]["changes"]["dev_days"], (5, 6))
        self.assertEqual(diff["gaps_resolved"], ["Budget"])
        self.assertEqual(diff["estimate"]["p80_days"]["delta"], 12)
        self.assertEqual(diff["traceability_health"]["orphan_count"]["delta"], -2)
        self.assertIn("Payments", diff_markdown(diff))

    def test_diff_sample_vs_revised_brief(self):
        with open("sample_brief.txt", encoding="utf-8") as fh:
            brief = fh.read()
        v1 = analyse(brief, META)
        v2 = analyse(brief + "\nBudget is BDT 2,000,000 fixed and approved by "
                             "the sponsor. Success metric: 500 online bookings "
                             "per month within 3 months of launch. We must "
                             "integrate with the existing hospital HIS through "
                             "its API.", META)
        diff = diff_models(v1, v2)
        changed = {c["key"]: c for c in diff["elements_changed"]}
        self.assertEqual(changed["budget"]["to_status"], "specified")
        self.assertIn("Budget / budget range", diff["gaps_resolved"])
        self.assertTrue(diff["features_added"])
        self.assertGreater(diff["estimate"]["p80_days"]["delta"], 0)


if __name__ == "__main__":
    unittest.main()
