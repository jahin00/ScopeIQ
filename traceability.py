"""
ScopeIQ Phase 2 — traceability graph validation, acceptance-criteria lint,
health metrics, ADR/benefits registers, tiered handover manifest and
Jira/Azure backlog export.

Deterministic only. Nothing here invents thresholds, benefits, approvals or
market facts: unknown values stay ``<<TBC with client>>`` / ``TO CONFIRM`` and
every generated register is a Draft for human decision.
"""
import csv
import io
import re
from collections import Counter, defaultdict

from numbers_integrity import check_number_provenance

ID_PATTERNS = {
    "OBJ": re.compile(r"^OBJ-\d{3,}$"), "BR": re.compile(r"^BR-\d{3,}$"),
    "FR": re.compile(r"^FR-\d{3,}$"), "NFR": re.compile(r"^NFR-\d{3,}$"),
    "AC": re.compile(r"^AC-\d{3,}$"), "TC": re.compile(r"^TC-\d{3,}$"),
    "ADR": re.compile(r"^ADR-\d{3,}$"), "BEN": re.compile(r"^BEN-\d{3,}$"),
}
MOSCOW_RANK = {"Must": 0, "Should": 1, "Could": 2, "Won't": 3, "Wont": 3}
WEASEL_WORDS = ["user-friendly", "user friendly", "fast", "appropriate", "easy",
                "easily", "seamless", "robust", "intuitive", "efficient",
                "simple", "modern", "best quality", "as soon as possible"]
TBC = "<<TBC with client>>"
_STOP = set("the a an and or of to in on for with is are be by at from as it "
            "this that user users system should can will when then given".split())


def _issue(code, severity, item, message):
    return {"code": code, "severity": severity, "item": item, "message": message}


def _tokens(text):
    return {t for t in re.findall(r"[a-z0-9]+", (text or "").lower())
            if t not in _STOP and len(t) > 2}


def jaccard(a, b):
    ta, tb = _tokens(a), _tokens(b)
    return round(len(ta & tb) / len(ta | tb), 3) if ta and tb else 0.0


# --------------------------------------------------------------------------
# Graph construction from the engine result
# --------------------------------------------------------------------------

def build_graph(res):
    """Normalise res['traceability'] + features into a validator graph."""
    trace = res.get("traceability", {})
    feats = res.get("features")
    feat_rows = ([dict(r) for _, r in feats.iterrows()]
                 if hasattr(feats, "iterrows") else list(feats or []))
    feat_by_name = {f["feature"]: f for f in feat_rows}
    objectives = [dict(o) for o in trace.get("objectives", [])]
    brs = []
    for b in trace.get("business_requirements", []):
        b = dict(b)
        b.setdefault("moscow", "Must" if b["requirement"].startswith(
            "Provide the feature set") else "Should")
        b.setdefault("objective_ids", [b["objective_id"]] if b.get("objective_id") else [])
        brs.append(b)
    requirements, acs, tcs, features = [], [], [], []
    for row in trace.get("rows", []):
        rid = row["requirement_id"]
        ac_ids = [a.strip() for a in str(row.get("ac_ids", "")).split(",") if a.strip()]
        gwt = row.get("gwt_acceptance", [])
        feat = feat_by_name.get(row["requirement"], {})
        raw_criteria = [a.strip() for a in str(feat.get("acceptance_criteria", "")).split(" | ")
                        if a.strip()]
        requirements.append({
            "id": rid, "kind": "FR" if row["type"] == "Functional" else "NFR",
            "text": row["requirement"], "moscow": row.get("moscow", "Should"),
            "br_ids": [row["br_id"]] if row.get("br_id") else [],
            "ac_ids": ac_ids, "feature_key": feat.get("key", ""),
            "evidence": row.get("evidence", ""), "status": "Draft",
            "legitimate_source": row.get("legitimate_source", "")})
        for j, ac_id in enumerate(ac_ids):
            text = raw_criteria[j] if j < len(raw_criteria) else (
                gwt[j] if j < len(gwt) else row["requirement"])
            acs.append({"id": ac_id, "requirement_id": rid, "text": text,
                        "gwt": gwt[j] if j < len(gwt) else "",
                        "label": "AC candidate — Draft, confirm with client",
                        "status": "Draft"})
        for tc in row.get("test_cases", []):
            # One TC per AC in engine order; link positionally.
            idx = len([t for t in tcs if t["requirement_id"] == rid])
            tcs.append({"id": tc["id"], "requirement_id": rid,
                        "ac_id": ac_ids[idx] if idx < len(ac_ids) else "",
                        "scenario": tc.get("scenario", ""), "status": tc.get("status", "Not run")})
        if row["type"] == "Functional":
            features.append({"key": feat.get("key", rid), "name": row["requirement"],
                             "moscow": row.get("moscow", "Should"),
                             "dev_days": float(feat.get("dev_days", 0) or 0),
                             "requirement_id": rid})
    dev_total = round(sum(f["dev_days"] for f in features
                          if f["moscow"] != "Won't"), 2)
    return {"objectives": objectives, "business_requirements": brs,
            "requirements": requirements, "acceptance_criteria": acs,
            "test_cases": tcs, "features": features,
            "dev_total_days": dev_total, "extra_edges": []}


# --------------------------------------------------------------------------
# AC lint
# --------------------------------------------------------------------------

_UNIT = re.compile(r"\b\d+(?:\.\d+)?\s*(%|seconds?|secs?|ms|minutes?|hours?|days?|"
                   r"users?|concurrent|mb|gb|requests?|rps|tps|records?|"
                   r"attempts?|times?|x\b)", re.I)
_NEGATIVE = re.compile(r"\b(invalid|reject|block|fail|error|denied|unauthori[sz]ed|"
                       r"missing|duplicate|exceed|expired|not allowed|cannot|"
                       r"prevent|empty|incorrect|without)\b", re.I)


def lint_ac(ac, requirement=None):
    """Lint one AC candidate. Returns list of issues (never rewrites text)."""
    text = ac.get("text", "") if isinstance(ac, dict) else str(ac)
    item = ac.get("id", "AC") if isinstance(ac, dict) else "AC"
    issues = []
    low = text.lower()
    for w in WEASEL_WORDS:
        if re.search(r"\b" + re.escape(w) + r"\b", low):
            issues.append(_issue("ac_weasel_word", "warning", item,
                                 f"Weasel word '{w}' is not testable; replace with a "
                                 f"measurable threshold {TBC}."))
    if requirement:
        sim = jaccard(text, requirement.get("text", ""))
        if sim > 0.7:
            issues.append(_issue("ac_circular", "warning", item,
                                 f"AC restates its requirement (Jaccard {sim} > 0.7); "
                                 "state an observable outcome instead."))
        if requirement.get("kind") == "NFR" and not _UNIT.search(text):
            issues.append(_issue("nfr_unmeasurable", "error", item,
                                 f"NFR acceptance has no number+unit; threshold is {TBC}, "
                                 "never invented."))
    # One behaviour: multiple ' and then ' / semicolon clauses is a smell.
    if len(re.findall(r"\band then\b|;", low)) >= 2:
        issues.append(_issue("ac_multiple_behaviours", "warning", item,
                             "AC appears to bundle multiple behaviours; split it."))
    if not text.strip():
        issues.append(_issue("ac_empty", "error", item, "Acceptance criterion is empty."))
    return issues


def lint_all_acs(graph):
    reqs = {r["id"]: r for r in graph.get("requirements", [])}
    issues = []
    for ac in graph.get("acceptance_criteria", []):
        issues += lint_ac(ac, reqs.get(ac.get("requirement_id")))
    # Negative / boundary case per Must FR.
    by_req = defaultdict(list)
    for ac in graph.get("acceptance_criteria", []):
        by_req[ac.get("requirement_id")].append(ac)
    for r in graph.get("requirements", []):
        if r.get("kind") == "FR" and r.get("moscow") == "Must":
            if not any(_NEGATIVE.search(a.get("text", "")) for a in by_req.get(r["id"], [])):
                issues.append(_issue(
                    "must_fr_no_negative_ac", "warning", r["id"],
                    "Must FR has no negative/boundary AC candidate; add one "
                    f"(thresholds {TBC}) before sign-off."))
    return issues


# --------------------------------------------------------------------------
# Graph validator
# --------------------------------------------------------------------------

def _all_nodes(graph):
    nodes = []
    for o in graph.get("objectives", []):
        nodes.append((o["id"], "OBJ", o))
    for b in graph.get("business_requirements", []):
        nodes.append((b["id"], "BR", b))
    for r in graph.get("requirements", []):
        nodes.append((r["id"], r.get("kind", "FR"), r))
    for a in graph.get("acceptance_criteria", []):
        nodes.append((a["id"], "AC", a))
    for t in graph.get("test_cases", []):
        nodes.append((t["id"], "TC", t))
    return nodes


def _edges(graph):
    """(child, parent) dependency edges for cycle detection."""
    edges = []
    for b in graph.get("business_requirements", []):
        for oid in (b["objective_ids"] if "objective_ids" in b else ([b["objective_id"]] if b.get("objective_id") else [])):
            edges.append((b["id"], oid))
    for r in graph.get("requirements", []):
        for bid in r.get("br_ids", []):
            edges.append((r["id"], bid))
    for a in graph.get("acceptance_criteria", []):
        if a.get("requirement_id"):
            edges.append((a["id"], a["requirement_id"]))
    for t in graph.get("test_cases", []):
        if t.get("ac_id"):
            edges.append((t["id"], t["ac_id"]))
    for e in graph.get("extra_edges", []):
        edges.append((e[0], e[1]))
    return edges


def _has_cycle(edges):
    adj = defaultdict(list)
    for child, parent in edges:
        adj[child].append(parent)
    state = {}

    def visit(n, stack):
        state[n] = 1
        for m in adj.get(n, []):
            if state.get(m) == 1:
                return stack + [m]
            if state.get(m, 0) == 0:
                found = visit(m, stack + [m])
                if found:
                    return found
        state[n] = 2
        return None

    for n in list(adj):
        if state.get(n, 0) == 0:
            found = visit(n, [n])
            if found:
                return found
    return None


def validate_graph(graph):
    """Return {issues, errors, warnings, health}. Errors block 'clean' status;
    legitimate-source orphans are warnings, never silently passed."""
    issues = []
    nodes = _all_nodes(graph)
    ids = [n[0] for n in nodes]
    id_set = set(ids)
    for dup, count in Counter(ids).items():
        if count > 1:
            issues.append(_issue("duplicate_id", "error", dup,
                                 f"ID {dup} appears {count} times."))
    for nid, kind, _ in nodes:
        pat = ID_PATTERNS.get(kind)
        if pat and not pat.match(str(nid)):
            issues.append(_issue("malformed_id", "error", str(nid),
                                 f"ID '{nid}' does not match {kind}-NNN format."))
    # Dangling references.
    for child, parent in _edges(graph):
        if parent not in id_set:
            issues.append(_issue("dangling_reference", "error", child,
                                 f"{child} references missing {parent}."))
        if child not in id_set:
            issues.append(_issue("dangling_reference", "error", child,
                                 f"Edge from missing {child} to {parent}."))
    objs = graph.get("objectives", [])
    brs = graph.get("business_requirements", [])
    reqs = graph.get("requirements", [])
    acs = graph.get("acceptance_criteria", [])
    tcs = graph.get("test_cases", [])
    br_by_id = {b["id"]: b for b in brs}
    req_by_id = {r["id"]: r for r in reqs}
    ac_by_id = {a["id"]: a for a in acs}

    def orphan(node, code, what):
        legit = str(node.get("legitimate_source", "")).strip()
        if legit:
            issues.append(_issue("legitimate_orphan", "warning", node["id"],
                                 f"{node['id']} has no {what} but a legitimate source "
                                 f"is recorded ({legit}); confirm in discovery."))
        else:
            issues.append(_issue(code, "error", node["id"],
                                 f"{node['id']} has no {what} and no legitimate source "
                                 "recorded — unjustified artefact."))

    # Forward coverage + backward orphans.
    br_objectives = set()
    for b in brs:
        parents = b["objective_ids"] if "objective_ids" in b else ([b["objective_id"]] if b.get("objective_id") else [])
        br_objectives.update(parents)
        if not parents:
            orphan(b, "orphan_br", "parent objective")
    for o in objs:
        if o["id"] not in br_objectives:
            issues.append(_issue("objective_uncovered", "error", o["id"],
                                 f"{o['id']} has no business requirement."))
    req_brs = set()
    for r in reqs:
        req_brs.update(r.get("br_ids", []))
        if not r.get("br_ids"):
            orphan(r, "orphan_requirement", "parent BR")
        if not r.get("ac_ids"):
            issues.append(_issue("requirement_no_ac", "error", r["id"],
                                 f"{r['id']} has no acceptance criteria."))
        for ac_id in r.get("ac_ids", []):
            if ac_id not in ac_by_id:
                issues.append(_issue("dangling_reference", "error", r["id"],
                                     f"{r['id']} lists missing {ac_id}."))
    for b in brs:
        if b["id"] not in req_brs:
            issues.append(_issue("br_uncovered", "warning", b["id"],
                                 f"{b['id']} is served by no FR/NFR."))
    ac_reqs = {a.get("requirement_id") for a in acs}
    for a in acs:
        if not a.get("requirement_id"):
            orphan(a, "orphan_ac", "parent requirement")
    tc_acs = {t.get("ac_id") for t in tcs}
    for a in acs:
        if a["id"] not in tc_acs:
            issues.append(_issue("ac_no_tc", "error", a["id"],
                                 f"{a['id']} has no test case."))
    for t in tcs:
        if not t.get("ac_id"):
            orphan(t, "orphan_tc", "parent AC")
    # Priority consistency.
    for r in reqs:
        if r.get("kind") == "FR" and r.get("moscow") == "Must" and r.get("br_ids"):
            ranks = [MOSCOW_RANK.get(br_by_id[b].get("moscow", "Should"), 1)
                     for b in r["br_ids"] if b in br_by_id]
            if ranks and min(ranks) >= MOSCOW_RANK["Could"]:
                issues.append(_issue("priority_inconsistency", "error", r["id"],
                                     f"Must {r['id']} traces only to Could/Won't BR(s)."))
    # Estimate mapping.
    features = graph.get("features", [])
    feat_req_ids = [f.get("requirement_id") for f in features]
    for f in features:
        if not f.get("requirement_id") or f["requirement_id"] not in req_by_id:
            issues.append(_issue("feature_unmapped", "error", f.get("name", "?"),
                                 "Estimated feature maps to no FR (orphan days)."))
        if f.get("moscow") in ("Won't", "Wont") and float(f.get("dev_days", 0) or 0) != 0:
            issues.append(_issue("wont_has_days", "error", f.get("name", "?"),
                                 "Won't feature carries dev-days; must be 0."))
    for r in reqs:
        if r.get("kind") == "FR" and r["id"] not in feat_req_ids:
            issues.append(_issue("fr_unestimated", "error", r["id"],
                                 f"{r['id']} maps to no estimated feature (unestimated scope)."))
    total = round(sum(float(f.get("dev_days", 0) or 0) for f in features
                      if f.get("moscow") not in ("Won't", "Wont")), 2)
    declared = graph.get("dev_total_days")
    if declared is not None and abs(total - float(declared)) > 0.01:
        issues.append(_issue("dev_total_mismatch", "error", "estimate",
                             f"Sum of feature dev-days {total} != declared dev total {declared}."))
    cycle = _has_cycle(_edges(graph))
    if cycle:
        issues.append(_issue("cycle", "error", " -> ".join(cycle),
                             "Traceability graph contains a cycle; must be a DAG."))
    issues += lint_all_acs(graph)
    health = health_metrics(graph, issues)
    return {"issues": issues,
            "errors": [i for i in issues if i["severity"] == "error"],
            "warnings": [i for i in issues if i["severity"] == "warning"],
            "health": health}


def health_metrics(graph, issues=None):
    reqs = graph.get("requirements", [])
    frs = [r for r in reqs if r.get("kind") == "FR"]
    nfrs = [r for r in reqs if r.get("kind") == "NFR"]
    acs = graph.get("acceptance_criteria", [])
    tcs = graph.get("test_cases", [])
    tc_acs = {t.get("ac_id") for t in tcs}
    covered_fr = sum(1 for r in frs if r.get("ac_ids") and
                     all(a in tc_acs for a in r["ac_ids"]))
    lint = lint_all_acs(graph)
    untestable = len({i["item"] for i in lint if i["code"] in
                      ("ac_weasel_word", "ac_circular", "ac_empty")})
    unmeasurable = len({i["item"] for i in lint if i["code"] == "nfr_unmeasurable"})
    if issues is None:
        issues = validate_graph(graph)["issues"]
    orphans = sum(1 for i in issues if i["code"].startswith("orphan_") or
                  i["code"] == "legitimate_orphan")
    return {
        "counts": {"objectives": len(graph.get("objectives", [])),
                   "br": len(graph.get("business_requirements", [])),
                   "fr": len(frs), "nfr": len(nfrs),
                   "ac": len(acs), "tc": len(tcs),
                   "features": len(graph.get("features", []))},
        "fr_coverage_pct": round(covered_fr / len(frs) * 100, 1) if frs else 0.0,
        "ac_tc_coverage_pct": round(len([a for a in acs if a["id"] in tc_acs]) /
                                    len(acs) * 100, 1) if acs else 0.0,
        "orphan_count": orphans,
        "untestable_ac_count": untestable,
        "unmeasurable_nfr_count": unmeasurable,
        "must_fr_no_negative_ac": sum(1 for i in lint
                                      if i["code"] == "must_fr_no_negative_ac"),
        "error_count": sum(1 for i in issues if i["severity"] == "error"),
        "warning_count": sum(1 for i in issues if i["severity"] == "warning"),
        "dev_total_days": graph.get("dev_total_days"),
        "status": "Draft — health panel always shown, gaps never hidden",
    }


# --------------------------------------------------------------------------
# ID stability registry
# --------------------------------------------------------------------------

def assign_stable_ids(items, prefix, registry, key_fn):
    """Assign/reuse IDs by stable key. Removed items' IDs stay reserved in
    the registry and are never reused for a different item."""
    registry = dict(registry or {})
    used = set(registry.values())
    out = []
    for item in items:
        key = key_fn(item)
        if key not in registry:
            n = 1
            while f"{prefix}-{n:03d}" in used:
                n += 1
            registry[key] = f"{prefix}-{n:03d}"
            used.add(registry[key])
        out.append({**item, "id": registry[key]})
    return out, registry


# --------------------------------------------------------------------------
# Cross-file counts + number provenance
# --------------------------------------------------------------------------

_COUNT_LABELS = [("objectives", r"objectives?\D{0,12}(\d+)"),
                 ("br", r"\bBR\D{0,12}(\d+)"), ("fr", r"\bFR\D{0,12}(\d+)"),
                 ("nfr", r"\bNFR\D{0,12}(\d+)"), ("ac", r"\bAC\D{0,12}(\d+)"),
                 ("tc", r"\bTC\D{0,12}(\d+)")]


def check_cross_file_counts(documents, graph):
    """documents: {name: text}. Any explicit 'FR: n' style count that
    disagrees with the graph is an error; absence is not."""
    counts = health_metrics(graph, [])["counts"]
    issues = []
    for name, text in (documents or {}).items():
        for key, pat in _COUNT_LABELS:
            for m in re.finditer(pat, text or "", flags=re.I):
                # Skip ID references like FR-001.
                if re.match(r"-\d", (text or "")[m.end() - len(m.group(1)):]):
                    continue
                if int(m.group(1)) != counts[key]:
                    issues.append(_issue(
                        "cross_file_count_mismatch", "error", name,
                        f"{name} states {key}={m.group(1)} but graph has {counts[key]}."))
    return issues


def check_documents_number_provenance(documents, model, brief_text=""):
    """Every number in every generated document must trace to model/brief."""
    return {name: check_number_provenance(text, model, brief_text)
            for name, text in (documents or {}).items()}


# --------------------------------------------------------------------------
# ADR + benefits registers (Draft, TO CONFIRM)
# --------------------------------------------------------------------------

def build_adr_register(res):
    adrs = []
    options = res.get("stack_options", [])
    if options:
        adrs.append({
            "id": "ADR-001", "decision": "Proposed technology stack (TO CONFIRM)",
            "context": res.get("recommendation", ""),
            "alternatives": "; ".join(o["option"] for o in options),
            "trade_offs": "; ".join(o["tradeoffs"] for o in options),
            "status": "Proposed — Draft, TO CONFIRM with client/architect",
            "owner": "Solution architect (TO CONFIRM)", "confidence": "Low — uncalibrated"})
    for layer in res.get("layers", []):
        adrs.append({
            "id": f"ADR-{len(adrs) + 1:03d}",
            "decision": f"{layer['layer']}: {layer['plan']} (TO CONFIRM)",
            "context": layer.get("notes", ""), "alternatives": TBC,
            "trade_offs": TBC,
            "status": "Proposed — Draft, TO CONFIRM with client/architect",
            "owner": "Solution architect (TO CONFIRM)", "confidence": "Low — uncalibrated"})
    return adrs


def build_benefits_register(res):
    benefits = []
    for obj in res.get("traceability", {}).get("objectives", []):
        benefits.append({
            "id": f"BEN-{len(benefits) + 1:03d}", "objective_id": obj["id"],
            "benefit": obj["objective"], "baseline": "Unknown — not measured",
            "target": TBC, "measurement": TBC,
            "owner": "Business owner (TO CONFIRM)",
            "frequency": TBC, "evidence_status": "Not measured — Draft, TO CONFIRM",
            "status": "Draft"})
    return benefits


# --------------------------------------------------------------------------
# Tiered pack manifest, document control, backlog export
# --------------------------------------------------------------------------

PACK_TIERS = {
    "decision": {"audience": "Client / sponsor (decision)",
                 "files": ["02_scope_and_approach_draft.md", "01_requirements_BRD.md",
                           "07_estimate.csv", "06_gaps_and_risks.csv",
                           "16_adr_and_benefits_registers.md"]},
    "ba_architecture": {"audience": "BA / architecture",
                        "files": ["11_traceability_matrix.md", "12_asis_tobe_process.md",
                                  "13_stakeholders_raci_change.md",
                                  "14_evidence_and_risk_register.md",
                                  "03_research_scaffold.md", "10_industry_pack_and_nfr.md",
                                  "17_traceability_health.md"]},
    "delivery": {"audience": "Delivery / QA team",
                 "files": ["05_features_scope.csv", "09_acceptance_criteria.md",
                           "04_user_flows.md", "15_three_point_estimate_and_assumptions.md",
                           "18_backlog_jira.csv", "19_backlog_azure_devops.csv",
                           "08_original_brief.txt", "00_project_model.scopeiq.json",
                           "00_pack_index.md"]},
}


def document_control(filename, brief_sha256, version="0.1-draft", generated_on=""):
    tier = next((t for t, v in PACK_TIERS.items() if filename in v["files"]), "unassigned")
    return (f"<!-- Document control: file={filename} | version={version} | "
            f"status=Draft (not reviewed/approved) | tier={tier} | "
            f"brief_sha256={brief_sha256} | generated_on={generated_on or 'TO CONFIRM'} -->\n")


def pack_index_md(brief_sha256, generated_on=""):
    lines = ["# Handover pack index — tiered by audience (all Draft)", "",
             "Every file carries document control (version/date/status/brief hash). "
             "Nothing here is approved until a human reviews and signs off.", ""]
    for tier, spec in PACK_TIERS.items():
        lines.append(f"## {tier} — {spec['audience']}")
        lines += [f"- `{f}`" for f in spec["files"]]
        lines.append("")
    return document_control("00_pack_index.md", brief_sha256,
                            generated_on=generated_on) + "\n".join(lines)


_PRIORITY = {"Must": "Highest", "Should": "High", "Could": "Medium", "Won't": "Lowest"}


def backlog_rows(graph):
    ac_by_req = {}
    for a in graph.get("acceptance_criteria", []):
        ac_by_req.setdefault(a["requirement_id"], []).append(a)
    rows = []
    for r in graph.get("requirements", []):
        acs = ac_by_req.get(r["id"], [])
        rows.append({
            "id": r["id"], "summary": f"[{r['id']}] {r['text']}",
            "type": "Story" if r["kind"] == "FR" else "Task",
            "priority": _PRIORITY.get(r.get("moscow", "Should"), "Medium"),
            "moscow": r.get("moscow", ""),
            "description": ("AC candidates (Draft, confirm with client):\n" +
                            "\n".join(f"- {a['id']}: {a['text']}" for a in acs) +
                            f"\nTraceability: BR {', '.join(r.get('br_ids', [])) or 'NONE — orphan'}"
                            f"\nThresholds not stated are {TBC}; do not invent."),
            "labels": f"scopeiq;{r['kind'].lower()};draft"})
    return rows


def backlog_jira_csv(graph):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Summary", "Issue Type", "Priority", "Description", "Labels"])
    for r in backlog_rows(graph):
        w.writerow([r["summary"], r["type"], r["priority"], r["description"], r["labels"]])
    return buf.getvalue()


def backlog_azure_csv(graph):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["ID", "Work Item Type", "Title", "State", "Priority", "Description", "Tags"])
    prio = {"Highest": 1, "High": 2, "Medium": 3, "Lowest": 4}
    for r in backlog_rows(graph):
        w.writerow([r["id"], "User Story" if r["type"] == "Story" else "Task",
                    r["summary"], "New", prio[r["priority"]], r["description"],
                    r["labels"].replace(";", "; ")])
    return buf.getvalue()
