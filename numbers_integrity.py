"""
ScopeIQ Phase 1 — numbers integrity.

Pure, deterministic helpers (standard library only) for:
  * brief-element completeness as absent / vague / specified, with critical
    blockers and an estimability verdict (never a bare percentage);
  * an elicitation register (question / why / owner / default / status);
  * three-point feature estimates whose spread is driven by linked open
    questions and risk flags, a seeded Beta-PERT Monte Carlo (P50/P80),
    independent vs fully-correlated bounds, and contingency DERIVED from
    the spread plus discrete-risk expected value (no flat completeness %,
    no double counting via each risk's in_spread flag);
  * a named-line estimate waterfall, disclosed duration maths with a focus
    factor, and a P50-P80 internal-cost range;
  * number provenance: every number in a generated document must trace to
    the ProjectModel or the brief.

All parameter values below are ANALYST ASSUMPTIONS, uncalibrated against
historical delivery data. They are labelled as such everywhere they surface.
No market sizes, competitor facts or prices are produced here.
"""
import math
import random
import re

ASSUMPTION_LABEL = "analyst assumption, uncalibrated"

# --------------------------------------------------------------------------
# 1. COMPLETENESS — absent / vague / specified
# --------------------------------------------------------------------------
# critical = gating element: without it the estimate is not defensible.
# specified_patterns = evidence strong enough to count as "specified";
# presence without it is "vague". Rubric text is shown to the user.
ELEMENT_RUBRIC = {
    "goals": {
        "critical": True, "owner": "Client sponsor",
        "why": "Without a measurable outcome, scope cannot be prioritised or evaluated after launch.",
        "default": "Assume the stated goal is directional only; agree a measurable target in discovery before fixing scope.",
        "specified_patterns": [r"\b(increase|reduce|grow|cut|raise|lower)\b[^.]{0,60}\b\d",
                               r"\btarget\b[^.]{0,40}\d", r"\bby \d+\s*%"],
        "rubric": "Specified = outcome with a number/target. Vague = goal stated without a measure. Absent = no goal."},
    "problem": {
        "critical": True, "owner": "Client sponsor / operations lead",
        "why": "The problem decides whether the requested solution is the right one; symptoms alone mislead scope.",
        "default": "Assume the described pain is the real problem; validate root cause in discovery interviews.",
        "specified_patterns": [r"\bcurrently\b", r"\bevery (week|day|month)\b", r"\b(manual|phone|notebook|spreadsheet|register)\b"],
        "rubric": "Specified = current process/pain described concretely. Vague = problem named only. Absent = solution requested with no problem."},
    "users": {
        "critical": True, "owner": "Client sponsor",
        "why": "User roles and volumes drive features, permissions, performance targets and support load.",
        "default": "Assume the detected roles; volumes unknown, so no capacity/performance commitment is made.",
        "specified_patterns": [r"\b\d+\s*(users|customers|patients|students|staff|people|members)\b",
                               r"\b(families|caregivers|nurses|admin|operations team|sellers|teachers)\b"],
        "rubric": "Specified = named roles (volumes ideally). Vague = generic 'users'. Absent = nobody identified."},
    "features": {
        "critical": True, "owner": "Client sponsor / product owner",
        "why": "The feature set is the estimate; an unbounded list cannot be priced.",
        "default": "Assume detected features are v1; anything unlisted is a change request.",
        "specified_patterns": [r"^\s*[-*•]\s+", r"\b(book|pay|login|register|search|dashboard|report)\w*\b[^.]{0,80}\b(book|pay|login|register|search|dashboard|report)\w*\b"],
        "rubric": "Specified = itemised feature list. Vague = feature areas named only. Absent = no features."},
    "platforms": {
        "critical": False, "owner": "Client sponsor",
        "why": "Each platform multiplies design, build and QA surface.",
        "default": "Assume responsive web only until platforms are confirmed.",
        "specified_patterns": [r"\bios\b", r"\bandroid\b", r"\bwebsite\b", r"\bweb app\b", r"\bdesktop\b"],
        "rubric": "Specified = platforms named. Vague = 'app'/'online' only. Absent = not mentioned."},
    "budget": {
        "critical": True, "owner": "Client sponsor / finance owner",
        "why": "Without a budget range the estimate cannot be fitted to affordability; scope negotiation has no anchor.",
        "default": "No budget assumed. Estimate is presented as a range to test against an undisclosed budget — provisional.",
        "specified_patterns": [r"\b(bdt|usd|taka|\$)\s?[\d,]+", r"\b\d+\s*(lakh|crore|thousand|million)\b",
                               r"\bbudget (of|is|around|up to)\b[^.]{0,30}\d"],
        "rubric": "Specified = amount or range. Vague = 'reasonable budget' with no figure. Absent = money never mentioned."},
    "timeline": {
        "critical": False, "owner": "Client sponsor",
        "why": "A fixed date forces scope/team trade-offs that must be explicit before signing.",
        "default": "Assume no fixed date; duration is a capacity-feasibility estimate, not a commitment.",
        "specified_patterns": [r"\bwithin \d+ (week|month)", r"\bin \d+ (week|month)", r"\bdeadline\b[^.]{0,40}\d",
                               r"\bby (january|february|march|april|may|june|july|august|september|october|november|december)\b"],
        "rubric": "Specified = date or duration. Vague = 'ASAP/soon'. Absent = no timing."},
    "integrations": {
        "critical": True, "owner": "Client sponsor / operations lead",
        "why": "Third-party integrations carry account access, sandbox, fees and failure modes outside the build team's control.",
        "default": "Assume only the named services; client provides accounts/API access. Unnamed integrations are out of scope.",
        "specified_patterns": [r"\bbkash\b", r"\bnagad\b", r"\bstripe\b", r"\bpaypal\b", r"\bsms\b",
                               r"\bgoogle maps\b", r"\bpayment gateway\b", r"\bapi\b"],
        "rubric": "Specified = services named. Vague = 'integrate with our system'. Absent = not mentioned."},
    "content": {
        "critical": True, "owner": "Client operations lead",
        "why": "Content/data readiness and migration are classic hidden effort; late content stalls launch.",
        "default": "Assume client supplies all content/data in usable format; NO data migration is included until audited.",
        "specified_patterns": [r"\bcontent (is|will be) (ready|provided)", r"\bwe (have|will provide) (the )?(content|data|images|logo)",
                               r"\bexisting (data|database|records)"],
        "rubric": "Specified = who supplies what, in what form. Vague = content mentioned. Absent = silent."},
    "metrics": {
        "critical": False, "owner": "Client sponsor",
        "why": "Without success measures there is no way to prove the project worked.",
        "default": "Assume launch KPIs will be agreed in discovery; analytics instrumentation is included, targets are not.",
        "specified_patterns": [r"\bkpi", r"\bconversion rate", r"\btarget of \d", r"\bmeasured by\b"],
        "rubric": "Specified = named KPI/target. Vague = 'reports/insights'. Absent = no measure."},
    "stakeholders": {
        "critical": False, "owner": "Client sponsor",
        "why": "One named decision maker prevents approval loops; unnamed authority stalls every phase.",
        "default": "Assume a single client decision maker will be named at kickoff; approvals assumed within 3 working days.",
        "specified_patterns": [r"\bdecision maker\b", r"\b\w+ will approve\b", r"\bfounder\b", r"\bcontact person\b"],
        "rubric": "Specified = approver role/person identified. Vague = approval mentioned. Absent = nobody."},
    "design": {
        "critical": False, "owner": "Client sponsor / brand owner",
        "why": "Existing brand/Figma assets cut design effort; starting from scratch adds it.",
        "default": "Assume design starts from scratch within the BA/design overhead line; no brand assets supplied.",
        "specified_patterns": [r"\bfigma\b", r"\bbrand guidelines\b", r"\bdesign (is )?(ready|provided)", r"\bwireframe"],
        "rubric": "Specified = assets exist/are supplied. Vague = logo/brand mentioned. Absent = silent."},
    "hosting": {
        "critical": False, "owner": "Client sponsor / IT owner",
        "why": "Hosting ownership affects deployment, costs and who holds production access.",
        "default": "Assume cloud hosting arranged during delivery; hosting fees excluded from the estimate.",
        "specified_patterns": [r"\bhosting\b", r"\baws\b", r"\bdomain\b", r"\bserver\b", r"\bcloud\b"],
        "rubric": "Specified = hosting/domain position stated. Vague = mentioned only. Absent = silent."},
    "maintenance": {
        "critical": False, "owner": "Client sponsor",
        "why": "Post-launch support expectations are a recurring cost, not part of build effort.",
        "default": "Assume no support contract is included; post-launch support is priced separately.",
        "specified_patterns": [r"\bsla\b", r"\bsupport (after|plan|contract)", r"\bmaintenance\b"],
        "rubric": "Specified = support expectation stated. Vague = mentioned. Absent = silent."},
    "competitors": {
        "critical": False, "owner": "Client sponsor",
        "why": "Reference products calibrate expectations; unnamed 'like X' comparisons hide scope.",
        "default": "Assume no reference product defines scope; competitor research is a scaffold task, not a fact source.",
        "specified_patterns": [r"\bcompetitor", r"\bsimilar to\b", r"\blike (the )?\w+ (app|website|platform)"],
        "rubric": "Specified = reference named with what to take from it. Vague = name-dropped only. Absent = none."},
}

_SEVERITY_WEIGHT = {"High": 3, "Medium": 2, "Low": 1}


def assess_completeness(elements, text):
    """elements: BRIEF_ELEMENTS-style list. Returns detail dict with per-element
    status absent/vague/specified, coverage counts, critical blockers and an
    estimability verdict. Detection is pattern-based; disclosed as such."""
    text = text or ""
    rows = []
    for el in elements:
        rubric = ELEMENT_RUBRIC.get(el["key"], {})
        evidence = None
        for p in el["patterns"]:
            m = re.search(p, text, flags=re.IGNORECASE | re.MULTILINE)
            if m:
                start = max(0, m.start() - 35)
                evidence = re.sub(r"\s+", " ", text[start:m.end() + 45]).strip()
                break
        if evidence is None:
            status = "absent"
        elif any(re.search(p, text, flags=re.IGNORECASE | re.MULTILINE)
                 for p in rubric.get("specified_patterns", [])):
            status = "specified"
        else:
            status = "vague"
        rows.append({
            "key": el["key"], "element": el["label"], "status": status,
            "critical": bool(rubric.get("critical")),
            "severity": el["severity"], "evidence": evidence,
            "question": el["question"], "why_it_matters": rubric.get("why", ""),
            "owner_role": rubric.get("owner", "Client sponsor"),
            "default_assumption": rubric.get("default", ""),
            "rubric": rubric.get("rubric", ""),
            "provenance": "stated" if status != "absent" else "inferred",
        })
    counts = {s: sum(1 for r in rows if r["status"] == s)
              for s in ("specified", "vague", "absent")}
    detected = counts["specified"] + counts["vague"]
    blockers = [r for r in rows if r["critical"] and r["status"] == "absent"]
    critical_vague = [r for r in rows if r["critical"] and r["status"] == "vague"]
    by_key = {r["key"]: r for r in rows}
    if (by_key.get("features", {}).get("status") == "absent"
            or by_key.get("users", {}).get("status") == "absent"
            or len(blockers) >= 2):
        verdict = "Not estimable"
        verdict_reason = ("Critical gating elements are absent ("
                          + ", ".join(r["element"] for r in blockers)
                          + "); any figure would be invented precision. Discovery first.")
    elif blockers or critical_vague:
        verdict = "Estimable with wide range"
        parts = []
        if blockers:
            parts.append("critical absent: " + ", ".join(r["element"] for r in blockers))
        if critical_vague:
            parts.append("critical vague: " + ", ".join(r["element"] for r in critical_vague))
        verdict_reason = ("Estimate is provisional (" + "; ".join(parts)
                          + "). The P50-P80 range, not a point figure, is the honest output.")
    else:
        verdict = "Estimable"
        verdict_reason = "All critical gating elements are specified; range reflects delivery uncertainty only."
    return {
        "elements": rows, "counts": counts, "total_elements": len(rows),
        "detected": detected,
        "coverage_label": f"{detected}/{len(rows)} elements detected "
                          f"({counts['specified']} specified, {counts['vague']} vague, {counts['absent']} absent)",
        "detection_disclosure": "Pattern-based detection of brief wording; presence is not quality. "
                                "A human BA confirms each element before relying on it.",
        "critical_blockers": [{"key": r["key"], "element": r["element"]} for r in blockers],
        "critical_vague": [{"key": r["key"], "element": r["element"]} for r in critical_vague],
        "estimability_verdict": verdict, "verdict_reason": verdict_reason,
    }


def build_elicitation_register(completeness_detail):
    """One row per absent/vague element: the discovery question plan."""
    rows = []
    for r in completeness_detail["elements"]:
        if r["status"] == "specified":
            continue
        priority = _SEVERITY_WEIGHT.get(r["severity"], 1) * (2 if r["critical"] else 1) \
            * (2 if r["status"] == "absent" else 1)
        rows.append({
            "id": f"GAP-{len(rows) + 1:03d}", "element_key": r["key"],
            "element": r["element"], "status": r["status"],
            "critical": r["critical"], "question": r["question"],
            "why_it_matters": r["why_it_matters"], "owner_role": r["owner_role"],
            "default_assumption": r["default_assumption"],
            "priority_score": priority,
            "priority": "High" if priority >= 8 else ("Medium" if priority >= 4 else "Low"),
            "answer_status": "Open — unanswered",
            "provenance": "inferred",
        })
    rows.sort(key=lambda x: -x["priority_score"])
    for i, row in enumerate(rows, 1):
        row["id"] = f"GAP-{i:03d}"
    return rows


# Which open questions widen which features' uncertainty. Commercial gaps
# (budget) deliberately link to nothing: they affect affordability, not effort.
GAP_FEATURE_LINKS = {
    "goals": ["reports", "dashboard"],
    "problem": ["booking", "checkout", "catalog"],
    "users": ["auth", "roles", "profiles"],
    "features": [],  # handled by verdict; linking to all would double-count
    "platforms": ["mobile"],
    "budget": [],
    "timeline": ["mobile"],
    "integrations": ["payments", "notifications", "api", "maps", "chat"],
    "content": ["catalog", "profiles", "cms", "reports"],
    "metrics": ["reports", "dashboard"],
    "stakeholders": ["dashboard", "roles"],
    "design": ["mobile", "dashboard", "profiles"],
    "hosting": ["api", "mobile"],
    "maintenance": [],
    "competitors": [],
}

_INTEGRATION_KEYS = {"payments", "notifications", "api", "maps", "chat"}
_MIGRATION_KEYS = {"catalog", "profiles", "dashboard", "reports", "cms"}
_REGULATORY_KEYS = {"auth", "roles", "profiles", "booking", "payments", "dashboard"}
_NEW_TECH_KEYS = {"ai", "chat", "mobile"}

# Right-skewed three-point spreads by uncertainty class (a = optimistic
# discount, b = pessimistic uplift). Uncalibrated analyst assumptions.
UNCERTAINTY_SPREADS = {"Low": (0.15, 0.30), "Medium": (0.25, 0.60), "High": (0.30, 1.00)}

# Named overhead lines as % of expected development effort.
DEFAULT_OVERHEADS = [
    {"key": "ba_design", "label": "BA / UX design", "pct": 15.0,
     "basis": "Discovery, requirements, UX/UI design. " + ASSUMPTION_LABEL + "."},
    {"key": "qa", "label": "QA & testing", "pct": 20.0,
     "basis": "Functional/integration/regression testing and UAT support. " + ASSUMPTION_LABEL + "."},
    {"key": "pm", "label": "Project management", "pct": 12.0,
     "basis": "Planning, coordination, reporting, change control. " + ASSUMPTION_LABEL + "."},
    {"key": "deployment_uat_training", "label": "Deployment, UAT & training", "pct": 8.0,
     "basis": "Environments, release, client UAT support, training and handover. "
              "Explicit line (previously hidden/absent). " + ASSUMPTION_LABEL + "."},
]

# Discrete risks: work NOT in feature sizing, priced as expected value.
# Everything else is in_spread=True (already in the three-point spread).
_DISCRETE_RISK_RULES = [
    ("payments without", 0.30, 4.0, "Gateway security/refund/reconciliation design if raised late"),
    ("health data", 0.30, 5.0, "Consent/access/retention rework for health data"),
    ("personal data", 0.25, 3.0, "Data-protection design (minimisation, deletion)"),
    ("no success metrics", 0.40, 2.0, "KPI definition + extra instrumentation if agreed late"),
]


def classify_risks(risks):
    """Annotate risks with in_spread + discrete expected value. Returns new list."""
    out = []
    for r in risks or []:
        row = dict(r)
        title = str(row.get("risk", "")).lower()
        match = next((x for x in _DISCRETE_RISK_RULES if x[0] in title), None)
        if match:
            _, prob, impact_days, note = match
            row.update({"in_spread": False, "discrete_probability": prob,
                        "discrete_impact_days": impact_days,
                        "discrete_expected_days": round(prob * impact_days, 2),
                        "discrete_basis": note + ". Probability/impact: " + ASSUMPTION_LABEL + "."})
        else:
            row.update({"in_spread": True, "discrete_probability": None,
                        "discrete_impact_days": None, "discrete_expected_days": 0.0,
                        "discrete_basis": "Uncertainty already carried in feature three-point spreads; "
                                          "adding EMV as well would double-count."})
        row.setdefault("provenance", "inferred")
        out.append(row)
    return out


def three_point_features(feature_rows, elicitation, industry=""):
    """feature_rows: dicts with key/name, moscow, dev_days (M).
    Spread class from linked open questions + flags."""
    open_keys = [g["element_key"] for g in elicitation or []]
    rows = []
    for f in feature_rows or []:
        key = f.get("key", "")
        linked = [k for k in open_keys if key in GAP_FEATURE_LINKS.get(k, [])]
        flags = []
        if key in _INTEGRATION_KEYS:
            flags.append("external integration")
        if key in _MIGRATION_KEYS and "content" in open_keys:
            flags.append("data/content unknown (migration risk)")
        if industry in ("Healthcare", "Finance / fintech") and key in _REGULATORY_KEYS:
            flags.append("regulatory/privacy-sensitive")
        if key in _NEW_TECH_KEYS:
            flags.append("new platform/tech surface")
        score = len(linked) + len(flags)
        klass = "Low" if score == 0 else ("Medium" if score <= 2 else "High")
        a, b = UNCERTAINTY_SPREADS[klass]
        m = float(f.get("dev_days", 0) or 0)
        o, p = m * (1 - a), m * (1 + b)
        e = (o + 4 * m + p) / 6
        sigma = (p - o) / 6
        rows.append({
            "key": key, "feature": f.get("feature") or f.get("name", ""),
            "moscow": f.get("moscow", ""), "most_likely_days": round(m, 2),
            "optimistic_days": round(o, 2), "pessimistic_days": round(p, 2),
            "expected_days": round(e, 2), "sigma_days": round(sigma, 3),
            "uncertainty_class": klass, "linked_open_questions": linked,
            "flags": flags,
            "spread_basis": f"{klass} uncertainty (-{int(a*100)}% / +{int(b*100)}%): "
                            f"{len(linked)} linked open question(s), {len(flags)} flag(s). "
                            + ASSUMPTION_LABEL + ".",
            "provenance": f.get("provenance", "stated"),
        })
    return rows


def _percentile(sorted_vals, q):
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, max(0, int(round(q * (len(sorted_vals) - 1)))))
    return sorted_vals[idx]


def monte_carlo_dev(three_point_rows, draws=10000, seed=42):
    """Seeded Beta-PERT Monte Carlo over development effort.
    Deterministic for a given seed/input. Independence assumed; correlation
    sensitivity is reported separately as bounds."""
    rng = random.Random(seed)
    totals = []
    params = []
    for r in three_point_rows:
        o, m, p = r["optimistic_days"], r["most_likely_days"], r["pessimistic_days"]
        if p <= o:
            params.append((o, p, None, None))
        else:
            alpha = 1 + 4 * (m - o) / (p - o)
            beta = 1 + 4 * (p - m) / (p - o)
            params.append((o, p, alpha, beta))
    betavariate = rng.betavariate
    fixed = sum(o for o, p, alpha, beta in params if alpha is None)
    variable = [(o, p - o, alpha, beta) for o, p, alpha, beta in params if alpha is not None]
    for _ in range(draws):
        total = fixed
        for o, span, alpha, beta in variable:
            total += o + span * betavariate(alpha, beta)
        totals.append(total)
    totals.sort()
    return {"draws": draws, "seed": seed,
            "p50_dev_days": round(_percentile(totals, 0.50), 2),
            "p80_dev_days": round(_percentile(totals, 0.80), 2),
            "mean_dev_days": round(sum(totals) / len(totals), 2) if totals else 0.0,
            "method": "Beta-PERT per feature, seeded Monte Carlo; features assumed independent "
                      "(see correlation bounds). " + ASSUMPTION_LABEL + "."}


def build_estimate(feature_rows, elicitation, risks, meta, industry="",
                   overheads=None, draws=10000, seed=42):
    """Full Phase-1 estimate: waterfall + MC range + derived contingency +
    disclosed duration + P50-P80 internal cost range."""
    meta = dict(meta or {})
    overheads = [dict(o) for o in (overheads or DEFAULT_OVERHEADS)]
    tp = three_point_features(feature_rows, elicitation, industry)
    dev_m = round(sum(r["most_likely_days"] for r in tp), 2)
    dev_expected = round(sum(r["expected_days"] for r in tp), 2)
    overhead_factor = sum(o["pct"] for o in overheads) / 100.0
    waterfall = [{"line": "Development (expected, three-point)", "days": dev_expected,
                  "basis": "Sum of per-feature E=(O+4M+P)/6; M = catalogue benchmark. "
                           + ASSUMPTION_LABEL + ".", "provenance": "assumed"}]
    for o in overheads:
        waterfall.append({"line": f"{o['label']} ({o['pct']:g}% of expected dev)",
                          "days": round(dev_expected * o["pct"] / 100.0, 2),
                          "basis": o["basis"], "provenance": "assumed"})
    # Sum the ROUNDED waterfall lines so the printed waterfall adds up exactly.
    expected_pre = round(sum(w["days"] for w in waterfall), 2)
    mc = monte_carlo_dev(tp, draws=draws, seed=seed)
    p50_pre = round(mc["p50_dev_days"] * (1 + overhead_factor), 2)
    p80_pre = round(mc["p80_dev_days"] * (1 + overhead_factor), 2)
    classified = classify_risks(risks)
    discrete_emv = round(sum(r["discrete_expected_days"] for r in classified), 2)
    spread_contingency = round(max(p80_pre - expected_pre, 0.0), 2)
    contingency = round(spread_contingency + discrete_emv, 2)
    planned_p80 = round(expected_pre + contingency, 2)
    p50_total = round(p50_pre + discrete_emv, 2)
    waterfall.append({"line": "Contingency (derived: P80 spread + discrete-risk EMV)",
                      "days": contingency,
                      "basis": f"P80-minus-expected spread {spread_contingency} days + discrete-risk "
                               f"expected value {discrete_emv} days (in_spread risks excluded, "
                               "no double count). Not a flat percentage.",
                      "provenance": "assumed"})
    waterfall.append({"line": "Planned total (P80 basis)", "days": planned_p80,
                      "basis": "Waterfall sum. Management reserve is a commercial decision and is NOT included.",
                      "provenance": "assumed"})
    # correlation bounds on the pre-contingency total (normal approx, labelled)
    sigma_indep = math.sqrt(sum(r["sigma_days"] ** 2 for r in tp)) * (1 + overhead_factor)
    sigma_corr = sum(r["sigma_days"] for r in tp) * (1 + overhead_factor)
    z80 = 0.8416
    bounds = {
        "independent_sigma_days": round(sigma_indep, 2),
        "independent_p80_days": round(expected_pre + z80 * sigma_indep, 2),
        "fully_correlated_sigma_days": round(sigma_corr, 2),
        "fully_correlated_p80_days": round(expected_pre + z80 * sigma_corr, 2),
        "basis": "Normal-approximation P80 = expected + 0.8416*sigma, shown only as correlation "
                 "sensitivity bounds around the Monte Carlo result.",
    }
    team = max(int(meta.get("team_size", 3) or 3), 1)
    focus = float(meta.get("focus_factor", 0.8) or 0.8)
    focus = min(max(focus, 0.1), 1.0)
    rate = float(meta.get("day_rate", 8000) or 8000)
    currency = meta.get("currency", "BDT")

    def duration(days):
        computed = days / (team * 5 * focus) if days else 0.0
        rounded = math.ceil(computed * 2) / 2 if computed else 0.0
        return {"person_days": round(days, 2), "weeks_computed": round(computed, 2),
                "weeks_rounded_up_half": rounded}

    dur50, dur80 = duration(p50_total), duration(planned_p80)
    phases_def = [("Discovery & requirements", 0.08), ("UX/UI design", 0.17),
                  ("Development", 0.55), ("QA & UAT", 0.12), ("Launch & handover", 0.08)]
    phases = [{"phase": name, "days": round(planned_p80 * share, 1),
               "weeks": round(planned_p80 * share / (team * 5 * focus), 2)}
              for name, share in phases_def]
    return {
        "method": "Three-point (Beta-PERT) Monte Carlo + named overhead waterfall + derived contingency. "
                  "Uncalibrated: no historical delivery data. Range, not a quote.",
        "three_point": tp,
        "dev_most_likely_days": dev_m, "dev_expected_days": dev_expected,
        "overheads": overheads, "overhead_factor": round(overhead_factor, 4),
        "waterfall": waterfall,
        "expected_pre_contingency_days": expected_pre,
        "monte_carlo": mc,
        "p50_days": p50_total, "p80_days": planned_p80,
        "contingency_days": contingency,
        "contingency_spread_days": spread_contingency,
        "contingency_discrete_emv_days": discrete_emv,
        "contingency_basis": "Derived: (Monte Carlo P80 - expected) + sum(probability x impact) "
                             "for discrete risks only (in_spread=False).",
        "management_reserve_days": None,
        "management_reserve_note": "Left empty — a commercial decision for a human, never auto-added.",
        "correlation_bounds": bounds,
        "risks_classified": classified,
        "duration": {
            "formula": "weeks = person_days / (team_size x 5 working days x focus_factor)",
            "team_size": team, "focus_factor": focus,
            "focus_factor_basis": ASSUMPTION_LABEL + " (meetings, support, context-switching).",
            "p50": dur50, "p80": dur80,
            "label": "Capacity-feasibility only: assumes work parallelises across the team; "
                     "no critical-path analysis. Not a delivery-date commitment.",
        },
        "cost": {
            "currency": currency, "day_rate": rate,
            "rate_basis": "User-supplied blended day rate; internal estimate only — excludes margin, "
                          "tax/VAT, hosting, licences, third-party fees and post-go-live support.",
            "p50_cost": int(round(p50_total * rate)),
            "p80_cost": int(round(planned_p80 * rate)),
            "label": "Internal P50-P80 cost range at the user-supplied rate. Not a price or quote.",
        },
        "phases": phases,
        # ---- compatibility keys (existing app/LLM/handover readers) ----
        "dev_days": dev_m,
        "design_days": waterfall[1]["days"], "qa_days": waterfall[2]["days"],
        "pm_days": waterfall[3]["days"],
        "subtotal_days": expected_pre,
        "contingency_pct": round(contingency / expected_pre * 100, 1) if expected_pre else 0.0,
        "likely_days": planned_p80, "low_days": p50_total, "high_days": planned_p80,
        "likely_cost": int(round(planned_p80 * rate)),
        "low_cost": int(round(p50_total * rate)),
        "high_cost": int(round(planned_p80 * rate)),
        "likely_weeks": dur80["weeks_rounded_up_half"],
    }


# --------------------------------------------------------------------------
# Number provenance
# --------------------------------------------------------------------------
def _harvest_numbers(obj, out):
    if isinstance(obj, bool):
        return
    if isinstance(obj, (int, float)):
        for nd in (0, 1, 2):
            out.add(round(float(obj), nd))
        out.add(float(obj))
    elif isinstance(obj, dict):
        for v in obj.values():
            _harvest_numbers(v, out)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _harvest_numbers(v, out)
    elif isinstance(obj, str):
        for tok in re.findall(r"\d[\d,]*(?:\.\d+)?", obj):
            try:
                out.add(float(tok.replace(",", "")))
            except ValueError:
                pass


def check_number_provenance(document_text, model, brief_text=""):
    """Return sorted list of numbers in the document that trace to neither
    the model nor the brief. Percentile labels P50/P80 are allowed labels."""
    allowed = {50.0, 80.0}
    _harvest_numbers(model, allowed)
    _harvest_numbers(brief_text or "", allowed)
    flagged = []
    for tok in re.findall(r"\d[\d,]*(?:\.\d+)?", document_text or ""):
        try:
            val = float(tok.replace(",", ""))
        except ValueError:
            continue
        if val not in allowed and round(val, 1) not in allowed and round(val) not in allowed:
            flagged.append(tok)
    return sorted(set(flagged))
