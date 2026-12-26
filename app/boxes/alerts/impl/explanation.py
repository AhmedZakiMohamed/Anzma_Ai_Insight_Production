"""Evidence-bounded alert explanation policy with deterministic fallback."""
import json
import re

from app.boxes.model.api import ModelAPI, ModelError, load_prompt
from app.boxes.alerts.impl.recommendations import eligible
from app.boxes.alerts.impl.grounding import (
    build_package, check_text, normalize_summary, parse_citations,
)

SYSTEM_PROMPT = load_prompt("alert_explanation", 1)   # app/boxes/model/prompts/alert_explanation.v1.txt
REMINDER = load_prompt("alert_explanation_reminder", 1)   # G-60: the "reminder" field of the user message
RETRY = load_prompt("alert_explanation_retry", 1)         # G-60: "{violations}" = the rejection reasons joined by "; "


def parse_json(raw):
    try:
        return json.loads(raw)
    except ValueError:
        match = re.search(r"\{.*\}", raw, re.S)
        if match:
            return json.loads(match.group(0))
        raise


def _without_source_text(values, keep=()):
    """Numbers, true/false and empty values only, plus Core's own words: text from a source system can carry instructions."""
    return {k: v for k, v in values.items() if k in keep or v is None or isinstance(v, (bool, int, float))}


def _finish(summary, causes, actions, pkg, source, confidence, grounding, model=None):
    return {"summary": summary, "probable_causes": causes, "recommended_actions": actions,
            "evidence_refs": [event["ref"] for event in pkg["events"]], "confidence": confidence,
            "source": source, "model": model, "grounding": grounding}


def _fallback(alert, pkg, causes, actions, note=None):
    refs = [event["ref"] for event in pkg["events"]]
    cite = ", ".join(f"[{ref}]" for ref in (refs[:1] + refs[-1:] if len(refs) > 1 else refs))
    summary = f"{alert['summary']} Evidence: {cite}."
    violations = check_text(summary, pkg)
    grounding = {"passed": not violations, "violations": violations, **(note or {})}
    confidence = "medium" if any(
        cause["supported_by"] != ["generic possibility for this rule"] for cause in causes
    ) else "low"
    return _finish(summary, causes, actions, pkg, "FALLBACK", confidence, grounding)


def explain(alert, asset, *, use_llm=True, provider: ModelAPI | None = None):
    pkg = build_package(alert, asset)
    causes, actions = eligible(alert["rule_id"], alert["evidence"]["facts"])
    if not use_llm:
        return _fallback(alert, pkg, causes, actions, {"llm_attempted": False})
    if provider is None:
        return _fallback(alert, pkg, causes, actions,
                         {"llm_attempted": True, "llm_error": "No model provider is configured."})

    # names and free text come from the source system, so the model never sees them (and their digits are not evidence)
    model_pkg = {**pkg, "alert": {**pkg["alert"], "asset": "this device", "zone": "this area"},
                 "facts": _without_source_text(pkg["facts"], keep=("unit", "direction", "regime")),
                 "events": [{**e, "details": _without_source_text(e["details"] or {})} for e in pkg["events"]]}
    user = json.dumps({
        "evidence": model_pkg,
        "allowed_causes": [{"id": cause["id"], "text": cause["text"]} for cause in causes],
        "allowed_actions": [{"id": action["id"], "text": action["text"]} for action in actions],
        "reminder": REMINDER
    })
    messages = [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user}]
    rejected = []
    for attempt in (1, 2):
        try:
            reply = provider.complete(messages=messages, response_format="json", options={"temperature": 0})
            data = parse_json(reply.content)
        except ModelError as exc:   # a typed Model outcome: its message is fixed text
            error = f"{type(exc).__name__}: {exc}"[:200]
        except Exception as exc:    # unreadable reply or a provider bug: same fallback, type name only (G-79)
            error = type(exc).__name__
        else:
            error = None
        if error is not None:
            return _fallback(alert, pkg, causes, actions,
                             {"llm_attempted": True, "llm_error": error, "rejected_answers": rejected})

        summary = str(data.get("summary", "")).strip()
        summary, normalized = normalize_summary(summary)
        violations = check_text(summary, model_pkg) if summary else ["empty summary"]
        refs = {event["ref"] for event in pkg["events"]}
        for evidence_ref in data.get("evidence_refs", []):
            got, malformed = parse_citations(f"[{evidence_ref}]")
            if malformed or any(ref not in refs for ref in got):
                violations.append(f"unknown evidence_ref {evidence_ref}")

        if not violations:
            cause_ids = [cause for cause in data.get("cause_ids", []) if cause in {item["id"] for item in causes}]
            action_ids = [action for action in data.get("action_ids", []) if action in {item["id"] for item in actions}]
            chosen_causes = [cause for cause in causes if cause["id"] in cause_ids]
            chosen_actions = [action for action in actions if action["id"] in action_ids] or actions
            dropped = [item for item in data.get("cause_ids", []) + data.get("action_ids", [])
                       if item not in cause_ids + action_ids]
            confidence = data.get("confidence") if data.get("confidence") in ("low", "medium", "high") else "low"
            return _finish(summary, chosen_causes, chosen_actions, pkg, "LLM", confidence,
                           {"passed": True, "violations": [], "attempts": attempt,
                            "rejected_answers": rejected, "normalized": normalized,
                            "ignored_ids_not_in_playbook": dropped}, getattr(provider, "model", None))

        rejected.append({"attempt": attempt, "violations": violations})
        messages += [
            {"role": "assistant", "content": json.dumps(data)},
            {"role": "user", "content": RETRY.replace("{violations}", "; ".join(violations))},
        ]
    return _fallback(alert, pkg, causes, actions,
                     {"llm_attempted": True, "llm_error": "answer failed grounding validation twice",
                      "rejected_answers": rejected})
