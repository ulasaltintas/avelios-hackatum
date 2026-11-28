"""Did the student tell the patient a diagnosis, and was it the right one?

One small LLM call (temperature 0) reads the numbered transcript and the case's diagnosis and answers:
  stated    the diagnosis the student gave the patient, in the student's words ("" if none)
  verdict   correct | partly | incorrect | not_stated
Code then checks the evidence: what the student "stated" must really be in one of the student's turns,
otherwise the verdict becomes not_stated. Questions ("Do you have asthma?") don't count as a diagnosis.
"""
from __future__ import annotations

import re

from vip.config import chat_cost
from vip.openai_api import OpenAIClient

from .history import numbered_transcript, to_turns

VERDICTS = ["correct", "partly", "incorrect", "not_stated"]

SCHEMA = {
    "type": "object",
    "properties": {
        "evidence_turns": {"type": "array", "items": {"type": "integer"}},
        "stated": {"type": "string"},
        "verdict": {"type": "string", "enum": VERDICTS},
        "explanation": {"type": "string"},
    },
    "required": ["evidence_turns", "stated", "verdict", "explanation"],
    "additionalProperties": False,
}

PROMPT = """You check whether a medical student told the patient what they think is wrong during a practice
consultation, and whether that matches the case's diagnosis. Use ONLY the transcript.

- evidence_turns: the numbers of the STUDENT turns where the student names a condition or explains what they
  think is wrong (e.g. "this sounds like asthma", "I think it's a chest infection", "it's probably your
  heart"). A question ("Do you have asthma?", "Could it be the flu?") or a plan without a condition ("we'll
  do some tests") does NOT count.
- stated: that diagnosis, copied from the student's words; empty if there is none.
- verdict:
  "correct"    the same condition as the case diagnosis (synonyms and lay terms count: "heart attack" =
               myocardial infarction, "strep throat" = streptococcal pharyngitis);
  "partly"     close but less specific or only partly right ("chest infection" for pneumonia, "a heart
               problem" for angina, the right organ but the wrong condition);
  "incorrect"  a different condition;
  "not_stated" the student gave the patient no diagnosis.
- explanation: one short sentence to the student ("You ..."). Do not reveal the case diagnosis if the
  verdict is not "correct"."""


def _norm(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9']+", text.lower().replace("’", "'")))


def judge_diagnosis(client: OpenAIClient | None, model: str | None, diagnosis: str | None, history: list[dict],
                    fixed: bool = False) -> dict | None:
    """{"verdict", "stated", "evidence_turns", "explanation", "cost_usd"}, or None if the case has no diagnosis.
    fixed=True: a placeholder (not_stated) without an LLM call."""
    if not diagnosis:
        return None
    turns = to_turns(history)
    student = {t["turn"]: t["text"] for t in turns if t["speaker"] == "student"}
    nothing = {"verdict": "not_stated", "stated": "", "evidence_turns": [],
               "explanation": "You did not tell the patient what you think is wrong.", "cost_usd": 0.0}
    if fixed or not student:
        return nothing
    raw, usage = client.chat_json(model, [
        {"role": "system", "content": PROMPT},
        {"role": "user", "content": f"CASE DIAGNOSIS: {diagnosis}\n\nTRANSCRIPT\n{numbered_transcript(turns)}"}],
        "diagnosis_check", SCHEMA, temperature=0)
    cost = chat_cost(model, usage)
    verdict = raw.get("verdict") if raw.get("verdict") in VERDICTS else "not_stated"
    stated = str(raw.get("stated", "")).strip()
    evidence = [n for n in dict.fromkeys(raw.get("evidence_turns", [])) if n in student]
    if stated and not evidence:  # the turn number was forgotten: find the student's own words
        evidence = [n for n, text in student.items() if _norm(stated) and _norm(stated) in _norm(text)]
    if verdict == "not_stated" or not stated or not evidence:  # no real evidence: no diagnosis was given
        return {**nothing, "cost_usd": cost}
    explanation = str(raw.get("explanation", "")).strip()
    return {"verdict": verdict, "stated": stated, "evidence_turns": evidence,
            "explanation": explanation[:1].upper() + explanation[1:], "cost_usd": cost}
