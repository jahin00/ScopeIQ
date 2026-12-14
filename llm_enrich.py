"""
ScopeIQ — LLM Enrichment Layer
==============================
Adds language-model understanding ON TOP of the deterministic rule engine:

  - OpenAI (ChatGPT models)   via https://api.openai.com/v1/chat/completions
  - Grok (xAI)                via https://api.x.ai/v1/chat/completions (OpenAI-compatible)
  - Ollama (local, free)      via http://localhost:11434/api/chat

Design rules (the professional part — say them in interviews):
  1. The RULE ENGINE owns every number: completeness, feature effort,
     estimates, timelines. The LLM never sets or changes a figure; the prompt
     hands it the verified facts and forbids inventing new ones.
  2. After generation, verify_llm_numbers() scans the AI output and flags any
     number that appears neither in the verified facts nor in the brief
     itself — an automatic hallucination check, shown to the user.
  3. Competitor names from the LLM are labelled RESEARCH LEADS TO VERIFY,
     never facts — the same honesty rule as the research scaffold.
  4. The brief text is sent to the chosen provider (that is the point of the
     feature). Ollama keeps everything on the user's own machine. The UI says
     this plainly before anything is sent.
  5. API keys are passed in at call time (UI password field or environment
     variable). Never stored in code or files.
  6. No key / no internet / bad output -> a clear error and the rule-engine
     results stand untouched. The AI is an enhancement, never a dependency.
  7. OFF BY DEFAULT: enrich_brief() refuses unless enabled=True is passed
     explicitly (the UI checkbox defaults to off). payload_preview() shows
     the exact messages/destination that would leave the machine before any
     send. Brief text is never logged; rejection logs carry only the flagged
     number, provider and model.

Standard library only (urllib). Run `python llm_enrich.py` to self-test with a
mocked transport (no key or network needed).
"""
import json
import os
import re
import urllib.error
import urllib.request


LLM_ENABLED_BY_DEFAULT = False


class LLMError(Exception):
    """Friendly, user-facing AI error."""


PROVIDERS = {
    "OpenAI (ChatGPT)": {
        "base_url": "https://api.openai.com/v1", "default_model": "gpt-4o-mini",
        "needs_key": True, "key_env": "OPENAI_API_KEY",
        "key_help": "Get a key at platform.openai.com → API keys. A ChatGPT subscription does NOT include API credit.",
    },
    "Grok (xAI)": {
        "base_url": "https://api.x.ai/v1", "default_model": "grok-3-mini",
        "needs_key": True, "key_env": "XAI_API_KEY",
        "key_help": "Get a key at console.x.ai → API Keys. Grok's API is OpenAI-compatible.",
    },
    "Ollama (local, free)": {
        "base_url": "http://localhost:11434", "default_model": "qwen2.5:1.5b",
        "needs_key": False, "key_env": "",
        "key_help": "Free and offline: start Ollama, then `ollama pull qwen2.5:1.5b` (or qwen2.5:3b / llama3.1:8b for deeper analysis). Nothing leaves your laptop.",
    },
}

SYSTEM_PROMPT = """You are a senior business analyst reviewing a client brief for a web/software project.
You receive (a) the raw client brief and (b) VERIFIED FACTS produced by a deterministic analysis engine.

Hard rules:
1. NEVER invent or change numbers. Costs, days, weeks, percentages and counts may ONLY come from the VERIFIED FACTS or the brief itself. Do not estimate effort or prices.
2. Competitor or product names you mention are RESEARCH LEADS the analyst must verify — always phrase them that way, never as established market facts. Do not state market sizes, market shares or prices.
3. Be concrete and specific to THIS brief — quote its own details. No generic filler.
4. Reply with ONE JSON object only, no markdown fences, no commentary, matching exactly this schema:
{
  "executive_summary": "3-4 sentences: what this project is, its promise, its biggest risk",
  "business_understanding": "a short paragraph: the client's business, how they operate today, what changes if this succeeds",
  "extra_features": [{"name": "...", "rationale": "why this brief implies it", "moscow": "Must|Should|Could"}],
  "extra_risks": [{"risk": "...", "severity": "High|Medium|Low", "impact": "...", "mitigation": "..."}],
  "clarifying_questions": ["the sharpest questions to ask the client, beyond the obvious gaps"],
  "competitor_leads": [{"name_or_category": "...", "why_relevant": "...", "verify_note": "what to check about them"}],
  "persona_notes": ["one insight per user role in the brief: behaviour, constraints, design implication"],
  "proposal_narrative": "2 short paragraphs of proposal-ready prose: our understanding + the proposed approach (no numbers beyond the verified facts)"
}
Only include extra_features / extra_risks that the rule engine plausibly missed — do not repeat the verified facts back."""


def build_facts_pack(res: dict, meta: dict) -> dict:
    """The verified facts the LLM is allowed to use — all from the rule engine."""
    est = res["estimate"]
    return {
        "industry_detected": res["industry"],
        "brief_coverage": res["completeness_detail"]["coverage_label"],
        "estimability_verdict": res["completeness_detail"]["estimability_verdict"],
        "missing_elements": [m["element"] for m in res["missing"]],
        "roles_detected": res["roles"],
        "features_detected": [
            {"feature": r["feature"], "moscow": r["moscow"], "dev_days": int(r["dev_days"])}
            for _, r in res["features"].iterrows()] if len(res["features"]) else [],
        "risks_already_flagged": [r["risk"] for r in res["risks"]],
        "estimate": {"p50_days": est["p50_days"], "p80_days": est["p80_days"],
                     "p50_cost": est["cost"]["p50_cost"], "p80_cost": est["cost"]["p80_cost"],
                     "duration_p80_weeks_computed": est["duration"]["p80"]["weeks_computed"],
                     "currency": meta.get("currency", "BDT"),
                     "team_size": meta.get("team_size", 3),
                     "basis": "uncalibrated P50-P80 internal range, not a quote"},
        "solution_recommendation": res["recommendation"],
    }


def _allowed_numbers(res: dict, meta: dict, brief_text: str) -> set:
    """Every number the LLM may legitimately use: verified facts + the brief."""
    allowed = {50.0, 80.0}  # P50/P80 percentile labels
    def harvest(obj):
        if isinstance(obj, (int, float)):
            allowed.add(float(obj))
        elif isinstance(obj, dict):
            for v in obj.values():
                harvest(v)
        elif isinstance(obj, (list, tuple)):
            for v in obj:
                harvest(v)
    harvest(build_facts_pack(res, meta))
    for tok in re.findall(r"\d[\d,]*(?:\.\d+)?", brief_text or ""):
        try:
            allowed.add(float(tok.replace(",", "")))
        except ValueError:
            pass
    return allowed


def verify_llm_numbers(enrichment: dict, res: dict, meta: dict, brief_text: str) -> list:
    """Flag numbers in the AI output that come from neither the verified facts
    nor the brief. Small integers (<=12: list counts, 'phase 2', '24/7' style
    fragments excluded by the <=12 rule's companions) are tolerated; 24 and 7
    in '24/7' would flag — so '24/7' is whitelisted as a phrase pattern."""
    allowed = _allowed_numbers(res, meta, brief_text)
    text = json.dumps(enrichment, ensure_ascii=False)
    text = text.replace("24/7", " ")
    flagged = []
    for tok in re.findall(r"\d[\d,]*(?:\.\d+)?", text):
        try:
            v = float(tok.replace(",", ""))
        except ValueError:
            continue
        if v <= 12:  # small counts / ordinals / phase numbers are structural, not claims
            continue
        if v not in allowed and not any(abs(v - a) < 0.51 for a in allowed):
            flagged.append(tok)
    return sorted(set(flagged))


def _parse_json(raw: str) -> dict:
    raw = (raw or "").strip()
    raw = re.sub(r"^```(json)?\s*", "", raw)
    raw = re.sub(r"\s*```$", "", raw)
    start, end = raw.find("{"), raw.rfind("}")
    if start == -1 or end == -1:
        raise LLMError("The AI did not return JSON. Try again, or use a larger model (small local models struggle with strict JSON).")
    try:
        data = json.loads(raw[start:end + 1])
    except json.JSONDecodeError as e:
        raise LLMError(f"The AI returned malformed JSON ({e}). Try again, or switch model.")
    for key in ["executive_summary", "business_understanding", "extra_features", "extra_risks",
                "clarifying_questions", "competitor_leads", "persona_notes", "proposal_narrative"]:
        data.setdefault(key, "" if "summary" in key or "understanding" in key or "narrative" in key else [])
    return data


def _http_chat(messages, provider_name, cfg, model, api_key, timeout=120):
    """Default transport: OpenAI-compatible chat for OpenAI/Grok; native chat for Ollama."""
    if provider_name.startswith("Ollama"):
        url = cfg["base_url"] + "/api/chat"
        payload = {"model": model, "messages": messages, "stream": False,
                   "options": {"temperature": 0.3}}
        headers = {"Content-Type": "application/json"}
    else:
        url = cfg["base_url"] + "/chat/completions"
        payload = {"model": model, "messages": messages, "temperature": 0.3,
                   "response_format": {"type": "json_object"}}
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"}
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                 headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")[:300] if hasattr(e, "read") else ""
        raise LLMError(f"{provider_name} returned HTTP {e.code}. Check the model name and key. {detail}")
    except urllib.error.URLError as e:
        if provider_name.startswith("Ollama"):
            raise LLMError("Could not reach Ollama at localhost:11434. Start Ollama and pull the model first (ollama pull qwen2.5:1.5b).")
        raise LLMError(f"Network error reaching {provider_name}: {e.reason}")
    if provider_name.startswith("Ollama"):
        return body.get("message", {}).get("content", "")
    return body["choices"][0]["message"]["content"]


BRIEF_CHAR_LIMIT = 12000


def build_messages(brief_text: str, res: dict, meta: dict) -> list:
    """The exact messages that would be sent. Single construction site so the
    payload preview can never drift from the real send."""
    facts = build_facts_pack(res, meta)
    user_msg = ("VERIFIED FACTS (from the analysis engine — the only numbers you may use):\n"
                + json.dumps(facts, indent=1)
                + "\n\nCLIENT BRIEF:\n" + (brief_text or "")[:BRIEF_CHAR_LIMIT])
    return [{"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_msg}]


def payload_preview(brief_text: str, res: dict, meta: dict, provider_name: str,
                    model: str = "") -> dict:
    """Exact payload that WOULD leave the machine if enrichment is enabled.

    Nothing is sent and nothing is logged by calling this. The API key is
    never part of the preview.
    """
    cfg = PROVIDERS[provider_name]
    model = model or cfg["default_model"]
    messages = build_messages(brief_text, res, meta)
    local = provider_name.startswith("Ollama")
    return {
        "provider": provider_name, "model": model,
        "destination": cfg["base_url"] + ("/api/chat" if local else "/chat/completions"),
        "leaves_machine": not local,
        "messages": messages,
        "brief_chars_sent": min(len(brief_text or ""), BRIEF_CHAR_LIMIT),
        "brief_truncated": len(brief_text or "") > BRIEF_CHAR_LIMIT,
        "total_chars": sum(len(m["content"]) for m in messages),
        "warning": ("Local Ollama: nothing leaves this machine." if local else
                    f"Cloud provider: the brief text above will be sent to {provider_name}. "
                    "For confidential briefs use Ollama or do not enable enrichment."),
        "api_key_included": False,
    }


def enrich_brief(brief_text: str, res: dict, meta: dict, provider_name: str,
                 model: str = "", api_key: str = "", _transport=None,
                 enabled: bool = LLM_ENABLED_BY_DEFAULT) -> dict:
    """Run the LLM enrichment. OFF unless enabled=True is passed explicitly.

    Returns {data, flagged_numbers, rejection_log, provider, model}. The
    rejection log records flagged numbers only — never brief text.
    Rule-engine results (res) are never mutated.
    """
    if not enabled:
        raise LLMError("LLM enrichment is off by default and was not enabled. "
                       "Enable it explicitly (and review the payload preview) "
                       "before anything is sent.")
    cfg = PROVIDERS[provider_name]
    model = model or cfg["default_model"]
    key = api_key or (os.environ.get(cfg["key_env"], "") if cfg["key_env"] else "")
    if cfg["needs_key"] and not key:
        raise LLMError(f"No API key for {provider_name}. Paste one in the sidebar (it is never saved), or switch to Ollama (local, free). {cfg['key_help']}")
    messages = build_messages(brief_text, res, meta)
    transport = _transport or _http_chat
    raw = transport(messages, provider_name, cfg, model, key)
    data = _parse_json(raw)
    flagged = verify_llm_numbers(data, res, meta, brief_text)
    rejection_log = [{"flagged_number": tok, "provider": provider_name, "model": model,
                      "reason": "Number appears in neither the verified facts nor the brief; "
                                "treat as an LLM invention — do not quote it."}
                     for tok in flagged]
    return {"data": data, "flagged_numbers": flagged, "rejection_log": rejection_log,
            "provider": provider_name, "model": model}


if __name__ == "__main__":
    # Self-test with a mocked transport — no key, no network.
    import pandas as pd
    fake_res = {"industry": "Healthcare", "completeness": 60.0,
                "completeness_detail": {"coverage_label": "9/15 elements detected (7 specified, 2 vague, 6 absent)",
                                        "estimability_verdict": "Estimable with wide range"},
                "missing": [{"element": "Success metrics / KPIs"}],
                "roles": ["Customer / service user"],
                "features": pd.DataFrame([{"feature": "Booking", "moscow": "Must", "dev_days": 7}]),
                "risks": [{"risk": "Ambiguous language in the brief"}],
                "estimate": {"p50_days": 113.92, "p80_days": 121.19,
                             "cost": {"p50_cost": 911360, "p80_cost": 969520},
                             "duration": {"p80": {"weeks_computed": 10.1}}},
                "recommendation": "B"}
    fake_meta = {"currency": "BDT", "team_size": 3}
    good = json.dumps({"executive_summary": "A booking platform, P80 121.19 person-days.",
                       "business_understanding": "Manual today.",
                       "extra_features": [], "extra_risks": [], "clarifying_questions": [],
                       "competitor_leads": [], "persona_notes": [], "proposal_narrative": "We propose..."})
    out = enrich_brief("brief mentions 6 weeks", fake_res, fake_meta, "Ollama (local, free)",
                       _transport=lambda *a: good, enabled=True)
    assert out["flagged_numbers"] == [], out["flagged_numbers"]
    bad = json.dumps({"executive_summary": "The market is worth 45000 crore and will take 999 days.",
                      "business_understanding": "x", "extra_features": [], "extra_risks": [],
                      "clarifying_questions": [], "competitor_leads": [], "persona_notes": [],
                      "proposal_narrative": "y"})
    out2 = enrich_brief("brief", fake_res, fake_meta, "Ollama (local, free)", _transport=lambda *a: bad, enabled=True)
    assert "45000" in out2["flagged_numbers"] and "999" in out2["flagged_numbers"], out2["flagged_numbers"]
    try:
        enrich_brief("b", fake_res, fake_meta, "OpenAI (ChatGPT)", api_key="", enabled=True)
        raise SystemExit("missing-key path did not raise")
    except LLMError:
        pass
    print("llm_enrich self-test PASSED (mock transport, number guard, missing-key path)")
