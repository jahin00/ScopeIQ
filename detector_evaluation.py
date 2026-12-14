"""ScopeIQ Phase 3 — brief-element detector evaluation.

Runs assess_completeness() over the synthetic labelled corpus in
test_briefs/synthetic/ and reports, per element and overall:
  * exact 3-class (absent/vague/specified) accuracy;
  * presence precision/recall (non-absent vs absent);
  * specified precision/recall (specified vs not-specified);
  * the 3x3 confusion matrix.

Ground-truth labels are DRAFT (drafted by Muse from the rubric) and pending
Jahin's spot-check, so these numbers are provisional. The detector was not
tuned against this corpus; results are reported as measured, misses included.

Run:  python3 detector_evaluation.py   (rewrites docs/DETECTOR_EVALUATION.md)
"""
import json
import os

from numbers_integrity import assess_completeness
from scope_engine import BRIEF_ELEMENTS

HERE = os.path.dirname(os.path.abspath(__file__))
CORPUS_DIR = os.path.join(HERE, "test_briefs", "synthetic")
MANIFEST = os.path.join(CORPUS_DIR, "manifest.json")
REPORT = os.path.join(HERE, "docs", "DETECTOR_EVALUATION.md")
STATUSES = ("absent", "vague", "specified")


def load_corpus():
    with open(MANIFEST, encoding="utf-8") as fh:
        manifest = json.load(fh)
    briefs = []
    for entry in manifest["briefs"]:
        with open(os.path.join(CORPUS_DIR, entry["file"]), encoding="utf-8") as fh:
            briefs.append({**entry, "text": fh.read()})
    return manifest, briefs


def _pr(tp, fp, fn):
    precision = tp / (tp + fp) if (tp + fp) else None
    recall = tp / (tp + fn) if (tp + fn) else None
    return precision, recall


def evaluate():
    manifest, briefs = load_corpus()
    elements = manifest["elements"]
    per_element = {k: {"n": 0, "exact": 0,
                       "presence": [0, 0, 0],   # tp, fp, fn
                       "specified": [0, 0, 0]}
                   for k in elements}
    confusion = {t: {p: 0 for p in STATUSES} for t in STATUSES}
    misses = []
    for brief in briefs:
        detail = assess_completeness(BRIEF_ELEMENTS, brief["text"])
        predicted = {r["key"]: r["status"] for r in detail["elements"]}
        for key in elements:
            truth, pred = brief["labels"][key], predicted[key]
            row = per_element[key]
            row["n"] += 1
            row["exact"] += int(truth == pred)
            confusion[truth][pred] += 1
            for name, positive in (("presence", lambda s: s != "absent"),
                                   ("specified", lambda s: s == "specified")):
                t_pos, p_pos = positive(truth), positive(pred)
                if t_pos and p_pos:
                    row[name][0] += 1
                elif p_pos and not t_pos:
                    row[name][1] += 1
                elif t_pos and not p_pos:
                    row[name][2] += 1
            if truth != pred:
                misses.append({"brief": brief["id"], "element": key,
                               "truth": truth, "predicted": pred})
    total = sum(r["n"] for r in per_element.values())
    exact = sum(r["exact"] for r in per_element.values())

    def overall(name):
        tp = sum(r[name][0] for r in per_element.values())
        fp = sum(r[name][1] for r in per_element.values())
        fn = sum(r[name][2] for r in per_element.values())
        p, r = _pr(tp, fp, fn)
        return {"tp": tp, "fp": fp, "fn": fn, "precision": p, "recall": r}

    presence_overall = overall("presence")
    specified_overall = overall("specified")
    for row in per_element.values():
        row["accuracy"] = row["exact"] / row["n"] if row["n"] else None
        for name in ("presence", "specified"):
            p, r = _pr(*row[name])
            row[name] = {"tp": row[name][0], "fp": row[name][1],
                         "fn": row[name][2], "precision": p, "recall": r}
    return {
        "manifest": {k: manifest[k] for k in
                     ("corpus", "synthetic", "ground_truth_status", "note")},
        "brief_count": len(briefs),
        "domains": sorted({b["domain"] for b in briefs}),
        "elements": elements, "per_element": per_element,
        "total_labels": total, "exact_matches": exact,
        "exact_accuracy": exact / total if total else None,
        "presence_overall": presence_overall,
        "specified_overall": specified_overall,
        "confusion": confusion, "misses": misses,
    }


def _fmt(v):
    return "n/a" if v is None else f"{v:.3f}"


def render_markdown(res):
    lines = [
        "# ScopeIQ brief-element detector evaluation",
        "",
        f"Corpus: {res['brief_count']} synthetic briefs "
        f"({', '.join(res['domains'])}) in `test_briefs/synthetic/`, "
        f"{res['total_labels']} element labels (15 per brief).",
        "",
        "> **Provisional:** ground-truth labels are draft (drafted by Muse from the "
        "rubric in `numbers_integrity.ELEMENT_RUBRIC`) and pending Jahin's spot-check. "
        "The detector was not tuned against this corpus; numbers below are as measured, "
        "misses included. Small corpus (n=12 briefs) — treat per-element figures as "
        "indicative, not statistically tight.",
        "",
        "## Headline",
        "",
        f"- Exact 3-class (absent/vague/specified) accuracy: "
        f"**{res['exact_matches']}/{res['total_labels']} = {_fmt(res['exact_accuracy'])}**",
        f"- Presence detection (non-absent vs absent): precision "
        f"**{_fmt(res['presence_overall']['precision'])}**, recall "
        f"**{_fmt(res['presence_overall']['recall'])}** "
        f"(TP {res['presence_overall']['tp']}, FP {res['presence_overall']['fp']}, "
        f"FN {res['presence_overall']['fn']})",
        f"- Specified detection (specified vs not): precision "
        f"**{_fmt(res['specified_overall']['precision'])}**, recall "
        f"**{_fmt(res['specified_overall']['recall'])}** "
        f"(TP {res['specified_overall']['tp']}, FP {res['specified_overall']['fp']}, "
        f"FN {res['specified_overall']['fn']})",
        "",
        "## Per element",
        "",
        "| Element | Exact acc. | Presence P | Presence R | Specified P | Specified R |",
        "|---|---|---|---|---|---|",
    ]
    for key in res["elements"]:
        r = res["per_element"][key]
        lines.append(
            f"| {key} | {_fmt(r['accuracy'])} | {_fmt(r['presence']['precision'])} | "
            f"{_fmt(r['presence']['recall'])} | {_fmt(r['specified']['precision'])} | "
            f"{_fmt(r['specified']['recall'])} |")
    lines += ["", "## Confusion matrix (rows = truth, columns = predicted)", "",
              "| truth \\ predicted | absent | vague | specified |", "|---|---|---|---|"]
    for t in STATUSES:
        c = res["confusion"][t]
        lines.append(f"| {t} | {c['absent']} | {c['vague']} | {c['specified']} |")
    lines += ["", f"## Misses ({len(res['misses'])})", ""]
    if res["misses"]:
        lines += ["| Brief | Element | Truth | Predicted |", "|---|---|---|---|"]
        for m in res["misses"]:
            lines.append(f"| {m['brief']} | {m['element']} | {m['truth']} | {m['predicted']} |")
    else:
        lines.append("None.")
    lines += ["",
              "## How to read this",
              "",
              "- Presence precision/recall answers: does the detector notice the element "
              "is mentioned at all?",
              "- Specified precision/recall answers the harder question: does it correctly "
              "judge whether the mention carries concrete detail? This drives the "
              "estimability verdict, so it is the number to watch.",
              "- Known pattern limits visible in the misses: synonym wording the patterns "
              "do not cover (false absents) and keyword co-occurrence read as an itemised "
              "feature list (false specified). Fixing these by tuning to this corpus would "
              "inflate the figures; any pattern change needs fresh labelled briefs.",
              "",
              "Reproduce: `python3 detector_evaluation.py` (rewrites this file).",
              ""]
    return "\n".join(lines)


def main():
    res = evaluate()
    os.makedirs(os.path.dirname(REPORT), exist_ok=True)
    with open(REPORT, "w", encoding="utf-8") as fh:
        fh.write(render_markdown(res))
    print(f"briefs={res['brief_count']} labels={res['total_labels']} "
          f"exact={res['exact_matches']}/{res['total_labels']} "
          f"({_fmt(res['exact_accuracy'])}) "
          f"presence P={_fmt(res['presence_overall']['precision'])} "
          f"R={_fmt(res['presence_overall']['recall'])} "
          f"specified P={_fmt(res['specified_overall']['precision'])} "
          f"R={_fmt(res['specified_overall']['recall'])}")
    print(f"wrote {REPORT}")


if __name__ == "__main__":
    main()
