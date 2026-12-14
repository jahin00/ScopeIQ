"""
ScopeIQ ProjectModel — the single JSON-serialisable source of truth
(schema_version 1). `analyse()` is pure: brief text + meta in, model out.
All artefacts (Scope & Approach draft, handover pack, app views) render
from this model. Save/load as `.scopeiq.json`.

The model is a Draft decision-support artefact: scope approval, pricing,
risk acceptance and sign-off remain human acts. No market sizes, competitor
facts or prices are generated.
"""
import json

from scope_engine import analyse_brief

SCHEMA_VERSION = 1


def analyse(text: str, meta: dict = None) -> dict:
    """Pure analysis: returns the ProjectModel dict for a brief."""
    res = analyse_brief(text or "", dict(meta or {}))
    return res["project_model"]


def model_to_json(model: dict) -> str:
    _validate(model)
    return json.dumps(model, indent=2, ensure_ascii=False)


def model_from_json(payload: str) -> dict:
    try:
        model = json.loads(payload)
    except (json.JSONDecodeError, TypeError) as exc:
        raise ValueError(
            "This file is not valid JSON, so it is not a ScopeIQ project "
            f"file (.scopeiq.json). Parser said: {exc}") from exc
    _validate(model)
    return model


def save_project_model(model: dict, path: str) -> str:
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(model_to_json(model))
    return path


def load_project_model(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        return model_from_json(fh.read())


def _validate(model) -> None:
    if not isinstance(model, dict):
        raise ValueError("ProjectModel must be a JSON object")
    if model.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(
            f"Unsupported ProjectModel schema_version: {model.get('schema_version')!r} "
            f"(expected {SCHEMA_VERSION})")
    for key in ("completeness", "elicitation_register", "features", "scope",
                "acd_log", "estimate", "artefacts"):
        if key not in model:
            raise ValueError(f"ProjectModel missing required section: {key} "
                             "— the file may be truncated or from another tool")
    if "facts" in model and not isinstance(model["facts"], list):
        raise ValueError("ProjectModel 'facts' must be a list")
