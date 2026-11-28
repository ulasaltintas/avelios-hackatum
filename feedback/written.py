"""After the talk: written feedback from a clinical teacher (moved from vip/feedback.py)."""
from __future__ import annotations

import re

from vip.config import chat_cost
from vip.openai_api import OpenAIClient

from .coverage import key_facts
from .history import transcript_text

_LIST = {"type": "array", "items": {"type": "string"}}
# Only what the results page shows. (The history write-up, free-text communication comments, likely
# diagnoses and overall summary were dropped: unused, and they made this call slower.)
FEEDBACK_SCHEMA = {
    "type": "object",
    "properties": {"strengths": _LIST, "improvements": _LIST, "try_saying": _LIST},
    "required": ["strengths", "improvements", "try_saying"],
    "additionalProperties": False,
}


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z']+", text.lower()))


def without_example(improvement: str, example: str) -> str:
    """Drop a sentence of the improvement that quotes the example ("Next time, try asking, 'What ...?'"): the
    example is shown on its own right below it. Keeps at least one sentence."""
    text, want = improvement.strip(), _words(example)
    if not want:
        return improvement
    # A quote opens after a space, comma or colon and closes before a space, punctuation or the end, so the
    # apostrophe in "I'm" is neither; the quote may hold several sentences ("Can you...? Is it dry?").
    for m in _OPEN.finditer(text):
        close = _CLOSE.search(text, m.end())
        if not close or len(_words(text[m.end():close.start()]) & want) < 0.6 * len(want):
            continue
        start = max((b.end() for b in _SENTENCE_END.finditer(text, 0, m.start())), default=0)
        stop = _REST_OF_SENTENCE.match(text, close.end()).end()
        kept = " ".join((text[:start] + " " + text[stop:]).split())
        return without_example(kept, example) if kept else improvement
    return improvement


_OPEN = re.compile(r"(?:^|(?<=[\s,:(]))['\"“‘]")
_CLOSE = re.compile(r"['\"”’](?![a-z])", re.I)
_SENTENCE_END = re.compile(r"[.!?]+\s+")
_REST_OF_SENTENCE = re.compile(r"[^.!?]*[.!?]*")


# Points almost everyone passes with minimal effort: praised only when there is nothing better to praise.
BASIC_POINTS = {"greets_introduces", "open_question", "plain_language", "respectful"}


def checklist_text(checklist: dict | None) -> str:
    """The verified communication checklist as PASSED / FAILED lines with their reasons."""
    if not checklist:
        return ""
    def ok(c: dict) -> str:  # a "throughout" point passes because nothing went wrong: there is no quote to show
        basic = " [BASIC]" if c["id"] in BASIC_POINTS else ""
        if c.get("rule") == "throughout":
            return f"- {c['label']}{basic} (across the whole talk; do not quote an example)"
        return f"- {c['label']}{basic}" + (f": {c['comment']}" if c.get("comment") else "")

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
            "- Praise what really took skill, the most meaningful first: a correct diagnosis, KEY facts the student "
            "uncovered (say which), and harder skills such as empathy, exploring ideas and concerns, clarifying, "
            "summarising or closing well. Points marked [BASIC] (greeting, opening question, plain language, "
            "respect) are minimal effort: mention them ONLY if there is nothing better to praise.",
            "- Improvements come mainly from FAILED points and missed KEY facts, the most important first. For each, "
            "say what to do next time.",
        ]
    rules.append("try_saying: for EACH improvement, in the same order, the exact words the student could say to THIS "
                 "patient next time: one or two natural spoken sentences in plain language, warm and specific to the "
                 "case, without quotation marks (e.g. 'That sounds really worrying for you. What concerns you most "
                 "about it?'). The improvement text itself must NOT contain an example sentence or a quote of what to say "
                 "(that goes only in try_saying). No placeholders like [Your Name]: use 'I'm Alex, one of the medical "
                 "students'. Never put the case diagnosis in an example. Use an empty string only if the improvement "
                 "is not about something to say.")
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
    # one example per improvement, in order ("" where there is none), without wrapping quotes
    examples = [str(x).strip().strip('"\'“”‘’').strip() for x in result.get("try_saying") or []]
    improvements = (result.get("improvements") or [])[:3]  # at most 3, the most important first: less to read
    result["improvements"], result["strengths"] = improvements, (result.get("strengths") or [])[:3]
    result["try_saying"] = (examples + [""] * len(improvements))[: len(improvements)]
    result["improvements"] = [without_example(i, e) for i, e in zip(improvements, result["try_saying"])]
    return {"feedback": result, "cost_usd": chat_cost(model, usage)}
