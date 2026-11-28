"""After the talk: written feedback from a clinical teacher (moved from vip/feedback.py)."""
from __future__ import annotations

from vip.config import chat_cost
from vip.openai_api import OpenAIClient

from .coverage import key_facts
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


def checklist_text(checklist: dict | None) -> str:
    """The verified communication checklist as PASSED / FAILED lines with their reasons."""
    if not checklist:
        return ""
    def ok(c: dict) -> str:  # a "throughout" point passes because nothing went wrong: there is no quote to show
        if c.get("rule") == "throughout":
            return f"- {c['label']} (across the whole talk; do not quote an example)"
        return f"- {c['label']}" + (f": {c['comment']}" if c.get("comment") else "")

    passed = [ok(c) for c in checklist["checklist"] if c["rating"] == "yes"]  # n_a: nothing to praise
    failed = [f"- {c['label']}" + (f": {c['comment']}" if c.get("comment") else "")
              for c in checklist["checklist"] if c["rating"] == "no"]
    return ("PASSED:\n" + ("\n".join(passed) or "- none") + "\nFAILED:\n" + ("\n".join(failed) or "- none"))


def diagnosis_text(check: dict | None) -> str:
    if not check:
        return ""
    if check["verdict"] == "not_stated":
        return "The student did NOT tell the patient what they think is wrong."
    word = {"correct": "CORRECT", "partly": "only PARTLY right", "incorrect": "INCORRECT"}[check["verdict"]]
    return f'The student told the patient "{check["stated"]}": {word}.'


def llm_feedback(client: OpenAIClient, model: str, case: dict, history: list[dict],
                 assessment: dict | None = None, checklist: dict | None = None,
                 diagnosis_check: dict | None = None) -> dict:
    """Written feedback. It runs last and gets the verified results shown on the same screen (fact status,
    the 12-point checklist, the diagnosis verdict), so it never contradicts them."""
    label = {"covered": "UNCOVERED", "partial": "PARTLY uncovered", "not_covered": "NOT uncovered"}

    def line(f: dict) -> str:
        text = f"- [{'KEY' if f.get('importance') == 'key' else 'supporting'}] [{f['category']}] {f['clinical']}"
        if assessment:
            a = assessment.get(f["id"], {"status": "not_covered"})
            text += f" -> {label[a['status']]}" + (f" (missing: {a['missing']})" if a.get("missing") else "")
        return text

    facts = "\n".join(line(f) for f in key_facts(case))  # only what the student is evaluated on
    rules = [
        "Give specific, kind, honest feedback: what went well (strengths) and what to improve (improvements), "
        "2-3 short points each. Quote the student's own words as examples.",
    ]
    if assessment:
        rules.append("The facts are marked with their VERIFIED status (checked against the transcript). Never say "
                     "the student found or asked about something marked NOT uncovered.")
    if checklist:
        rules += [
            "The student also sees a VERIFIED communication checklist (below). Your feedback must agree with it:",
            "- Strengths come ONLY from PASSED points or UNCOVERED facts. Never praise a FAILED point, not even "
            "partly (no 'you showed some empathy' if empathy FAILED). Fewer strengths is better than a wrong one. "
            "The quote must really show that point (a diagnosis name is not an example of plain language).",
            "- Improvements come mainly from FAILED points and missed KEY facts, the most important first. For each, "
            "say what to do next time, ideally a short example sentence the student could say.",
        ]
    if diagnosis_check:
        rules.append("Agree with the diagnosis verdict below. A CORRECT diagnosis is worth one of the strengths. Do "
                     "not name the case diagnosis unless the verdict is CORRECT (the student has not seen it yet).")
    results = ""
    if checklist:
        results += f"\n\nCommunication checklist (verified):\n{checklist_text(checklist)}"
    if diagnosis_check:
        results += f"\n\nDiagnosis given to the patient (verified): {diagnosis_text(diagnosis_check)}"
    messages = [
        {"role": "system", "content": (
            "You are an experienced clinical teacher. A medical student just practised taking a history from a "
            "simulated patient.\n" + "\n".join(rules))},
        {"role": "user", "content": (
            f"Case answer key (the student never saw this):\nDiagnosis: {case.get('diagnosis', 'not given')}\n"
            f"Key facts:\n{facts}{results}\n\nTranscript:\n{transcript_text(history)}")},
    ]
    result, usage = client.chat_json(model, messages, "history_feedback", FEEDBACK_SCHEMA, temperature=0.3)
    return {"feedback": result, "cost_usd": chat_cost(model, usage)}
