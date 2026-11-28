"""After the talk: written feedback from a clinical teacher (moved from vip/feedback.py)."""
from __future__ import annotations

from vip.config import chat_cost
from vip.openai_api import OpenAIClient

from .history import transcript_text

_LIST = {"type": "array", "items": {"type": "string"}}
# Only what the results page shows. (The history write-up, free-text communication comments, likely
# diagnoses and overall summary were dropped: unused, and they made this call slower.)
FEEDBACK_SCHEMA = {
    "type": "object",
    "properties": {"strengths": _LIST, "improvements": _LIST},
    "required": ["strengths", "improvements"],
    "additionalProperties": False,
}


def llm_feedback(client: OpenAIClient, model: str, case: dict, history: list[dict],
                 assessment: dict | None = None) -> dict:
    """Written feedback. With an assessment, the facts carry their verified status so the feedback agrees
    with the checklist on the same results screen."""
    label = {"covered": "UNCOVERED", "partial": "PARTLY uncovered", "not_covered": "NOT uncovered"}

    def line(f: dict) -> str:
        text = f"- [{'KEY' if f.get('importance') == 'key' else 'supporting'}] [{f['category']}] {f['clinical']}"
        if assessment:
            a = assessment.get(f["id"], {"status": "not_covered"})
            text += f" -> {label[a['status']]}" + (f" (missing: {a['missing']})" if a.get("missing") else "")
        return text

    facts = "\n".join(line(f) for f in case["facts"])
    checklist_rule = (" The facts are marked with their VERIFIED status (checked against the transcript). Your "
                      "feedback must agree with it: never say the student found or asked about "
                      "something marked NOT uncovered.") if assessment else ""
    messages = [
        {"role": "system", "content": (
            "You are an experienced clinical teacher. A medical student just practised taking a history from a "
            "simulated patient. Give specific, kind, honest feedback: what went well (strengths) and what to "
            "improve (improvements), 2-3 short points each. Quote the student's own words as examples." + checklist_rule)},
        {"role": "user", "content": (
            f"Case answer key (the student never saw this):\nDiagnosis: {case.get('diagnosis', 'not given')}\n"
            f"Facts:\n{facts}\n\nTranscript:\n{transcript_text(history)}")},
    ]
    result, usage = client.chat_json(model, messages, "history_feedback", FEEDBACK_SCHEMA, temperature=0.3)
    return {"feedback": result, "cost_usd": chat_cost(model, usage)}
