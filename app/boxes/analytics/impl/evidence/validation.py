"""
validation.py  (Day 2 - Ahmed: evidence grounding and AI reliability)

Analytics box (step 14): ONLY the tool-answer response contract is here (constants, ``standard_response``,
``freshness_limitation``). The alert-explanation flow that used to share this file moved, unchanged, to
``app/domain/ai/alert_validation.py`` (Alerts box, open question O4).


Aligned with API_CONTRACT.md section 8, with ONE contract change (see CONTRACT_CHANGES.md):
  validation = {"status": grounding_supported|not_validated|failed, "scope": "grounding",
                "checks_run": [...], "errors": [...], "attempts": n}
  "grounding_supported" only when checks_run is non-empty and every check passed. It means: every number, time,
  date and citation in the text exists in the stored evidence, and every cause/action comes from the approved
  playbook. It does NOT mean the explanation is semantically correct; nothing here is called "validated"
  because no independent semantic check exists.
  data_sufficiency : complete | partial | no_data
  ai_source        : llm | fallback | rules
  references       : {"assets": [ids], "incidents": [ids]}

Validation runs on the FINAL text whatever produced it (model or deterministic fallback). checks_run lists only
checks that really ran. These checks are GROUNDING checks (values, citations, playbook membership); they are not a
semantic check of meaning - see the note in the hand-over about DATA_MODEL rule 7.
"""

GROUNDING_SUPPORTED, FAILED, NOT_VALIDATED = "grounding_supported", "failed", "not_validated"
SCOPE = "grounding"
COMPLETE, PARTIAL, NO_DATA = "complete", "partial", "no_data"


def standard_response(*, answer, evidence, references, model_used, tool_used, ai_source, data_sufficiency,
                      validation, limitations, window=None, language="en"):
    """Contract envelope. Refuses 'grounding_supported' unless checks ran and nothing failed."""
    status = (validation or {}).get("status", NOT_VALIDATED)
    if status == GROUNDING_SUPPORTED and (not validation.get("checks_run") or validation.get("errors")):
        raise ValueError("'grounding_supported' requires recorded checks and no errors")
    return {"answer": answer, "language": language, "tool_used": tool_used, "model_used": model_used,
            "ai_source": ai_source, "data_sufficiency": data_sufficiency, "window": window,
            "evidence": evidence, "references": references, "validation": validation or
            {"status": NOT_VALIDATED, "scope": SCOPE, "checks_run": [], "errors": [], "attempts": 0},
            "limitations": limitations}


def freshness_limitation(as_of):
    """as_of: datetime or ISO string, or None."""
    if as_of is None:
        return None
    text = as_of.strftime("%Y-%m-%d %H:%M") if hasattr(as_of, "strftime") else str(as_of)[:16].replace("T", " ")
    return f"Data is current only up to {text} UTC (the latest stored record); later events are not reflected."
