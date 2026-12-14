"""ScopeIQ Phase 1 (numbers integrity) tests — stdlib unittest.

Sample regression (HomeCare BD brief, team 3, rate BDT 8,000, focus 0.8):
  OLD (v2.1): 66 dev-days, flat 20% completeness contingency, 116.4
  person-days, BDT 931,200 point cost, 8.0 weeks (ceil-half, undisclosed).
  NEW (Phase 1): P50 113.92 / P80 121.19 person-days, internal cost range
  BDT 911,360-969,520, P80 duration 10.1 weeks computed (10.5 rounded up).
"""
import io
import json
import os
import tempfile
import unittest
import zipfile

import scope_engine as se
from numbers_integrity import (
    assess_completeness, build_elicitation_register, build_estimate,
    check_number_provenance, monte_carlo_dev, three_point_features,
)
from project_model import analyse, load_project_model, save_project_model

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = open(os.path.join(HERE, "sample_brief.txt"), encoding="utf-8").read()
META = {"client_name": "HomeCare BD", "industry": "Auto", "currency": "BDT",
        "day_rate": 8000, "team_size": 3, "stated_weeks": 6, "focus_factor": 0.8}


class SampleRegression(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = se.analyse_brief(SAMPLE, dict(META))
        cls.est = cls.res["estimate"]

    def test_inputs_preserved(self):
        self.assertEqual(len(self.res["features"]), 11)
        self.assertEqual(float(self.res["features"]["dev_days"].sum()), 66.0)
        self.assertEqual(len(self.res["risks"]), 6)
        self.assertEqual(self.res["industry"], "Healthcare")

    def test_completeness_detail(self):
        d = self.res["completeness_detail"]
        self.assertEqual(d["counts"], {"specified": 7, "vague": 2, "absent": 6})
        self.assertEqual(d["detected"], 9)
        self.assertEqual(d["estimability_verdict"], "Estimable with wide range")
        self.assertEqual([b["key"] for b in d["critical_blockers"]], ["content"])
        self.assertEqual({b["key"] for b in d["critical_vague"]}, {"goals", "budget"})
        by_key = {r["key"]: r["status"] for r in d["elements"]}
        self.assertEqual(by_key["budget"], "vague")       # "reasonable cost", no figure
        self.assertEqual(by_key["timeline"], "specified")  # within 6 weeks
        self.assertEqual(by_key["content"], "absent")

    def test_new_headline_numbers_pinned(self):
        est = self.est
        self.assertEqual(est["dev_most_likely_days"], 66.0)
        self.assertEqual(est["dev_expected_days"], 71.54)
        self.assertEqual(est["p50_days"], 113.92)
        self.assertEqual(est["p80_days"], 121.19)
        self.assertEqual(est["cost"]["p50_cost"], 911360)
        self.assertEqual(est["cost"]["p80_cost"], 969520)
        self.assertEqual(est["duration"]["p80"]["weeks_computed"], 10.1)
        self.assertEqual(est["duration"]["p80"]["weeks_rounded_up_half"], 10.5)
        self.assertEqual(est["duration"]["p50"]["weeks_computed"], 9.49)

    def test_waterfall_sums(self):
        lines = self.est["waterfall"]
        self.assertAlmostEqual(sum(w["days"] for w in lines[:-1]),
                               lines[-1]["days"], places=2)
        self.assertEqual(lines[-1]["days"], self.est["p80_days"])
        labels = [w["line"] for w in lines]
        for expected in ("BA / UX design", "QA & testing", "Project management",
                         "Deployment, UAT & training", "Contingency (derived"):
            self.assertTrue(any(expected in x for x in labels), expected)

    def test_contingency_derived_not_flat(self):
        est = self.est
        self.assertAlmostEqual(
            est["contingency_days"],
            est["contingency_spread_days"] + est["contingency_discrete_emv_days"],
            places=2)
        self.assertEqual(est["contingency_discrete_emv_days"], 3.5)
        # Not the old flat 20% of subtotal.
        self.assertNotAlmostEqual(est["contingency_days"],
                                  0.20 * est["expected_pre_contingency_days"], places=1)
        self.assertIsNone(est["management_reserve_days"])

    def test_no_double_counting(self):
        for r in self.est["risks_classified"]:
            if r["in_spread"]:
                self.assertEqual(r["discrete_expected_days"], 0.0, r["risk"])
            else:
                self.assertGreater(r["discrete_expected_days"], 0, r["risk"])
        discrete = {r["risk"] for r in self.est["risks_classified"] if not r["in_spread"]}
        self.assertEqual(len(discrete), 3)  # payments, health data, no metrics

    def test_duration_formula_disclosed(self):
        dur = self.est["duration"]
        self.assertIn("focus_factor", dur["formula"])
        self.assertEqual(dur["focus_factor"], 0.8)
        self.assertAlmostEqual(dur["p80"]["weeks_computed"],
                               round(self.est["p80_days"] / (3 * 5 * 0.8), 2), places=2)
        self.assertIn("no critical-path", dur["label"])
        self.assertIn("excludes margin", self.est["cost"]["rate_basis"])

    def test_elicitation_register(self):
        reg = self.res["elicitation_register"]
        self.assertEqual(len(reg), 8)  # 6 absent + 2 vague
        for row in reg:
            for key in ("question", "why_it_matters", "owner_role",
                        "default_assumption", "answer_status", "priority"):
                self.assertTrue(row[key], (row["id"], key))
        self.assertEqual(reg[0]["element_key"], "content")  # highest priority

    def test_scope_acd_provenance_status(self):
        scope = self.res["scope"]
        self.assertEqual(len(scope["in_scope"]), 11)
        self.assertTrue(scope["out_of_scope"])
        acd = self.res["acd_log"]
        for section in ("assumptions", "constraints", "dependencies", "decisions"):
            self.assertTrue(acd[section], section)
        tags = {f["provenance"] for f in self.res["facts"]}
        self.assertTrue(tags <= {"stated", "inferred", "assumed", "confirmed"})
        self.assertNotIn("confirmed", tags)  # nothing auto-confirmed
        self.assertTrue(all(a["status"] == "Draft" for a in self.res["artefacts"]))

    def test_proposal_renamed_and_provenance(self):
        doc = se.build_proposal_md(self.res, dict(META), SAMPLE)
        self.assertIn("# Scope & Approach (Draft)", doc)
        self.assertIn("DRAFT — NOT REVIEWED, NOT APPROVED, NOT A QUOTE", doc)
        self.assertIn("Explicitly out of scope", doc)
        self.assertIn("Assumptions that would invalidate", doc)
        self.assertNotIn("116.4", doc)
        self.assertEqual(check_number_provenance(
            doc, self.res["project_model"], SAMPLE), [])
        # A planted invented number IS flagged.
        self.assertIn("999999", check_number_provenance(
            doc + "\nMarket size 999999.", self.res["project_model"], SAMPLE))

    def test_handover_pack_contains_model(self):
        pack = se.build_handover_pack(self.res, dict(META), SAMPLE)
        names = zipfile.ZipFile(io.BytesIO(pack)).namelist()
        self.assertIn("00_project_model.scopeiq.json", names)
        self.assertIn("02_scope_and_approach_draft.md", names)
        self.assertNotIn("02_proposal.md", names)


class MonteCarlo(unittest.TestCase):
    ROWS = [{"key": "booking", "feature": "Booking", "moscow": "Must", "dev_days": 7},
            {"key": "payments", "feature": "Payments", "moscow": "Must", "dev_days": 6}]

    def test_seeded_reproducibility(self):
        tp = three_point_features(self.ROWS, [], "Healthcare")
        a = monte_carlo_dev(tp)
        b = monte_carlo_dev(tp)
        self.assertEqual(a, b)
        self.assertEqual(a["seed"], 42)
        self.assertEqual(a["draws"], 10000)

    def test_p80_ge_p50_and_bounds_order(self):
        est = build_estimate(self.ROWS, [], [], dict(META), industry="Healthcare")
        self.assertGreaterEqual(est["p80_days"], est["p50_days"])
        bounds = est["correlation_bounds"]
        self.assertGreaterEqual(bounds["fully_correlated_p80_days"],
                                bounds["independent_p80_days"])

    def test_spread_driven_by_open_questions(self):
        closed = three_point_features(self.ROWS, [], "General / SaaS")
        # Payments already carries the integration flag (Medium); adding the
        # linked open question plus content/design drivers via dashboard shows
        # the class transition. Use dashboard rows for a clean Low->High move.
        rows = [{"key": "dashboard", "feature": "Dashboard", "moscow": "Must", "dev_days": 6}]
        dash_closed = three_point_features(rows, [], "General / SaaS")
        dash_open = three_point_features(
            rows, [{"element_key": k} for k in ("metrics", "design", "content")],
            "General / SaaS")
        self.assertEqual(dash_closed[0]["uncertainty_class"], "Low")
        self.assertEqual(dash_open[0]["uncertainty_class"], "High")
        self.assertGreater(dash_open[0]["pessimistic_days"], dash_closed[0]["pessimistic_days"])
        open_q = three_point_features(
            self.ROWS, [{"element_key": "integrations"}], "General / SaaS")
        pay_closed = next(r for r in closed if r["key"] == "payments")
        pay_open = next(r for r in open_q if r["key"] == "payments")
        self.assertGreaterEqual(pay_open["pessimistic_days"], pay_closed["pessimistic_days"])
        self.assertIn("integrations", pay_open["linked_open_questions"])


class EstimabilityVerdicts(unittest.TestCase):
    def test_empty_brief_not_estimable(self):
        d = assess_completeness(se.BRIEF_ELEMENTS, "")
        self.assertEqual(d["estimability_verdict"], "Not estimable")
        self.assertEqual(d["counts"]["absent"], 15)

    def test_thin_brief_not_estimable(self):
        d = assess_completeness(se.BRIEF_ELEMENTS,
                                "We need an app for our shop. Budget is reasonable.")
        self.assertEqual(d["estimability_verdict"], "Not estimable")

    def test_full_brief_estimable(self):
        text = (
            "Our goal is to increase online bookings by 30% this year. Currently bookings "
            "are manual over phone calls and mistakes happen every week. Target users are "
            "5000 patients and 200 nurses, plus our admin operations team. Features:\n"
            "- register and login\n- book a visit\n- pay online\n- admin dashboard\n"
            "Platforms: website, iOS and Android mobile app. Budget of BDT 2,000,000 approved. "
            "Launch within 12 weeks. Integrations: bKash payment gateway and SMS API. "
            "We will provide the content and existing data. Success measured by conversion rate, "
            "target of 500 bookings. The founder will approve designs. Figma designs and brand "
            "guidelines are ready. Hosting on AWS, we own the domain. Maintenance support plan "
            "with SLA after launch. Competitor reference: similar to Pathao app, study their booking flow.")
        d = assess_completeness(se.BRIEF_ELEMENTS, text)
        self.assertEqual(d["critical_blockers"], [])
        self.assertEqual(d["estimability_verdict"], "Estimable",
                         [(r["key"], r["status"]) for r in d["elements"]])

    def test_elicitation_only_open_elements(self):
        d = assess_completeness(se.BRIEF_ELEMENTS, SAMPLE)
        reg = build_elicitation_register(d)
        self.assertEqual({g["element_key"] for g in reg},
                         {r["key"] for r in d["elements"] if r["status"] != "specified"})


class ProjectModel(unittest.TestCase):
    def test_analyse_pure_and_json_round_trip(self):
        model = analyse(SAMPLE, dict(META))
        self.assertEqual(model["schema_version"], 1)
        self.assertEqual(model["status"], "Draft")
        restored = json.loads(json.dumps(model))
        self.assertEqual(restored["estimate"]["p80_days"], 121.19)
        self.assertEqual(restored["completeness"]["estimability_verdict"],
                         "Estimable with wide range")

    def test_save_load_scopeiq_json(self):
        model = analyse(SAMPLE, dict(META))
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "project.scopeiq.json")
            save_project_model(model, path)
            self.assertEqual(load_project_model(path), model)

    def test_bad_schema_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "bad.scopeiq.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump({"schema_version": 99}, fh)
            with self.assertRaises(ValueError):
                load_project_model(path)


if __name__ == "__main__":
    unittest.main()
