"""
ScopeIQ — Automated Business Analysis & Solution Planning Platform.

Upload (or paste) a raw client brief and ScopeIQ runs the BA pipeline:
completeness check -> gap & risk detection -> research scaffold -> solution
plan -> features & scope -> user flows -> cost/time estimate -> proposal ->
requirements handover pack. Deterministic and evidence-based: every finding
quotes the brief. No market facts are ever invented.
"""
import hashlib
import io
import os
import re

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
import streamlit.components.v1 as components

from scope_engine import analyse_brief, build_proposal_md, build_handover_pack, estimate_from_features, change_impact
from numbers_integrity import DEFAULT_OVERHEADS
from traceability import backlog_jira_csv, backlog_azure_csv, PACK_TIERS
import json as _json
from brief_files import SUPPORTED_EXTENSIONS, extract_brief_text, validate_brief_intake, BriefIntakeError
from llm_enrich import PROVIDERS, enrich_brief, payload_preview, LLMError, LLM_ENABLED_BY_DEFAULT
from project_model import model_from_json, model_to_json
from workflow import (STEPS, STEP_SECTIONS, STATUS_LABELS, apply_fact_review,
                      diff_markdown, diff_models, fact_review_summary,
                      facts_markdown, with_fact_review_defaults)

_ICON_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "scopeiq.png")
st.set_page_config(page_title="ScopeIQ", layout="wide",
                   page_icon=_ICON_PATH if os.path.exists(_ICON_PATH) else "🧭")

TABS = ["Overview", "Research", "Solution Plan", "Industry Pack", "Features & Scope", "Traceability",
        "Process & Stakeholders", "User Flows", "Gaps & Risks", "Estimate", "AI Enrichment", "Scope & Approach & Handover"]
SEV_COLORS = {"High": "#f85149", "Medium": "#d29922", "Low": "#8b949e"}
MOSCOW_COLORS = {"Must": "#f85149", "Should": "#d29922", "Could": "#4c8dff", "Won't": "#8b949e"}

st.markdown("""
<style>
  .block-container { padding-top: 1.2rem; max-width: 98%; }
  [data-testid="stAppDeployButton"] { display: none !important; }
  #MainMenu { visibility: hidden !important; }
  footer { visibility: hidden !important; }
  [data-testid="stStatusWidget"] { visibility: hidden !important; }
  html, body, [class*="css"] { font-family: "Segoe UI", system-ui, -apple-system, sans-serif; }
  [data-testid="stMetric"] { background: rgba(127,127,127,0.09); border: 1px solid rgba(127,127,127,0.30);
      border-radius: 14px; padding: 0.7rem 0.9rem; transition: transform 0.18s ease, border-color 0.18s ease; }
  [data-testid="stMetric"]:hover { transform: translateY(-2px); border-color: rgba(124,92,255,0.65); }
  [data-testid="stMetricLabel"], [data-testid="stMetricValue"] { white-space: normal !important;
      overflow: visible !important; text-overflow: unset !important; }
  [data-testid="stCaptionContainer"], [data-testid="stCaptionContainer"] p { white-space: normal !important;
      overflow: visible !important; text-overflow: unset !important; }
  .stButton button, .stDownloadButton button { border-radius: 9px; font-weight: 600;
      transition: transform 0.15s ease, filter 0.15s ease; }
  .stButton button:hover, .stDownloadButton button:hover { transform: translateY(-1px); filter: brightness(1.12); }
  [data-testid="stExpander"] { border: 1px solid rgba(127,127,127,0.30); border-radius: 12px; }
  div[role="radiogroup"] { display: flex; gap: 1.3rem; border-bottom: 1px solid rgba(127,127,127,0.30);
      padding-bottom: 0.15rem; flex-wrap: wrap; }
  div[role="radiogroup"] label { background: transparent !important; border: none !important;
      box-shadow: none !important; padding: 0.3rem 0.05rem !important; cursor: pointer; }
  div[role="radiogroup"] label:has(input:checked) { border-bottom: 2px solid #7c5cff !important;
      color: #a78bfa !important; font-weight: 700; }
  div[role="radiogroup"] label > div:first-child { display: none !important; }
  @keyframes iqFadeUp { from { opacity: 0; transform: translateY(10px); } to { opacity: 1; transform: translateY(0); } }
  .block-container > div { animation: iqFadeUp 0.45s ease both; }
  .iq-glass { background: linear-gradient(145deg, rgba(255,255,255,0.075), rgba(255,255,255,0.028));
      border: 1px solid rgba(255,255,255,0.14); border-radius: 20px; padding: 16px 18px;
      box-shadow: 0 18px 40px rgba(0,0,0,0.28); margin-bottom: 0.6rem; }
  .iq-glass h4 { margin: 0 0 2px 0; font-size: 1.02rem; }
  .iq-glass .sub { opacity: 0.68; font-size: 0.82rem; margin-bottom: 10px; }
  .iq-chip { display: inline-block; padding: 2px 10px; border-radius: 999px; font-size: 0.72rem;
      font-weight: 700; letter-spacing: 0.03em; background: rgba(127,127,127,0.14); margin: 2px 2px 2px 0; }
  .iq-step { display: inline-block; padding: 4px 12px; border-radius: 999px; font-size: 0.8rem; font-weight: 600;
      background: rgba(124,92,255,0.14); border: 1px solid rgba(124,92,255,0.45); margin: 2px; }
  .iq-arrow { opacity: 0.5; margin: 0 2px; }
  @media (prefers-reduced-motion: reduce) { * { animation: none !important; transition: none !important; } }
  /* Narrow-width best effort: no horizontal page overflow; wide tables
     scroll inside their own container. Desktop-first analyst tool. */
  @media (max-width: 700px) {
    .block-container { max-width: 100%; padding-left: 0.6rem; padding-right: 0.6rem; }
    [data-testid="stDataFrame"], [data-testid="stTable"] { overflow-x: auto !important; }
    [data-testid="stHorizontalBlock"] { flex-wrap: wrap !important; }
    [data-testid="stHorizontalBlock"] > div { min-width: 45% !important; flex: 1 1 45% !important; }
    .iq-step { font-size: 0.72rem; padding: 3px 8px; }
  }
</style>
""", unsafe_allow_html=True)


def hero_3d():
    """Pseudo-3D hero: a rotating wireframe icosahedron + orbiting node network,
    projected in real time on a 2D canvas (true 3D math, zero external assets,
    fully offline). Mouse movement parallaxes the scene."""
    html = """
    <div style="position:relative;height:296px;border-radius:20px;overflow:hidden;
                background:radial-gradient(1000px 400px at 70% 20%, rgba(124,92,255,0.20), rgba(0,0,0,0) 60%),
                           radial-gradient(700px 300px at 15% 85%, rgba(76,141,255,0.16), rgba(0,0,0,0) 60%),
                           linear-gradient(145deg, rgba(255,255,255,0.06), rgba(255,255,255,0.02));
                border:1px solid rgba(255,255,255,0.14); font-family:'Segoe UI',system-ui,sans-serif;">
      <canvas id="globe" style="position:absolute;inset:0;width:100%;height:100%;"></canvas>
      <div style="position:absolute;left:30px;top:50%;transform:translateY(-50%);color:#e6e9f0;pointer-events:none;max-width:560px;">
        <div style="font-size:12px;letter-spacing:0.22em;color:#a78bfa;font-weight:700;">AUTOMATED BUSINESS ANALYSIS</div>
        <div style="font-size:46px;font-weight:800;line-height:1.05;margin:8px 0 6px 0;">Scope<span style="color:#7c5cff;">IQ</span></div>
        <div style="font-size:16px;opacity:0.85;line-height:1.45;">Drop in a client brief. Get research, a solution plan, features,
        user flows, scope, risks, an estimate range and a Scope & Approach draft — before work starts.</div>
      </div>
    </div>
    <script>
      const cv = document.getElementById('globe'), ctx = cv.getContext('2d');
      let W, H, mx = 0, my = 0, t = 0;
      function size() { W = cv.width = cv.offsetWidth * devicePixelRatio; H = cv.height = cv.offsetHeight * devicePixelRatio; }
      size(); addEventListener('resize', size);
      cv.parentElement.addEventListener('mousemove', e => { const r = cv.getBoundingClientRect();
        mx = (e.clientX - r.left) / r.width - 0.5; my = (e.clientY - r.top) / r.height - 0.5; });
      const phi = (1 + Math.sqrt(5)) / 2;
      let V = [[-1,phi,0],[1,phi,0],[-1,-phi,0],[1,-phi,0],[0,-1,phi],[0,1,phi],[0,-1,-phi],[0,1,-phi],[phi,0,-1],[phi,0,1],[-phi,0,-1],[-phi,0,1]];
      V = V.map(v => { const l = Math.hypot(...v); return v.map(x => x / l); });
      const E = []; for (let i = 0; i < 12; i++) for (let j = i + 1; j < 12; j++) {
        const d = Math.hypot(V[i][0]-V[j][0], V[i][1]-V[j][1], V[i][2]-V[j][2]); if (d < 1.15) E.push([i, j]); }
      const stars = Array.from({length: 90}, () => ({ a: Math.random() * 6.283, r: 0.75 + Math.random() * 0.9, s: 0.2 + Math.random() * 0.8, o: Math.random() * 6.283 }));
      const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
      function rot(p, ax, ay) { let [x, y, z] = p;
        let y1 = y * Math.cos(ax) - z * Math.sin(ax), z1 = y * Math.sin(ax) + z * Math.cos(ax);
        let x2 = x * Math.cos(ay) + z1 * Math.sin(ay), z2 = -x * Math.sin(ay) + z1 * Math.cos(ay); return [x2, y1, z2]; }
      function frame() {
        t += 0.0035; ctx.clearRect(0, 0, W, H);
        const cx = W * 0.76 + mx * 18 * devicePixelRatio, cy = H * 0.5 + my * 14 * devicePixelRatio, R = Math.min(W, H) * 0.34;
        const P = V.map(v => { const q = rot(v, t * 0.7 + my * 0.8, t + mx * 0.8); const sc = 1 / (1 + q[2] * 0.22);
          return [cx + q[0] * R * sc, cy + q[1] * R * sc, q[2]]; });
        ctx.lineWidth = 1 * devicePixelRatio;
        E.forEach(([i, j]) => { const a = P[i], b = P[j]; const al = 0.16 + 0.20 * ((a[2] + b[2]) / 2 + 1) / 2;
          ctx.strokeStyle = 'rgba(124,92,255,' + al.toFixed(3) + ')'; ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); ctx.stroke(); });
        P.forEach(p => { const r = (2.2 + (p[2] + 1) * 1.3) * devicePixelRatio;
          ctx.fillStyle = 'rgba(167,139,250,0.95)'; ctx.beginPath(); ctx.arc(p[0], p[1], r, 0, 6.283); ctx.fill(); });
        stars.forEach(s => { const ang = s.a + t * s.s * 0.35, rr = R * s.r;
          const x = cx + Math.cos(ang) * rr * 1.25, y = cy + Math.sin(ang) * rr * 0.62;
          const tw = 0.35 + 0.3 * Math.sin(t * 2.2 + s.o);
          ctx.fillStyle = 'rgba(120,170,255,' + Math.max(0.08, tw).toFixed(3) + ')';
          ctx.beginPath(); ctx.arc(x, y, 1.4 * devicePixelRatio, 0, 6.283); ctx.fill(); });
        if (!reduce && !document.hidden) requestAnimationFrame(frame);
      }
      frame();
      document.addEventListener('visibilitychange', () => { if (!document.hidden) frame(); });
    </script>"""
    components.html(html, height=308)


def dark_fig(fig):
    fig.update_layout(paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                      font_color="#dbe2f0", margin=dict(l=10, r=10, t=40, b=10),
                      xaxis=dict(gridcolor="rgba(255,255,255,0.08)"),
                      yaxis=dict(gridcolor="rgba(255,255,255,0.08)"),
                      transition=dict(duration=550, easing="cubic-in-out"))
    return fig


# ================================================================== SIDEBAR
with st.sidebar:
    st.markdown("## 🧭 ScopeIQ")
    st.caption("Automated business analysis & solution planning — from raw brief to handover pack.")
    st.markdown("**Client brief source**")
    source = st.radio("Brief source", ["Sample brief (HomeCare BD)", "Upload a brief file", "Paste brief text"],
                      label_visibility="collapsed")
    brief_text, brief_name = "", ""
    if source.startswith("Sample"):
        _p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sample_brief.txt")
        brief_text = open(_p, encoding="utf-8").read()
        brief_name = "Sample — HomeCare BD"
    elif source.startswith("Upload"):
        up = st.file_uploader("Brief (.txt / .md / .docx / .pdf)",
                              type=list(SUPPORTED_EXTENSIONS))
        if up is not None:
            try:
                brief_text, _note = extract_brief_text(up.name, up.getvalue())
                if _note:
                    st.caption(f"📄 {_note}")
            except (ValueError, ImportError) as _e:
                st.error(str(_e))
                brief_text = ""
            brief_name = up.name
            if brief_text:
                st.caption(f"📄 {len(brief_text.split()):,} words extracted from {up.name}.")
    else:
        brief_text = st.text_area("Paste the client brief / email / meeting notes",
                                  height=220, placeholder="Paste the raw client brief here…")
        brief_name = "Pasted brief"
    st.divider()
    st.markdown("**Project settings**")
    client_name = st.text_input("Client / project name", value="HomeCare BD" if source.startswith("Sample") else "Client project")
    industry_choice = st.selectbox("Industry", ["Auto"] + ["Healthcare", "E-commerce / retail", "Education",
                                           "Finance / fintech", "Logistics / delivery", "Real estate",
                                           "Food / restaurant", "Travel / hospitality", "General / SaaS"])
    currency = st.selectbox("Currency", ["BDT", "USD"])
    day_rate = st.number_input("Day rate (per person-day)", min_value=500, max_value=200000,
                               value=8000 if currency == "BDT" else 400, step=500)
    team_size = st.slider("Team size (people)", 1, 10, 3)
    focus_factor = st.slider("Focus factor", 0.4, 1.0, 0.8, 0.05,
                             help="Share of a working day actually spent on this project "
                                  "(meetings/support/context-switching). Analyst assumption, uncalibrated.")
    stated = None
    if brief_text:
        _m = re.search(r"(?:within|in)\s+(\d+)\s+weeks?", brief_text, flags=re.IGNORECASE)
        if _m:
            stated = int(_m.group(1))
            st.caption(f"⏱ Client's hoped timeline detected in the brief: ~{stated} weeks (used for the schedule-risk check).")
    st.divider()
    st.markdown("**🤖 AI enrichment (optional, OFF by default)**")
    ai_enabled = st.checkbox("Enable LLM enrichment", value=LLM_ENABLED_BY_DEFAULT,
                             help="Off by default. Nothing is sent anywhere until you enable "
                                  "this and click Run; you can preview the exact payload first.")
    st.caption("The rule engine above owns every number. The AI adds deeper reading: extra features and risks, sharper questions, proposal prose. Its output is number-checked automatically. Brief text is never logged.")
    ai_provider = st.selectbox("AI provider", list(PROVIDERS.keys()))
    _cfg = PROVIDERS[ai_provider]
    ai_model = st.text_input("Model", value=_cfg["default_model"])
    ai_key = ""
    if _cfg["needs_key"]:
        ai_key = st.text_input(f"{ai_provider} API key", type="password",
                               help=_cfg["key_help"] + " The key is used only for this session and never saved.")
    else:
        st.caption(_cfg["key_help"])
    if ai_provider.startswith(("OpenAI", "Grok")):
        st.caption("☁️ Cloud provider: the brief text will be sent to that provider for analysis. For confidential briefs, use Ollama — nothing leaves your laptop.")

hero_3d()

if not brief_text or len(brief_text.strip()) < 40:
    st.info("Add a client brief from the sidebar (sample, upload, or paste) and ScopeIQ will run the full analysis automatically. "
            "The sample brief is a realistic home-healthcare request with deliberate gaps — watch the Gaps & Risks tab catch them.")
    st.stop()

try:
    validate_brief_intake(brief_text)
except BriefIntakeError as _intake_err:
    st.error(str(_intake_err))
    st.stop()

meta = {"client_name": client_name, "industry": industry_choice, "currency": currency,
        "day_rate": day_rate, "team_size": team_size, "stated_weeks": stated,
        "focus_factor": focus_factor}


@st.cache_data(show_spinner="Running the BA pipeline…")
def run_pipeline(text: str, meta_key: str, _meta: dict) -> dict:
    return analyse_brief(text, _meta)


brief_hash = hashlib.md5((brief_text + str(sorted(meta.items()))).encode()).hexdigest()
res = run_pipeline(brief_text, brief_hash, meta)
est = res["estimate"]
feats = res["features"]
cur = currency

# Session ProjectModel: human fact reviews live here and flow to Export.
# Keyed by brief+settings hash so a new brief starts unreviewed.
_model_key = f"session_model_{brief_hash}"
if _model_key not in st.session_state:
    st.session_state[_model_key] = with_fact_review_defaults(res["project_model"])
session_model = st.session_state[_model_key]
_review = fact_review_summary(session_model)

st.markdown(" → ".join(
    f'<span class="iq-step">{i + 1} · {step}</span>' for i, step in enumerate(STEPS)),
    unsafe_allow_html=True)
st.caption(f"Source: {brief_name} · Industry: **{res['industry']}** · {len(brief_text.split()):,} words analysed · "
           f"Facts reviewed: {_review['confirmed']} confirmed / {_review['edited_unconfirmed']} edited-unconfirmed / "
           f"{_review['rejected']} rejected / {_review['unreviewed']} unreviewed · "
           "Desktop-first analyst tool — narrow screens are best-effort, not a mobile app.")
step = st.radio("Workflow step", STEPS, horizontal=True, key="workflow_step")
_sections = STEP_SECTIONS[step]
tab = (st.radio(f"Section within {step}", _sections, horizontal=True,
                key=f"section_{step}") if len(_sections) > 1 else _sections[0])

# ================================================================== INTAKE
if tab == "Intake & Project File":
    st.markdown("### 📥 Intake — brief, settings & project file")
    st.caption("Status is always shown as icon + text, never colour alone. "
               "Desktop-first: this is an analyst workbench, not a mobile app.")
    i1, i2, i3 = st.columns(3)
    i1.metric("Brief words", f"{len(brief_text.split()):,}")
    i2.metric("Industry (detected/set)", res["industry"])
    i3.metric("Estimability verdict", res["completeness_detail"]["estimability_verdict"])
    with st.expander("📄 Brief text as analysed (extracted preview)", expanded=False):
        st.text_area("Brief text preview", brief_text, height=260, disabled=True,
                     label_visibility="collapsed")
    st.markdown("#### 💾 Save project (.scopeiq.json)")
    st.caption("Saves the ProjectModel including your human fact reviews "
               "(Understand → Facts Review). Nothing is approved by saving.")
    st.download_button("⬇ Save project file (.scopeiq.json)",
                       model_to_json(session_model).encode("utf-8"),
                       "project.scopeiq.json", "application/json")
    st.markdown("#### 📂 Load project (.scopeiq.json)")
    _loaded_file = st.file_uploader("Load a saved ScopeIQ project file",
                                    type=["json"], key="load_project_file")
    if _loaded_file is not None:
        try:
            _loaded = with_fact_review_defaults(
                model_from_json(_loaded_file.getvalue().decode("utf-8")))
        except (ValueError, UnicodeDecodeError) as _load_err:
            st.error(f"⛔ Could not load that file: {_load_err}")
        else:
            _ls = fact_review_summary(_loaded)
            st.success(f"✅ Valid ScopeIQ project file: {_ls['total']} facts "
                       f"({_ls['confirmed']} confirmed, {_ls['rejected']} rejected), "
                       f"industry {_loaded.get('industry', '—')}, "
                       f"verdict {_loaded.get('completeness', {}).get('estimability_verdict', '—')}.")
            _same_brief = (_loaded.get("brief", {}).get("sha256")
                           == session_model.get("brief", {}).get("sha256"))
            if _same_brief:
                st.caption("✅ Same brief as currently analysed — applying restores its fact reviews.")
            else:
                st.warning("⚠️ Different brief from the one currently analysed. Applying replaces "
                           "the session model used by Facts Review and Export; other views still "
                           "show the current brief's analysis.")
            if st.button("Apply loaded project to this session"):
                st.session_state[_model_key] = _loaded
                st.rerun()

# ================================================================== FACTS REVIEW
elif tab == "Facts Review":
    st.markdown("### 🔎 Understand — confirm, edit or reject each extracted fact")
    st.caption("Provenance: stated = in the brief · inferred = engine reading · "
               "assumed = catalogue/analyst assumption · confirmed = ONLY by your "
               "human action here, never automatic. Reviews persist in this session "
               "and in the saved .scopeiq.json, and flow to Export.")
    _summary = fact_review_summary(session_model)
    f1, f2, f3, f4 = st.columns(4)
    f1.metric("✅ Confirmed (human)", _summary["confirmed"])
    f2.metric("✏️ Edited — unconfirmed", _summary["edited_unconfirmed"])
    f3.metric("⛔ Rejected (human)", _summary["rejected"])
    f4.metric("○ Unreviewed", _summary["unreviewed"])
    st.dataframe(pd.DataFrame([{
        "status": STATUS_LABELS[f["review_status"]],
        "provenance": f.get("provenance", "inferred"),
        "fact": f["fact"], "source": f.get("source", "—"), "id": f["id"],
    } for f in session_model.get("facts", [])]),
        use_container_width=True, hide_index=True, height=340)
    _fact_ids = [f["id"] for f in session_model.get("facts", [])]
    if _fact_ids:
        _chosen_id = st.selectbox("Fact to review", _fact_ids,
                                  format_func=lambda fid: next(
                                      f"{STATUS_LABELS[f['review_status']]} — {f['fact'][:90]}"
                                      for f in session_model["facts"] if f["id"] == fid))
        _chosen = next(f for f in session_model["facts"] if f["id"] == _chosen_id)
        st.markdown(f"**Current:** {_chosen['fact']}")
        st.caption(f"Status: {STATUS_LABELS[_chosen['review_status']]} · "
                   f"Provenance: {_chosen.get('provenance', 'inferred')} "
                   f"(originally {_chosen.get('original_provenance', 'inferred')}) · "
                   f"Source: {_chosen.get('source', '—')}")
        if _chosen["fact"] != _chosen.get("original_fact"):
            st.caption(f"Original generated wording: {_chosen['original_fact']}")
        _edited = st.text_area("Edited fact wording", value=_chosen["fact"],
                               key=f"fact_edit_{_chosen_id}", height=80)
        b1, b2, b3, b4, b5 = st.columns(5)
        _action = None
        if b1.button("✅ Confirm fact"):
            _action = ("confirm", None)
        if b2.button("✏️ Save edit (unconfirmed)"):
            _action = ("edit", _edited)
        if b3.button("✅ Confirm edited fact"):
            _action = ("edit_confirm", _edited)
        if b4.button("⛔ Reject fact"):
            _action = ("reject", None)
        if b5.button("↩ Reset fact"):
            _action = ("reset", None)
        if _action:
            try:
                st.session_state[_model_key] = apply_fact_review(
                    session_model, _chosen_id, _action[0], edited_text=_action[1])
            except ValueError as _fact_err:
                st.error(f"⛔ {_fact_err}")
            else:
                st.rerun()

# ================================================================== BRIEF DIFF
elif tab == "Brief v1→v2 Diff":
    st.markdown("### 🔀 Review — brief v1 → v2 impact list")
    st.caption("Paste or upload the revised brief (v2). It is analysed with the same "
               "settings and diffed against the current brief (v1) on stable IDs: "
               "brief-element keys, feature catalogue keys, gap element keys.")
    _v2_source = st.radio("Revised brief (v2) source",
                          ["Paste v2 text", "Upload v2 file"], horizontal=True)
    _v2_text = ""
    if _v2_source.startswith("Paste"):
        _v2_text = st.text_area("Paste the revised brief (v2)", height=200,
                                key="v2_brief_text")
    else:
        _v2_file = st.file_uploader("Revised brief file (.txt / .md / .docx / .pdf)",
                                    type=list(SUPPORTED_EXTENSIONS), key="v2_brief_file")
        if _v2_file is not None:
            try:
                _v2_text, _v2_note = extract_brief_text(_v2_file.name, _v2_file.getvalue())
                if _v2_note:
                    st.caption(f"📄 {_v2_note}")
            except (ValueError, ImportError) as _v2_err:
                st.error(f"⛔ {_v2_err}")
    if _v2_text and len(_v2_text.strip()) >= 40:
        try:
            validate_brief_intake(_v2_text)
        except BriefIntakeError as _v2_intake_err:
            st.error(f"⛔ {_v2_intake_err}")
        else:
            _v2_hash = hashlib.md5((_v2_text + str(sorted(meta.items()))).encode()).hexdigest()
            _v2_res = run_pipeline(_v2_text, _v2_hash, meta)
            _diff = diff_models(session_model, _v2_res["project_model"])
            d1, d2, d3, d4 = st.columns(4)
            d1.metric("Verdict v1 → v2",
                      f"{_diff['verdict']['v1']} → {_diff['verdict']['v2']}")
            d2.metric("P50 delta (person-days)", f"{_diff['estimate']['p50_days']['delta']:+.2f}")
            d3.metric("P80 delta (person-days)", f"{_diff['estimate']['p80_days']['delta']:+.2f}")
            d4.metric("Features +/−",
                      f"+{len(_diff['features_added'])} / −{len(_diff['features_removed'])}")
            st.markdown(diff_markdown(_diff))
            st.download_button("⬇ Download v1→v2 impact list (.md)",
                               diff_markdown(_diff).encode("utf-8"),
                               "scopeiq_brief_v1_v2_impact.md", "text/markdown")
    elif _v2_text:
        st.info("ℹ️ The v2 brief is too short to analyse (under 40 characters).")

# ================================================================== OVERVIEW
elif tab == "Overview":
    _detail = res["completeness_detail"]
    st.markdown(f"### Estimability: {_detail['estimability_verdict']}")
    st.caption(f"Brief coverage: {_detail['coverage_label']} · {_detail['verdict_reason']} "
               f"{_detail['detection_disclosure']}")
    if _detail["critical_blockers"]:
        st.warning("Critical blockers (absent): " + ", ".join(b["element"] for b in _detail["critical_blockers"]))
    st.dataframe(pd.DataFrame([{k: r[k] for k in ("element", "status", "critical", "evidence", "rubric")}
                               for r in _detail["elements"]]),
                 use_container_width=True, hide_index=True, height=300)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Features detected", f"{len(feats)}")
    c2.metric("Must-have (v1 core)", f"{int((feats['moscow'] == 'Must').sum()) if len(feats) else 0}")
    c3.metric("Missing details", f"{len(res['missing'])}", help="Brief elements that must be asked before work starts")
    c4.metric("Risks flagged", f"{len(res['risks'])}")
    d1, d2, d3, d4 = st.columns(4)
    d1.metric("Effort range (P50–P80)", f"{est['p50_days']}–{est['p80_days']} person-days",
              help="Uncalibrated Monte Carlo range, not a point figure")
    d2.metric("Internal cost range", f"{cur} {est['cost']['p50_cost']:,}–{est['cost']['p80_cost']:,}",
              help=est["cost"]["rate_basis"])
    d3.metric("Duration P80 (capacity check)", f"{est['duration']['p80']['weeks_computed']} weeks computed",
              help=f"{est['duration']['formula']}; rounded up {est['duration']['p80']['weeks_rounded_up_half']} weeks. "
                   + est["duration"]["label"])
    d4.metric("Contingency (derived)", f"{est['contingency_days']} days",
              help=est["contingency_basis"])
    st.markdown("**Readiness dashboard** — completeness is not readiness")
    st.info(f"**{res['readiness']['label']}**")
    st.dataframe(pd.DataFrame(res["readiness"]["indicators"]), use_container_width=True, hide_index=True)
    left, right = st.columns([2, 1])
    with left:
        st.markdown("**What the client is asking for (detected)**")
        if len(feats):
            st.dataframe(feats[["feature", "category", "moscow", "dev_days"]], use_container_width=True, height=300)
        else:
            st.warning("No catalogue features detected — the brief may be too thin or use unusual wording. See the unclassified mentions in Features & Scope.")
    with right:
        st.markdown("**Needs attention before work starts**")
        if res["risks"]:
            items = "".join(
                f'<div style="padding:8px 0;border-top:1px solid rgba(255,255,255,0.08);">'
                f'<span class="iq-chip" style="color:{SEV_COLORS[r["severity"]]};">{r["severity"].upper()}</span> {r["risk"]}</div>'
                for r in res["risks"][:5])
            st.markdown(f'<div class="iq-glass"><h4>Top risks</h4><div class="sub">Full register in Gaps & Risks</div>{items}</div>', unsafe_allow_html=True)
        else:
            st.success("No structural risks detected in this brief.")
        st.markdown("**Roles detected**")
        st.markdown(" ".join(f'<span class="iq-chip">{r}</span>' for r in res["roles"]), unsafe_allow_html=True)

# ================================================================== RESEARCH
elif tab == "Research":
    st.markdown("### Business, market, competitor & customer research — scaffold")
    st.warning("This is a **research scaffold**, generated from the brief: segments, personas and SWOT are labelled hypotheses, and competitor work is organised by category with concrete research tasks. "
               "ScopeIQ never invents market sizes, competitor names or prices — those come from the research tasks, with sources.")
    st.markdown("**Customer segments (hypotheses to validate)**")
    st.dataframe(pd.DataFrame(res["segments"]), use_container_width=True)
    st.markdown("**Draft personas**")
    pcols = st.columns(min(len(res["personas"]), 3) or 1)
    for col, p in zip(pcols, res["personas"]):
        with col:
            with st.container(border=True):
                st.markdown(f"**{p['persona']}**")
                st.markdown(f"*{p['profile']}*")
                st.markdown(f"**Goal:** {p['main_goal']}")
                st.markdown(f"**Pain points:** {p['pain_points']}")
                st.caption(p["note"])
    cl, cr = st.columns(2)
    with cl:
        st.markdown("**Competitor categories to research**")
        for c in res["competitor_categories"]:
            st.markdown(f"- {c}")
        st.markdown("**Research tasks**")
        for i, t in enumerate(res["research_tasks"], 1):
            st.markdown(f"{i}. {t}")
    with cr:
        st.markdown("**Draft SWOT**")
        s1, s2 = st.columns(2)
        s1.markdown("**Strengths**"); [s1.markdown(f"- {x}") for x in res["swot"]["Strengths (draft)"]]
        s1.markdown("**Weaknesses**"); [s1.markdown(f"- {x}") for x in res["swot"]["Weaknesses (draft)"]]
        s2.markdown("**Opportunities**"); [s2.markdown(f"- {x}") for x in res["swot"]["Opportunities (draft)"]]
        s2.markdown("**Threats**"); [s2.markdown(f"- {x}") for x in res["swot"]["Threats (draft)"]]

# ================================================================== SOLUTION PLAN
elif tab == "Solution Plan":
    st.markdown("### End-to-end solution plan")
    st.success(f"**Recommended approach: {res['recommendation']}**")
    st.markdown("**Architecture layers**")
    st.dataframe(pd.DataFrame(res["layers"]), use_container_width=True)
    st.markdown("**Stack options considered**")
    for o in res["stack_options"]:
        with st.expander(o["option"]):
            st.markdown(f"**Best fit:** {o['fit']}")
            st.markdown(f"**Trade-offs:** {o['tradeoffs']}")
    if res["modules"]:
        st.markdown("**System modules (from detected feature categories)**")
        st.markdown(" ".join(f'<span class="iq-chip">{m}</span>' for m in res["modules"]), unsafe_allow_html=True)

# ================================================================== INDUSTRY PACK
elif tab == "Industry Pack":
    st.markdown(f"### Industry pack — {res['industry']}")
    st.caption("What an experienced BA adds for this industry before quoting: features clients routinely forget, the compliance checklist, typical integrations, non-functional requirements and the draft data model. Suggested features are priced only when you tick them in Features & Scope.")
    pack = res["industry_pack"]
    st.markdown("**Suggested additional features for this industry**")
    st.dataframe(pd.DataFrame(pack["features"], columns=["feature", "dev-days (benchmark)", "why it matters"]),
                 use_container_width=True)
    cl, cr = st.columns(2)
    with cl:
        st.markdown("**Compliance & quality checklist**")
        for i, item in enumerate(pack["compliance"]):
            st.checkbox(item, key=f"comp_{brief_hash}_{i}")
        st.markdown("**Typical integrations**")
        st.markdown(" ".join(f'<span class="iq-chip">{i}</span>' for i in pack["integrations"]), unsafe_allow_html=True)
    with cr:
        st.markdown("**Core data entities (draft data model)**")
        st.markdown(" ".join(f'<span class="iq-chip">{e}</span>' for e in res["entities"]), unsafe_allow_html=True)
        st.caption("Derived from the detected features — the starting point for the database design.")
    st.markdown("**Non-functional requirements to pin down**")
    st.dataframe(pd.DataFrame(res["nfrs"]), use_container_width=True)

# ================================================================== FEATURES & SCOPE
elif tab == "Features & Scope":
    st.markdown("### 🎛️ Scope Studio — edit the scope, watch the estimate move")
    st.caption("Untick a feature to drop it from v1, change its MoSCoW priority, or adjust its benchmark days. The estimate below — and the Estimate tab — re-price instantly with the same transparent model. Nothing here changes the detected evidence, only the plan.")
    if len(feats):
        ver_key = f"scope_ver_{brief_hash}"
        st.session_state.setdefault(ver_key, 0)
        base = feats[["feature", "category", "moscow", "dev_days"]].copy()
        base.insert(0, "include", True)
        edited = st.data_editor(
            base, key=f"scope_editor_{brief_hash}_{st.session_state[ver_key]}",
            use_container_width=True, height=380, hide_index=True,
            column_config={
                "include": st.column_config.CheckboxColumn("In v1?", help="Untick to move this feature out of the v1 estimate"),
                "feature": st.column_config.TextColumn("Feature", disabled=True),
                "category": st.column_config.TextColumn("Category", disabled=True),
                "moscow": st.column_config.SelectboxColumn("MoSCoW", options=["Must", "Should", "Could", "Won't"]),
                "dev_days": st.column_config.NumberColumn("Dev days", min_value=0.0, max_value=120.0, step=0.5),
            })
        pack_adds = 0.0
        with st.expander(f"➕ Industry pack suggestions for {res['industry']} — tick to add to this scope"):
            for i, (name, days, why) in enumerate(res["industry_pack"]["features"]):
                if st.checkbox(f"**{name}** — ~{days} dev-days · {why}", key=f"packadd_{brief_hash}_{i}"):
                    pack_adds += days
        included = edited[edited["include"]] if len(edited) else edited
        scoped_dev = float(included["dev_days"].sum()) + pack_adds if len(edited) else pack_adds
        st.session_state[f"scoped_dev_{brief_hash}"] = scoped_dev
        st.session_state[f"scoped_rows_{brief_hash}"] = None  # filled below after edits
        _scoped_rows = included.to_dict("records") if len(edited) else []
        for _i, (_name, _days, _why) in enumerate(res["industry_pack"]["features"]):
            if st.session_state.get(f"packadd_{brief_hash}_{_i}"):
                _scoped_rows.append({"key": "_pack", "feature": _name, "moscow": "Should",
                                     "dev_days": _days, "provenance": "assumed"})
        scoped = estimate_from_features(_scoped_rows, meta,
                                        elicitation=res["elicitation_register"],
                                        risks=res["risks"], industry=res["industry"])
        st.session_state[f"scoped_rows_{brief_hash}"] = _scoped_rows
        s1, s2, s3, s4 = st.columns(4)
        s1.metric("Scoped effort P50–P80", f"{scoped['p50_days']}–{scoped['p80_days']} person-days",
                  delta=f"{scoped['p80_days'] - est['p80_days']:+.1f} P80 vs detected" if scoped["p80_days"] != est["p80_days"] else None)
        s2.metric("Scoped internal cost range", f"{cur} {scoped['cost']['p50_cost']:,}–{scoped['cost']['p80_cost']:,}",
                  delta=f"{scoped['cost']['p80_cost'] - est['cost']['p80_cost']:+,} P80 vs detected" if scoped["cost"]["p80_cost"] != est["cost"]["p80_cost"] else None)
        s3.metric("Scoped duration P80", f"{scoped['duration']['p80']['weeks_computed']} weeks computed",
                  help=est["duration"]["label"])
        s4.metric("Features in v1", f"{int(len(included)) + sum(1 for i in range(len(res['industry_pack']['features'])) if st.session_state.get(f'packadd_{brief_hash}_{i}'))} of {len(feats)} detected")
        if st.button("↩ Reset scope to the detected features"):
            st.session_state[ver_key] += 1
            st.rerun()
        _excluded = edited[~edited["include"]]["feature"].tolist() if len(edited) else []
        _added = [name for i, (name, _d, _w) in enumerate(res["industry_pack"]["features"])
                  if st.session_state.get(f"packadd_{brief_hash}_{i}")]
        if _excluded or _added:
            st.markdown("**Change-impact analysis** — what your Scope Studio edits do to effort, cost, schedule and tests")
            _imp_rows = []
            for _name in _excluded:
                _imp = change_impact(res, meta, _name, "remove")
                _imp_rows.append({"change": f"Remove '{_name}'", "effort delta (person-days)": _imp["effort_delta_days"],
                                  f"cost delta ({cur})": _imp["cost_delta"], "duration delta (weeks)": _imp["duration_delta_weeks"],
                                  "AC affected": _imp["affected_acceptance_criteria"],
                                  "dependent features": ", ".join(_imp["dependent_features"]) or "—"})
            for _name in _added:
                _imp = change_impact(res, meta, _name, "add")
                _imp_rows.append({"change": f"Add '{_name}'", "effort delta (person-days)": _imp["effort_delta_days"],
                                  f"cost delta ({cur})": _imp["cost_delta"], "duration delta (weeks)": _imp["duration_delta_weeks"],
                                  "AC affected": _imp["affected_acceptance_criteria"], "dependent features": "—"})
            st.dataframe(pd.DataFrame(_imp_rows), use_container_width=True, hide_index=True)
            st.caption("Removing a feature other features depend on forces those to be re-scoped too. "
                       "In a real engagement each row becomes a change request needing client-sponsor approval (see Process & Stakeholders).")
        mc = feats["moscow"].value_counts()
        mcols = st.columns(4)
        for col, level in zip(mcols, ["Must", "Should", "Could", "Won't"]):
            col.metric(f"{level} (detected)", f"{int(mc.get(level, 0))} features",
                       help="MoSCoW priority: Must = v1 core, Should = v1 if budget allows, Could = phase 2, Won't = explicitly out")
        st.markdown("**Feature detail — user stories, acceptance criteria, dependencies**")
        for _, r in feats.iterrows():
            with st.expander(f"{r['feature']} · {r['moscow']} · {r['dev_days']} dev-days"):
                st.caption(f"Evidence in the brief: {r['evidence']}")
                for s in str(r["user_stories"]).split(" | "):
                    if s:
                        st.markdown(f"- 📖 {s}")
                for a in str(r["acceptance_criteria"]).split(" | "):
                    if a:
                        st.markdown(f"- ✅ {a}")
                _trow = next((t for t in res["traceability"]["rows"] if t["requirement"] == r["feature"]), None)
                if _trow:
                    st.markdown(f"**Acceptance criteria — Given/When/Then** ({_trow['requirement_id']} · AC {_trow['ac_ids']} · UAT {_trow['tc_ids']})")
                    for _g in _trow["gwt_acceptance"]:
                        st.markdown(f"- 🧪 {_g}")
                if str(r["depends_on"]):
                    st.caption(f"Depends on: {r['depends_on']}")
    else:
        st.warning("No catalogue features detected in this brief.")
    if res["unclassified"]:
        st.markdown("**Requirement mentions the catalogue could not classify** — a BA should resolve these in discovery:")
        for u in res["unclassified"]:
            st.markdown(f"- {u}")
    il, ol = st.columns(2)
    with il:
        st.markdown("**✅ In scope (v1)**")
        for s in res["in_scope"]:
            st.markdown(f"- {s}")
    with ol:
        st.markdown("**🚫 Out of scope (v1)**")
        for s in res["out_scope"]:
            st.markdown(f"- {s}")

# ================================================================== TRACEABILITY
elif tab == "Traceability":
    _trace = res["traceability"]
    st.markdown("### Requirements traceability matrix")
    st.caption("Objective → Business Requirement → Functional/Non-functional Requirement → User Story → "
               "Acceptance Criteria (Given/When/Then) → UAT Test Case. Gaps are flagged, not hidden.")
    _tc = _trace["counts"]
    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("Objectives", _tc["objectives"]); m2.metric("Business reqs (BR)", _tc["br"])
    m3.metric("Functional reqs (FR)", _tc["fr"]); m4.metric("Non-functional (NFR)", _tc["nfr"])
    m5.metric("Validation coverage", f"{_trace['validation_coverage_pct']}%",
              help="FRs traced to acceptance criteria + UAT test cases")
    _health = res.get("traceability_health", {})
    st.markdown("#### 🩺 Traceability health panel (always shown — gaps never hidden)")
    h1, h2, h3, h4, h5, h6 = st.columns(6)
    h1.metric("FR coverage", f"{_health.get('fr_coverage_pct', 0)}%")
    h2.metric("Orphans", _health.get("orphan_count", 0))
    h3.metric("Untestable AC candidates", _health.get("untestable_ac_count", 0))
    h4.metric("Unmeasurable NFRs", _health.get("unmeasurable_nfr_count", 0),
              help="No number+unit; threshold stays <<TBC with client>>, never invented")
    h5.metric("Errors", _health.get("error_count", 0))
    h6.metric("Warnings", _health.get("warning_count", 0))
    _issues = res.get("traceability_validation", {}).get("issues", [])
    if _issues:
        st.dataframe(pd.DataFrame(_issues), use_container_width=True, hide_index=True)
    else:
        st.success("No validator issues.")
    st.caption("ACs are candidates (Draft). ADR/benefits registers are Draft TO CONFIRM; "
               "benefit baselines are unknown and targets <<TBC with client>>.")
    with st.expander("ADR register (Draft — TO CONFIRM)"):
        st.dataframe(pd.DataFrame(res.get("adr_register", [])), use_container_width=True, hide_index=True)
    with st.expander("Benefits register (Draft — baseline unknown, no invented %)"):
        st.dataframe(pd.DataFrame(res.get("benefits_register", [])), use_container_width=True, hide_index=True)
    st.markdown("**Objectives**")
    st.dataframe(pd.DataFrame(_trace["objectives"]), use_container_width=True, hide_index=True)
    st.markdown("**Business requirements**")
    st.dataframe(pd.DataFrame(_trace["business_requirements"]), use_container_width=True, hide_index=True)
    st.markdown("**Matrix**")
    st.dataframe(pd.DataFrame([{k: row[k] for k in ("objective_id", "br_id", "requirement_id", "requirement",
                                                     "type", "moscow", "ac_ids", "tc_ids", "status", "flags")}
                               for row in _trace["rows"]]), use_container_width=True, hide_index=True, height=380)
    if _trace["gaps"]:
        st.warning("**Traceability gaps flagged:**")
        st.dataframe(pd.DataFrame(_trace["gaps"]), use_container_width=True, hide_index=True)
    else:
        st.success("No traceability gaps: every requirement traces to an objective, acceptance criteria and a test case.")
    st.markdown("**Given/When/Then acceptance criteria + UAT test cases**")
    for row in _trace["rows"]:
        with st.expander(f"{row['requirement_id']} {row['requirement']} · {row['ac_count']} AC · {len(row['test_cases'])} test case(s)"):
            st.caption(f"User story: {row['user_story']}")
            for _g in row["gwt_acceptance"]:
                st.markdown(f"- 🧪 {_g}")
            st.dataframe(pd.DataFrame(row["test_cases"]), use_container_width=True, hide_index=True)

# ================================================================== PROCESS & STAKEHOLDERS
elif tab == "Process & Stakeholders":
    _pm = res["process_model"]; _sh = res["stakeholders"]
    st.markdown("### AS-IS vs TO-BE process model")
    st.caption(_pm["note"])
    _al, _ar = st.columns(2)
    with _al:
        st.markdown("**AS-IS — current process (from brief evidence)**")
        for _i, _s in enumerate(_pm["as_is_steps"], 1):
            st.markdown(f"{_i}. {_s}")
        if _pm["bottlenecks"]:
            st.markdown("**Bottlenecks evidenced in the brief**")
            st.dataframe(pd.DataFrame(_pm["bottlenecks"]), use_container_width=True, hide_index=True)
        with st.expander("AS-IS Mermaid + BPMN 2.0 structured text"):
            st.code(_pm["as_is_mermaid"], language="text"); st.code(_pm["as_is_bpmn"], language="text")
    with _ar:
        st.markdown("**TO-BE — proposed process (generated primary flow)**")
        for _i, _s in enumerate(_pm["to_be_steps"], 1):
            st.markdown(f"{_i}. {_s}")
        st.markdown("**Pain points the TO-BE must remove (draft personas)**")
        for _p in _pm["pain_points"]:
            st.markdown(f"- {_p}")
        with st.expander("TO-BE Mermaid + BPMN 2.0 structured text"):
            st.code(_pm["to_be_mermaid"], language="text"); st.code(_pm["to_be_bpmn"], language="text")
    st.markdown("**Improvement table — illustrative until discovery baselines the AS-IS**")
    st.dataframe(pd.DataFrame(_pm["improvement"]), use_container_width=True, hide_index=True)
    st.divider()
    st.markdown("### Stakeholder register, RACI, decisions & change control")
    st.dataframe(pd.DataFrame(_sh["register"]), use_container_width=True, hide_index=True)
    st.markdown("**RACI**")
    st.dataframe(pd.DataFrame(_sh["raci"]), use_container_width=True, hide_index=True)
    st.markdown("**Decision log**")
    st.dataframe(pd.DataFrame(_sh["decision_log"]), use_container_width=True, hide_index=True)
    st.markdown("**Change-request register — pre-computed impact templates**")
    st.caption("The price of removing each detected feature or adding each industry-pack suggestion, "
               "computed before anyone asks. A real change needs client-sponsor approval.")
    st.dataframe(pd.DataFrame(res["change_register"]), use_container_width=True, hide_index=True, height=340)

# ================================================================== USER FLOWS
elif tab == "User Flows":
    st.markdown("### User flows — generated from the detected features")
    st.caption("Each flow is shown as a step chain, with Mermaid diagram code you can paste into any Mermaid renderer (mermaid.live, Notion, GitHub) for a visual diagram.")
    for fl in res["flows"]:
        with st.container(border=True):
            st.markdown(f"**{fl['name']}**")
            st.markdown(" → ".join(f"**{s}**" for s in fl["steps"]))
            with st.expander("Mermaid diagram code"):
                st.code(fl["mermaid"], language="text")

# ================================================================== GAPS & RISKS
elif tab == "Gaps & Risks":
    st.markdown("### Elicitation register — ask these BEFORE fixing scope or price")
    st.caption("Every absent/vague brief element: question, why it matters, owner role, "
               "default assumption until answered, priority. Status starts Open.")
    st.dataframe(pd.DataFrame(res["elicitation_register"]), use_container_width=True,
                 hide_index=True, height=340)
    st.markdown("### Missing details (absent elements)")
    if res["missing"]:
        st.dataframe(pd.DataFrame(res["missing"]), use_container_width=True, height=320)
    else:
        st.success("The brief covers all 15 standard elements.")
    st.markdown("### Problems & risks detected in the brief")
    if res["risks"]:
        st.dataframe(pd.DataFrame(res["risks"]), use_container_width=True, height=320)
    else:
        st.success("No structural risks detected.")
    if res["vague_hits"]:
        st.markdown("### Vague language to pin down")
        st.caption("Each of these phrases means different things to the client and the builder. Replace with measurable criteria in discovery.")
        st.dataframe(pd.DataFrame(res["vague_hits"]), use_container_width=True)
    st.markdown("### Evidence register — what kind of claim is each finding?")
    st.caption("Verified / client-provided / assumption / hypothesis / recommendation / needs-validation. "
               "This is the anti-invention ledger: nothing in the analysis pretends to be a fact it is not.")
    st.dataframe(pd.DataFrame(res["evidence_register"]), use_container_width=True, hide_index=True, height=360)

# ================================================================== ESTIMATE
elif tab == "Estimate":
    st.markdown("### Cost & time estimate — waterfall + Monte Carlo range (uncalibrated)")
    _scoped_rows = st.session_state.get(f"scoped_rows_{brief_hash}")
    _base_rows = _scoped_rows if _scoped_rows is not None else feats.to_dict("records")
    if _scoped_rows is not None:
        st.info("Using your **Scope Studio scope** (edited feature set). Edit it in Features & Scope.")
    st.caption("Three-point spread per feature is driven by linked open questions + flags. "
               "Contingency is derived (P80 spread + discrete-risk EMV), never a flat percentage. "
               "Management reserve is not included — a human commercial decision.")
    _defaults = {o["key"]: o["pct"] for o in DEFAULT_OVERHEADS}
    w1, w2, w3, w4, w5, w6 = st.columns(6)
    ba_pct = w1.slider("BA/design %", 0, 40, int(_defaults["ba_design"]))
    q_pct = w2.slider("QA %", 0, 50, int(_defaults["qa"]))
    p_pct = w3.slider("PM %", 0, 30, int(_defaults["pm"]))
    dep_pct = w4.slider("Deploy/UAT/train %", 0, 30, int(_defaults["deployment_uat_training"]))
    t_size = w5.slider("Team size", 1, 10, int(team_size))
    foc = w6.slider("Focus factor", 0.4, 1.0, float(focus_factor), 0.05)
    _overheads = [dict(o, pct=v) for o, v in zip(DEFAULT_OVERHEADS,
                                                 [ba_pct, q_pct, p_pct, dep_pct])]
    w = estimate_from_features(_base_rows, dict(meta, team_size=t_size, focus_factor=foc),
                               elicitation=res["elicitation_register"], risks=res["risks"],
                               industry=res["industry"], overheads=_overheads)
    e1, e2, e3, e4 = st.columns(4)
    e1.metric("Effort P50–P80", f"{w['p50_days']}–{w['p80_days']} person-days")
    e2.metric("Internal cost range", f"{cur} {w['cost']['p50_cost']:,}–{w['cost']['p80_cost']:,}",
              help=w["cost"]["rate_basis"])
    e3.metric("Duration P80", f"{w['duration']['p80']['weeks_computed']} weeks computed",
              help=f"{w['duration']['formula']}; rounded up {w['duration']['p80']['weeks_rounded_up_half']}. "
                   + w["duration"]["label"])
    e4.metric("Contingency (derived)", f"{w['contingency_days']} days", help=w["contingency_basis"])
    bl, br = st.columns([3, 2])
    with bl:
        st.markdown("**Estimate waterfall (P80 planned total)**")
        st.dataframe(pd.DataFrame(w["waterfall"]), use_container_width=True, hide_index=True)
    with br:
        _vals = [x["days"] for x in w["waterfall"][:-1]]
        donut = px.pie(names=[x["line"] for x in w["waterfall"][:-1]], values=_vals,
                       hole=0.55, title="Where the effort goes")
        donut.update_traces(textinfo="percent")
        donut.update_layout(showlegend=True, legend=dict(orientation="h", y=-0.12))
        st.plotly_chart(dark_fig(donut), use_container_width=True)
    st.markdown("**Phase plan — indicative, sequential**")
    pdf = pd.DataFrame(w["phases"])
    starts, acc = [], 0.0
    for wk in pdf["weeks"]:
        starts.append(acc)
        acc += float(wk)
    gantt = go.Figure(go.Bar(x=pdf["weeks"], y=pdf["phase"], base=starts, orientation="h",
                             marker_color="#7c5cff", text=pdf["days"].astype(str) + " days",
                             textposition="inside"))
    gantt.update_layout(xaxis_title="Weeks from kickoff (capacity-feasibility)", yaxis=dict(autorange="reversed"))
    st.plotly_chart(dark_fig(gantt), use_container_width=True)
    st.dataframe(pdf, use_container_width=True, hide_index=True)
    st.divider()
    _pert = res["pert"]
    st.markdown("### Three-point detail — spread driven by open questions + flags")
    st.caption(f"Seeded Beta-PERT Monte Carlo: {w['monte_carlo']['draws']} draws, seed {w['monte_carlo']['seed']}. "
               f"{w['monte_carlo']['method']} Estimate confidence: **{_pert['confidence']}** "
               f"(verdict: {res['completeness_detail']['estimability_verdict']}).")
    if w["three_point"]:
        st.dataframe(pd.DataFrame(w["three_point"]), use_container_width=True, hide_index=True)
    q1, q2, q3 = st.columns(3)
    q1.metric("Expected dev effort", f"{w['dev_expected_days']} person-days",
              help=f"Most-likely sum {w['dev_most_likely_days']} days; right-skewed spread lifts the expected value")
    q2.metric("Correlation bounds (P80)", f"{w['correlation_bounds']['independent_p80_days']}–{w['correlation_bounds']['fully_correlated_p80_days']} days",
              help=w["correlation_bounds"]["basis"])
    q3.metric("Critical-path proxy", f"{_pert['critical_path_dev_days']} dev-days",
              help="Longest dependency chain — not a schedule; no critical-path analysis is claimed")
    st.markdown("**Risks: in-spread vs discrete (no double counting)**")
    st.dataframe(pd.DataFrame([{k: r.get(k) for k in
                                ("risk", "severity", "in_spread", "discrete_probability",
                                 "discrete_impact_days", "discrete_expected_days", "discrete_basis")}
                               for r in w["risks_classified"]]),
                 use_container_width=True, hide_index=True)
    st.markdown("**Assumptions register**")
    for _a in _pert["assumptions"]:
        st.markdown(f"- {_a}")

# ================================================================== AI ENRICHMENT
elif tab == "AI Enrichment":
    st.markdown("### 🤖 AI enrichment — the LLM reads the brief like a senior BA")
    st.caption("The rule engine's numbers stay untouched and are handed to the AI as verified facts it may not change. "
               "Anything the AI adds is labelled, and every number in its output is checked against the facts and the brief.")
    _preview = payload_preview(brief_text, res, meta, ai_provider, ai_model)
    with st.expander("🔍 Preview exact payload that would be sent (nothing sent yet)"):
        st.caption(f"Destination: {_preview['destination']} · Model: {_preview['model']} · "
                   f"{_preview['total_chars']:,} chars · brief chars sent: {_preview['brief_chars_sent']:,}"
                   + (" (truncated)" if _preview["brief_truncated"] else "")
                   + f" · API key included: {_preview['api_key_included']}")
        st.warning(_preview["warning"]) if _preview["leaves_machine"] else st.info(_preview["warning"])
        for _m in _preview["messages"]:
            st.markdown(f"**{_m['role']}**")
            st.code(_m["content"][:6000])
    if not ai_enabled:
        st.info("LLM enrichment is OFF (default). Enable it in the sidebar to run it; "
                "the rule-engine results above are complete without it.")
    if st.button("🤖 Run AI enrichment", disabled=not ai_enabled):
        try:
            with st.spinner(f"Asking {ai_provider} ({ai_model}) to read the brief…"):
                st.session_state["ai_result"] = enrich_brief(brief_text, res, meta, ai_provider, ai_model, ai_key, enabled=ai_enabled)
        except LLMError as e:
            st.error(str(e))
    ai = st.session_state.get("ai_result")
    if ai:
        d = ai["data"]
        st.caption(f"Provider: **{ai['provider']}** · Model: **{ai['model']}**")
        if ai["flagged_numbers"]:
            st.warning(f"⚠️ **Number check flagged {len(ai['flagged_numbers'])} figure(s)** in the AI output that appear in neither the verified facts nor the brief: "
                       f"**{', '.join(ai['flagged_numbers'])}**. Treat those as AI inventions — do not quote them.")
        else:
            st.success("✅ Number check passed — every figure in the AI output traces to the verified facts or the brief itself.")
        st.markdown("**Executive summary (AI)**")
        st.markdown(d["executive_summary"])
        st.markdown("**Business understanding (AI)**")
        st.markdown(d["business_understanding"])
        if d["extra_features"]:
            st.markdown("**Extra features the AI spotted** (not in the rule estimate — a BA must price these before quoting)")
            st.dataframe(pd.DataFrame(d["extra_features"]), use_container_width=True)
        if d["extra_risks"]:
            st.markdown("**Extra risks the AI spotted**")
            st.dataframe(pd.DataFrame(d["extra_risks"]), use_container_width=True)
        if d["clarifying_questions"]:
            st.markdown("**Sharper questions to ask the client (AI)**")
            for q in d["clarifying_questions"]:
                st.markdown(f"- {q}")
        if d["competitor_leads"]:
            st.markdown("**Competitor leads — ⚠️ research leads to verify, NOT facts**")
            st.dataframe(pd.DataFrame(d["competitor_leads"]), use_container_width=True)
        if d["persona_notes"]:
            st.markdown("**Persona insights (AI)**")
            for p in d["persona_notes"]:
                st.markdown(f"- {p}")
        st.markdown("**Proposal narrative (AI draft)** — also available in the Proposal tab")
        st.markdown(d["proposal_narrative"])
    else:
        st.info("Not run yet. Pick a provider in the sidebar — Ollama is free and fully private — then click Run AI enrichment.")

# ================================================================== PROPOSAL & HANDOVER
elif tab == "Scope & Approach & Handover":
    st.markdown("### Scope & Approach (Draft) — generated from the ProjectModel")
    st.warning("DRAFT — not reviewed, not approved, not a quote. Commercial pricing/terms require human decision.")
    proposal = build_proposal_md(res, meta) + "\n---\n\n" + facts_markdown(session_model)
    _ai = st.session_state.get("ai_result")
    if _ai:
        with st.expander("🤖 AI-written narrative for this proposal (number-checked)"):
            st.markdown(_ai["data"]["proposal_narrative"])
            st.caption("Drafted by the AI from the verified facts; review before sending. "
                       + (f"⚠️ Flagged figures: {', '.join(_ai['flagged_numbers'])}" if _ai["flagged_numbers"] else "Number check passed."))
    st.markdown(proposal)
    st.download_button("⬇ Download Scope & Approach draft (.md)", proposal.encode("utf-8"),
                       "scopeiq_scope_and_approach_draft.md", "text/markdown")
    st.download_button("⬇ Download ProjectModel (.scopeiq.json) — incl. fact reviews",
                       model_to_json(session_model).encode("utf-8"),
                       "project.scopeiq.json", "application/json")
    st.download_button("⬇ Download facts register (.md)",
                       facts_markdown(session_model).encode("utf-8"),
                       "scopeiq_facts_register.md", "text/markdown")
    st.divider()
    st.markdown("### Requirements handover pack")
    st.caption("The handover pack (tiered by audience — decision / BA-architecture / delivery; see 00_pack_index.md; every .md carries document control version/date/status/brief hash; incl. ProjectModel JSON, traceability health, ADR/benefits registers, Jira + Azure DevOps backlog CSVs): BRD, Scope & Approach draft, research scaffold, user flows, feature/scope CSV, gap & risk register, estimate CSV, the original brief, acceptance criteria & user stories, industry pack with NFRs, traceability matrix (Given/When/Then + UAT cases), AS-IS/TO-BE process model, stakeholders/RACI/change control, evidence & risk register, and the three-point estimate with assumptions. All artefacts are Draft until human review.")
    _graph = res.get("traceability_graph", {})
    st.download_button("⬇ Backlog for Jira import (.csv)", backlog_jira_csv(_graph).encode("utf-8"),
                       "scopeiq_backlog_jira.csv", "text/csv")
    st.download_button("⬇ Backlog for Azure DevOps import (.csv)", backlog_azure_csv(_graph).encode("utf-8"),
                       "scopeiq_backlog_azure_devops.csv", "text/csv")
    if st.button("🛠️ Prepare handover pack (.zip)"):
        # Session model carries human fact reviews into the pack's ProjectModel.
        st.session_state["pack"] = build_handover_pack(
            dict(res, project_model=session_model), meta, brief_text)
    if st.session_state.get("pack"):
        st.download_button("📦 Download handover pack (.zip)", st.session_state["pack"],
                           "scopeiq_handover_pack.zip", "application/zip")

st.markdown("---")
st.caption("ScopeIQ · Stepper Intake→Understand→Gaps→Scope→Estimate→Review→Export · human fact review (confirmed only by human) · save/load .scopeiq.json · brief v1→v2 diff · ProjectModel JSON · waterfall + Monte Carlo P50-P80 · Draft artefacts · optional LLM enrichment OFF by default with number-guard · Desktop-first · Core works offline")
