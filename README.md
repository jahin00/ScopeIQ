# ScopeIQ — traceable scope-and-effort basis from a client brief

ScopeIQ turns a raw client brief (text, PDF, DOCX) into a **traceable scope-and-effort appendix**: what is known, what is missing, what is assumed, and what the work plausibly costs in effort — with uncertainty shown, not hidden. It does **not** produce a commercial proposal, a price, or market research. Pricing, terms and client commitments belong to a human (and, in this portfolio, to the separate Client Intelligence & Proposal Platform, which would consume ScopeIQ's ProjectModel JSON rather than re-estimate).

> Repository URL: add after first push (none claimed yet).

## Three questions it answers
1. **Is this brief estimable?** Absent/vague/specified coverage of 15 brief elements, critical blockers, and a verdict — *Not estimable / Estimable with wide range / Estimable* — never a bare percentage.
2. **What is the scope, and can it be traced?** OBJ → BR → FR/NFR → AC → TC graph with automated integrity checks (orphans, dangling references, coverage, priority and estimate mapping), scope in/out, ACD log, elicitation register.
3. **What effort range is defensible?** Three-point spread driven by linked open questions, seeded Beta-PERT Monte Carlo P50/P80, named overhead waterfall, contingency derived from the spread — no flat percentage, no single point estimate.

## Run
```bash
pip install -r requirements.txt
streamlit run app.py --server.port 8502
```
Windows: double-click `Launch ScopeIQ.bat` (port 8502). Sample: load `sample_brief.txt` (fictional home-healthcare brief with deliberate gaps).

## Architecture
`brief_files.py` (intake, scanned-PDF/Bangla detection) → `scope_engine.py` (deterministic rules; owns every number) → `numbers_integrity.py` (coverage, estimability, waterfall, Monte Carlo) + `traceability.py` (graph checks, AC lint) → `project_model.py` (single ProjectModel JSON, `.scopeiq.json`, schema_version 1) → `workflow.py` + `app.py` (Intake → Understand → Gaps → Scope → Estimate → Review → Export stepper, confirm/edit facts, brief v1→v2 diff) → tiered handover pack + Jira CSV. Optional `llm_enrich.py` is **off by default**, shows a payload preview, and `verify_llm_numbers()` rejects numbers not derived from the model; live LLM behaviour is untested.

## Formulas (all parameters labelled assumption / user input / derived)
- Per feature: most-likely M from sizing rules; uncertainty class from linked open questions + flags (integration, migration, regulatory, new tech); O/P right-skewed around M (uncalibrated analyst assumptions).
- Expected effort E = (O + 4M + P)/6; Monte Carlo Beta-PERT (seeded, reproducible) reports P50/P80 with independent and fully-correlated bounds.
- Waterfall: dev days → named overheads (BA/design, QA, PM, deployment/UAT/training), each with % and basis → contingency = (P80 − expected) + discrete-risk EMV for risks flagged not-in-spread (no double counting); management reserve left empty for a human.
- Duration = effort / (team × 5 × focus factor), computed and rounded weeks both shown; capacity-feasibility only, no critical-path claim.
- Cost = effort range × user-supplied rate, labelled internal estimate excluding margin, tax, hosting, licences and post-go-live support. Not a quote.

## Sample walkthrough (verified, pinned in tests)
Fictional healthcare sample brief: verdict **Estimable with wide range**; **P50 113.92 / P80 121.19 person-days**; internal cost range BDT 911,360–969,520 at the sample rate; P80 duration 10.1 weeks computed (team 3, focus 0.8). This replaced an earlier indefensible point estimate (116.4 pd, flat contingency, undisclosed week rounding) — see `docs/CASE_STUDY.md`.

## Detector evaluation (provisional)
12 synthetic briefs, 180 element labels drafted from the rubric and **pending the author's spot-check**; detector not tuned on this corpus. Presence precision **0.989**, recall **0.729**; exact 3-class accuracy 0.761. Full table and misses: `docs/DETECTOR_EVALUATION.md`. Treat as indicative, not statistically tight.

## Tests
67 tests (Phases 1–4) plus Phase 5 packaging tests: `python -m unittest discover -p 'test_phase*.py'` (~1 minute; Monte Carlo and metamorphic suites dominate). CI runs the same commands (`.github/workflows/tests.yml`); first push is its first real run.

## Limitations and NOT list
- No invented market sizes, competitor names or prices; research output is a scaffold of categories and tasks.
- No binding quote, commercial terms, auto-approved RACI, or compliance conclusions; artefacts are Draft until a human reviews them.
- Estimates are uncalibrated (no historical delivery dataset); ranges are planning-grade, not accuracy claims.
- Rule-based detection misses novel features; presence recall 0.729 (provisional) means gaps can be under-flagged.
- Desktop-first Streamlit tool; not accessibility-audited. No real client briefs in this repo; sample data is fictional/synthetic.
- Relationship: IntegrityIQ applies the same quality-engineering pattern to data; ScopeIQ applies it to requirements. Client Intelligence owns commercial proposals and would consume the ProjectModel JSON. The three do not share data or code.

See `CLAIMS.md` for the claim ledger, `docs/DEMO_SCRIPT.md`, `docs/SCREENSHOTS.md`, `docs/CV_BULLETS.md`.
