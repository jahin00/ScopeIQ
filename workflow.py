"""
ScopeIQ Phase 4 workflow logic — pure functions, no Streamlit.

Stepper mapping (existing tabs mapped into steps, nothing lost), human
fact review (confirm/edit/reject — 'confirmed' only by human action),
and brief v1 -> v2 model diff on stable IDs (element keys, feature keys,
gap element_keys).
"""
import copy
import hashlib

STEPS = ["Intake", "Understand", "Gaps", "Scope", "Estimate", "Review", "Export"]

# Every pre-Phase-4 tab appears exactly once; three new sections added.
STEP_SECTIONS = {
    "Intake": ["Intake & Project File"],
    "Understand": ["Overview", "Facts Review", "Research"],
    "Gaps": ["Gaps & Risks"],
    "Scope": ["Solution Plan", "Industry Pack", "Features & Scope",
              "Process & Stakeholders", "User Flows"],
    "Estimate": ["Estimate"],
    "Review": ["Traceability", "Brief v1→v2 Diff", "AI Enrichment"],
    "Export": ["Scope & Approach & Handover"],
}

REVIEW_STATUSES = ("unreviewed", "confirmed", "edited_unconfirmed", "rejected")

STATUS_LABELS = {
    "unreviewed": "○ UNREVIEWED",
    "confirmed": "✅ CONFIRMED (human)",
    "edited_unconfirmed": "✏️ EDITED — UNCONFIRMED",
    "rejected": "⛔ REJECTED (human)",
}


def fact_id_for(fact_text: str) -> str:
    """Stable ID from the original fact text: unchanged facts keep their
    ID across brief versions; an edited fact keeps the ID stored in the
    model (its original text is preserved alongside)."""
    return "FACT-" + hashlib.sha1((fact_text or "").encode("utf-8")).hexdigest()[:8]


def with_fact_review_defaults(model: dict) -> dict:
    """Deep copy with fact IDs + review fields. Never auto-confirms:
    generated facts start 'unreviewed' whatever their provenance."""
    out = copy.deepcopy(model)
    seen = {}
    for fact in out.get("facts", []):
        base = fact.get("id") or fact_id_for(fact.get("original_fact") or fact.get("fact", ""))
        fid, n = base, 2
        while fid in seen:
            fid = f"{base}-{n}"
            n += 1
        seen[fid] = True
        fact["id"] = fid
        fact.setdefault("original_fact", fact.get("fact", ""))
        fact.setdefault("original_provenance", fact.get("provenance", "inferred"))
        if fact.get("review_status") not in REVIEW_STATUSES:
            # A loaded model may carry human-confirmed facts; keep those,
            # everything else starts unreviewed.
            fact["review_status"] = ("confirmed" if fact.get("provenance") == "confirmed"
                                     else "unreviewed")
    return out


def apply_fact_review(model: dict, fact_id: str, action: str,
                      edited_text: str = None, reviewer: str = "BA (human)",
                      reviewed_on: str = None) -> dict:
    """Return a new model with one fact reviewed. Actions:
    confirm | edit (stays unconfirmed) | edit_confirm | reject | reset.
    'confirmed' provenance is set only here, by explicit human action."""
    if action not in ("confirm", "edit", "edit_confirm", "reject", "reset"):
        raise ValueError(f"Unknown fact-review action: {action!r}")
    out = with_fact_review_defaults(model)
    for fact in out.get("facts", []):
        if fact["id"] != fact_id:
            continue
        if action in ("edit", "edit_confirm"):
            text = (edited_text or "").strip()
            if not text:
                raise ValueError("Edited fact text must not be empty")
            fact["fact"] = text
        if action in ("confirm", "edit_confirm"):
            fact["review_status"] = "confirmed"
            fact["provenance"] = "confirmed"
            fact["reviewed_by"] = reviewer
            fact["reviewed_on"] = reviewed_on
        elif action == "edit":
            fact["review_status"] = "edited_unconfirmed"
            fact["provenance"] = fact.get("original_provenance", "inferred")
            fact["reviewed_by"] = reviewer
            fact["reviewed_on"] = reviewed_on
        elif action == "reject":
            fact["review_status"] = "rejected"
            fact["provenance"] = fact.get("original_provenance", "inferred")
            fact["reviewed_by"] = reviewer
            fact["reviewed_on"] = reviewed_on
        else:  # reset
            fact["fact"] = fact.get("original_fact", fact.get("fact", ""))
            fact["review_status"] = "unreviewed"
            fact["provenance"] = fact.get("original_provenance", "inferred")
            fact.pop("reviewed_by", None)
            fact.pop("reviewed_on", None)
        return out
    raise ValueError(f"No fact with id {fact_id!r} in this model")


def fact_review_summary(model: dict) -> dict:
    model = with_fact_review_defaults(model)
    counts = {s: 0 for s in REVIEW_STATUSES}
    for fact in model.get("facts", []):
        counts[fact["review_status"]] += 1
    counts["total"] = len(model.get("facts", []))
    return counts


def facts_markdown(model: dict) -> str:
    """Facts register for export. Edits/confirms flow through; rejected
    facts are listed separately and excluded from the relied-on set."""
    model = with_fact_review_defaults(model)
    summary = fact_review_summary(model)
    lines = ["# Facts register — provenance & human review (Draft)",
             "",
             f"Reviewed: {summary['confirmed']} confirmed, "
             f"{summary['edited_unconfirmed']} edited-unconfirmed, "
             f"{summary['rejected']} rejected, {summary['unreviewed']} unreviewed "
             f"of {summary['total']}. 'Confirmed' means a human confirmed it "
             "in ScopeIQ; generated facts are never auto-confirmed.",
             "", "## Relied-on facts (not rejected)"]
    for fact in model.get("facts", []):
        if fact["review_status"] == "rejected":
            continue
        lines.append(f"- [{STATUS_LABELS[fact['review_status']]}] "
                     f"[{fact.get('provenance', 'inferred')}] {fact['fact']} "
                     f"(source: {fact.get('source', '—')})")
        if fact["fact"] != fact.get("original_fact"):
            lines.append(f"  - Original generated wording: {fact['original_fact']}")
    rejected = [f for f in model.get("facts", []) if f["review_status"] == "rejected"]
    lines += ["", "## Rejected by human review (excluded above)"]
    lines += [f"- [⛔ REJECTED] {f['fact']}" for f in rejected] or ["- None."]
    return "\n".join(lines) + "\n"


def _by(rows, key):
    return {r.get(key): r for r in rows or [] if r.get(key) is not None}


def diff_models(v1: dict, v2: dict) -> dict:
    """Impact list between two ProjectModels, keyed on stable IDs:
    completeness element keys, feature catalogue keys, gap element_keys."""
    e1 = _by(v1.get("completeness", {}).get("elements"), "key")
    e2 = _by(v2.get("completeness", {}).get("elements"), "key")
    elements_changed = [
        {"key": k, "element": e2[k].get("element", k),
         "from_status": e1[k].get("status"), "to_status": e2[k].get("status")}
        for k in sorted(e1.keys() & e2.keys())
        if e1[k].get("status") != e2[k].get("status")]

    f1, f2 = _by(v1.get("features"), "key"), _by(v2.get("features"), "key")
    features_added = [f2[k].get("feature", k) for k in sorted(f2.keys() - f1.keys())]
    features_removed = [f1[k].get("feature", k) for k in sorted(f1.keys() - f2.keys())]
    features_changed = []
    for k in sorted(f1.keys() & f2.keys()):
        changes = {field: (f1[k].get(field), f2[k].get(field))
                   for field in ("moscow", "dev_days")
                   if f1[k].get(field) != f2[k].get(field)}
        if changes:
            features_changed.append({"key": k, "feature": f2[k].get("feature", k),
                                     "changes": changes})

    g1 = _by(v1.get("elicitation_register"), "element_key")
    g2 = _by(v2.get("elicitation_register"), "element_key")
    gaps_new = [g2[k].get("element", k) for k in sorted(g2.keys() - g1.keys())]
    gaps_resolved = [g1[k].get("element", k) for k in sorted(g1.keys() - g2.keys())]
    gaps_changed = [
        {"element_key": k, "element": g2[k].get("element", k),
         "from_status": g1[k].get("status"), "to_status": g2[k].get("status")}
        for k in sorted(g1.keys() & g2.keys())
        if g1[k].get("status") != g2[k].get("status")]

    def _num(model, *path):
        cur = model
        for p in path:
            if not isinstance(cur, dict):
                return None
            cur = cur.get(p)
        return cur if isinstance(cur, (int, float)) else None

    estimate = {}
    for label, path in (("p50_days", ("estimate", "p50_days")),
                        ("p80_days", ("estimate", "p80_days")),
                        ("p50_cost", ("estimate", "cost", "p50_cost")),
                        ("p80_cost", ("estimate", "cost", "p80_cost"))):
        a, b = _num(v1, *path), _num(v2, *path)
        estimate[label] = {"v1": a, "v2": b,
                           "delta": round(b - a, 2) if a is not None and b is not None else None}

    health = {}
    for key in ("fr_coverage_pct", "orphan_count", "untestable_ac_count",
                "unmeasurable_nfr_count", "error_count", "warning_count"):
        a = _num(v1, "traceability_health", key)
        b = _num(v2, "traceability_health", key)
        if a is not None or b is not None:
            health[key] = {"v1": a, "v2": b,
                           "delta": round(b - a, 2) if a is not None and b is not None else None}

    r1 = {r.get("risk") for r in v1.get("risks", [])}
    r2 = {r.get("risk") for r in v2.get("risks", [])}
    return {
        "verdict": {"v1": v1.get("completeness", {}).get("estimability_verdict"),
                    "v2": v2.get("completeness", {}).get("estimability_verdict")},
        "coverage": {"v1": v1.get("completeness", {}).get("coverage_label"),
                     "v2": v2.get("completeness", {}).get("coverage_label")},
        "elements_changed": elements_changed,
        "features_added": features_added,
        "features_removed": features_removed,
        "features_changed": features_changed,
        "gaps_new": gaps_new,
        "gaps_resolved": gaps_resolved,
        "gaps_changed": gaps_changed,
        "estimate": estimate,
        "traceability_health": health,
        "risks_added": sorted(x for x in r2 - r1 if x),
        "risks_removed": sorted(x for x in r1 - r2 if x),
    }


def diff_markdown(diff: dict) -> str:
    lines = ["# Brief v1 → v2 impact list (Draft)", "",
             f"- Estimability verdict: {diff['verdict']['v1']} → {diff['verdict']['v2']}",
             f"- Coverage: {diff['coverage']['v1']} → {diff['coverage']['v2']}",
             "", "## Brief elements changed"]
    lines += [f"- {c['element']}: {c['from_status']} → {c['to_status']}"
              for c in diff["elements_changed"]] or ["- None."]
    lines += ["", "## Features",
              f"- Added: {', '.join(diff['features_added']) or 'none'}",
              f"- Removed: {', '.join(diff['features_removed']) or 'none'}"]
    lines += [f"- Changed {c['feature']}: " + ", ".join(
        f"{k} {a} → {b}" for k, (a, b) in c["changes"].items())
        for c in diff["features_changed"]]
    lines += ["", "## Gaps",
              f"- New: {', '.join(diff['gaps_new']) or 'none'}",
              f"- Resolved: {', '.join(diff['gaps_resolved']) or 'none'}"]
    lines += [f"- Changed {c['element']}: {c['from_status']} → {c['to_status']}"
              for c in diff["gaps_changed"]]
    lines += ["", "## Estimate (uncalibrated range)"]
    lines += [f"- {k}: {v['v1']} → {v['v2']} (delta {v['delta']:+})"
              if v["delta"] is not None else f"- {k}: {v['v1']} → {v['v2']}"
              for k, v in diff["estimate"].items()]
    lines += ["", "## Traceability health"]
    lines += [f"- {k}: {v['v1']} → {v['v2']} (delta {v['delta']:+})"
              if v["delta"] is not None else f"- {k}: {v['v1']} → {v['v2']}"
              for k, v in diff["traceability_health"].items()] or ["- Not available."]
    lines += ["", "## Risks",
              f"- Added: {'; '.join(diff['risks_added']) or 'none'}",
              f"- Removed: {'; '.join(diff['risks_removed']) or 'none'}"]
    return "\n".join(lines) + "\n"
