"""ScopeIQ Phase 3 (testing & LLM) tests — stdlib unittest.

Covers: synthetic labelled corpus + detector P/R report, metamorphic brief
changes, LLM guardrails (off by default, payload preview, adversarial number
rejection + log without brief text, LLM-off byte-identical outputs, mock
transport only — live LLM NOT tested, no key), intake guards (empty refusal,
scanned-PDF message, Bangla unsupported flag).

Metamorphic analyses pass mc_draws=2000 (production default 10,000) to keep
runtime sane; seeded Monte Carlo keeps assertions deterministic, percentile
precision is lower than production — assertions are directional, not pinned
to production percentiles.
"""
import copy
import json
import os
import sys
import types
import unittest
from unittest import mock

import scope_engine as se
from brief_files import (
    BriefIntakeError, classify_extracted_text, detect_language,
    extract_brief_text, validate_brief_intake,
)
from detector_evaluation import evaluate, load_corpus, render_markdown, REPORT
from llm_enrich import (
    LLM_ENABLED_BY_DEFAULT, LLMError, build_messages, enrich_brief,
    payload_preview, verify_llm_numbers,
)
from numbers_integrity import assess_completeness

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = open(os.path.join(HERE, "sample_brief.txt"), encoding="utf-8").read()
META = {"client_name": "HomeCare BD", "industry": "Auto", "currency": "BDT",
        "day_rate": 8000, "team_size": 3, "stated_weeks": 6,
        "focus_factor": 0.8, "mc_draws": 2000}

FULL_BRIEF = (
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


def analyse(text, meta=None):
    return se.analyse_brief(text, dict(meta or META))


class SyntheticCorpus(unittest.TestCase):
    def test_corpus_shape(self):
        manifest, briefs = load_corpus()
        self.assertGreaterEqual(len(briefs), 12)
        self.assertGreaterEqual(len({b["domain"] for b in briefs}), 4)
        self.assertTrue(manifest["synthetic"])
        self.assertIn("pending_jahin_spot_check", manifest["ground_truth_status"])
        element_keys = [e["key"] for e in se.BRIEF_ELEMENTS]
        self.assertEqual(manifest["elements"], element_keys)
        for b in briefs:
            self.assertEqual(sorted(b["labels"]), sorted(element_keys), b["id"])
            self.assertTrue(all(v in ("absent", "vague", "specified")
                                for v in b["labels"].values()), b["id"])
            self.assertIn("synthetic", b["text"].lower(), b["id"])

    def test_detector_report_matches_recomputation(self):
        res = evaluate()
        self.assertEqual(res["total_labels"], res["brief_count"] * 15)
        # Pinned as measured on the draft-labelled corpus (not tuned).
        self.assertEqual(res["exact_matches"], 137)
        self.assertAlmostEqual(res["exact_accuracy"], 137 / 180, places=6)
        self.assertAlmostEqual(res["presence_overall"]["precision"], 94 / 95, places=6)
        self.assertAlmostEqual(res["presence_overall"]["recall"], 94 / 129, places=6)
        self.assertAlmostEqual(res["specified_overall"]["precision"], 76 / 80, places=6)
        self.assertAlmostEqual(res["specified_overall"]["recall"], 76 / 86, places=6)
        for key in res["elements"]:
            row = res["per_element"][key]
            self.assertEqual(row["n"], res["brief_count"], key)
        with open(REPORT, encoding="utf-8") as fh:
            on_disk = fh.read()
        self.assertEqual(on_disk, render_markdown(res))
        self.assertIn("pending Jahin's spot-check", on_disk)


class Metamorphic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = analyse(SAMPLE)
        cls.his = analyse(SAMPLE + "\nThe platform must integrate with our existing "
                                   "hospital HIS/EHR system to sync patient appointments.\n")

    def test_his_integration_moves_feature_risk_question_spread(self):
        base_keys = set(self.base["features"]["key"])
        his_keys = set(self.his["features"]["key"])
        self.assertNotIn("api", base_keys)
        self.assertIn("api", his_keys)
        base_risks = {r["risk"] for r in self.base["risks"]}
        his_risks = {r["risk"] for r in self.his["risks"]}
        self.assertTrue(any("External-system integration" in r for r in his_risks - base_risks))
        base_q = {g["id"] for g in self.base["elicitation_register"]}
        his_q = {g["id"]: g for g in self.his["elicitation_register"]}
        self.assertIn("GAP-INT-001", his_q)
        self.assertNotIn("GAP-INT-001", base_q)
        self.assertIn("sandbox", his_q["GAP-INT-001"]["question"])
        base_spread = self.base["estimate"]["p80_days"] - self.base["estimate"]["p50_days"]
        his_spread = self.his["estimate"]["p80_days"] - self.his["estimate"]["p50_days"]
        self.assertGreater(his_spread, base_spread)
        self.assertGreater(self.his["estimate"]["p80_days"], self.base["estimate"]["p80_days"])

    def test_delete_budget_creates_gap_and_worsens_verdict(self):
        full = assess_completeness(se.BRIEF_ELEMENTS, FULL_BRIEF)
        self.assertEqual(full["estimability_verdict"], "Estimable")
        no_budget_text = FULL_BRIEF.replace("Budget of BDT 2,000,000 approved. ", "")
        self.assertNotIn("Budget of BDT", no_budget_text)
        cut = assess_completeness(se.BRIEF_ELEMENTS, no_budget_text)
        by_key = {r["key"]: r["status"] for r in cut["elements"]}
        self.assertEqual(by_key["budget"], "absent")
        self.assertIn("budget", {b["key"] for b in cut["critical_blockers"]})
        self.assertEqual(cut["estimability_verdict"], "Estimable with wide range")
        from numbers_integrity import build_elicitation_register
        gaps = {g["element_key"] for g in build_elicitation_register(cut)}
        self.assertIn("budget", gaps)

    def test_delete_objective_is_blocker(self):
        no_goal = FULL_BRIEF.replace(
            "Our goal is to increase online bookings by 30% this year. ", "")
        cut = assess_completeness(se.BRIEF_ELEMENTS, no_goal)
        by_key = {r["key"]: r["status"] for r in cut["elements"]}
        self.assertEqual(by_key["goals"], "absent")
        self.assertIn("goals", {b["key"] for b in cut["critical_blockers"]})
        self.assertNotEqual(cut["estimability_verdict"], "Estimable")

    def test_domain_only_brief_reflects_absence(self):
        res = analyse("Healthcare")
        detail = res["completeness_detail"]
        self.assertEqual(detail["estimability_verdict"], "Not estimable")
        self.assertEqual(detail["counts"]["absent"], 15)
        self.assertEqual(len(res["features"]), 0)
        self.assertEqual(res["estimate"]["p80_days"], 0.0)
        risk_titles = [r["risk"] for r in res["risks"]]
        self.assertIn("Brief contains no usable requirements", risk_titles)
        # No templated confidence: no privacy/metrics claims from a domain label.
        self.assertFalse(any("privacy" in t.lower() for t in risk_titles))
        self.assertFalse(any("metrics" in t.lower() for t in risk_titles))
        gap_keys = {g["element_key"] for g in res["elicitation_register"]}
        self.assertTrue({"goals", "users", "features", "budget"} <= gap_keys)


class LLMGuardrails(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = analyse(SAMPLE)

    def test_off_by_default(self):
        self.assertFalse(LLM_ENABLED_BY_DEFAULT)
        called = []
        with self.assertRaises(LLMError) as ctx:
            enrich_brief(SAMPLE, self.res, META, "Ollama (local, free)",
                         _transport=lambda *a: called.append(a) or "{}")
        self.assertIn("off by default", str(ctx.exception))
        self.assertEqual(called, [])  # transport never touched

    def test_payload_preview_is_exact_and_sends_nothing(self):
        preview = payload_preview(SAMPLE, self.res, META, "OpenAI (ChatGPT)")
        self.assertEqual(preview["messages"], build_messages(SAMPLE, self.res, META))
        self.assertTrue(preview["leaves_machine"])
        self.assertFalse(preview["api_key_included"])
        self.assertIn("api.openai.com", preview["destination"])
        self.assertIn(SAMPLE[:200], preview["messages"][1]["content"])
        local = payload_preview(SAMPLE, self.res, META, "Ollama (local, free)")
        self.assertFalse(local["leaves_machine"])
        self.assertIn("nothing leaves", local["warning"])

    def test_adversarial_numbers_rejected_and_logged_without_brief_text(self):
        bad = json.dumps({
            "executive_summary": "The market is worth 45000 crore; price it at 750000 taka; "
                                 "total effort 999 person-days, P80 cost 1234567.",
            "business_understanding": "x", "extra_features": [], "extra_risks": [],
            "clarifying_questions": [], "competitor_leads": [], "persona_notes": [],
            "proposal_narrative": "Competitor share is 37 percent."})
        out = enrich_brief(SAMPLE, self.res, META, "Ollama (local, free)",
                           _transport=lambda *a: bad, enabled=True)
        for invented in ("45000", "750000", "999", "1234567", "37"):
            self.assertIn(invented, out["flagged_numbers"])
        self.assertEqual({r["flagged_number"] for r in out["rejection_log"]},
                         set(out["flagged_numbers"]))
        log_text = json.dumps(out["rejection_log"])
        self.assertNotIn("HomeCare", log_text)       # no brief text in the log
        self.assertNotIn(SAMPLE[:60], log_text)
        # verify_llm_numbers directly, incl. changed-total style invention
        flagged = verify_llm_numbers({"x": "P80 is 555.55 days"}, self.res, META, SAMPLE)
        self.assertIn("555.55", flagged)

    def test_llm_off_outputs_byte_identical_and_enrich_does_not_mutate(self):
        res1, res2 = analyse(SAMPLE), analyse(SAMPLE)
        model1 = json.dumps(res1["project_model"], sort_keys=True, ensure_ascii=False)
        model2 = json.dumps(res2["project_model"], sort_keys=True, ensure_ascii=False)
        self.assertEqual(model1, model2)
        self.assertEqual(se.build_proposal_md(res1, META), se.build_proposal_md(res2, META))
        before = copy.deepcopy(res1["project_model"])
        good = json.dumps({"executive_summary": "A home-care booking platform.",
                           "business_understanding": "Manual today.",
                           "extra_features": [], "extra_risks": [],
                           "clarifying_questions": [], "competitor_leads": [],
                           "persona_notes": [], "proposal_narrative": "Draft."})
        out = enrich_brief(SAMPLE, res1, META, "Ollama (local, free)",
                           _transport=lambda *a: good, enabled=True)
        self.assertEqual(out["flagged_numbers"], [])
        self.assertEqual(res1["project_model"], before)  # rule results untouched


class IntakeGuards(unittest.TestCase):
    def test_empty_brief_refused(self):
        for text in ("", "   \n\t ", "!!! ---"):
            with self.assertRaises(BriefIntakeError):
                validate_brief_intake(text)
        self.assertEqual(classify_extracted_text("")["status"], "empty")

    def test_scanned_pdf_message(self):
        result = classify_extracted_text("", page_count=3)
        self.assertEqual(result["status"], "scanned_no_text")
        self.assertIn("scanned", result["message"])
        self.assertIn("NOT been scored", result["message"])
        # Through extract_brief_text with a mocked pypdf (not installed here):
        fake_page = types.SimpleNamespace(extract_text=lambda: "")
        fake_reader = types.SimpleNamespace(pages=[fake_page, fake_page])
        fake_pypdf = types.SimpleNamespace(PdfReader=lambda _b: fake_reader)
        with mock.patch.dict(sys.modules, {"pypdf": fake_pypdf}):
            text, note = extract_brief_text("brief.pdf", b"%PDF-fake")
        self.assertEqual(text, "")
        self.assertIn("scanned", note)
        with self.assertRaises(BriefIntakeError):
            validate_brief_intake(text, page_count=2)

    def test_bangla_flagged_unsupported_not_zero_scored(self):
        bangla = ("আমাদের একটি ওয়েবসাইট দরকার যেখানে রোগীরা অ্যাপয়েন্টমেন্ট "
                  "বুক করতে পারবেন এবং অনলাইনে পেমেন্ট করতে পারবেন।")
        lang = detect_language(bangla)
        self.assertEqual(lang["status"], "unsupported_bangla")
        self.assertFalse(lang["supported"])
        with self.assertRaises(BriefIntakeError) as ctx:
            validate_brief_intake(bangla)
        self.assertIn("unsupported", str(ctx.exception))
        self.assertIn("rather than scored", str(ctx.exception))

    def test_mixed_bangla_english_flagged(self):
        mixed = ("We need a website for patients to book appointments and pay online. "
                 "আমাদের রোগীদের জন্য একটি ওয়েবসাইট দরকার যেখানে তারা বুকিং দিতে পারবেন।")
        self.assertEqual(detect_language(mixed)["status"], "mixed_bangla_english")
        with self.assertRaises(BriefIntakeError):
            validate_brief_intake(mixed)

    def test_english_brief_passes(self):
        result = validate_brief_intake(SAMPLE)
        self.assertTrue(result["ok"])
        self.assertEqual(result["language"]["status"], "supported")


if __name__ == "__main__":
    unittest.main()
