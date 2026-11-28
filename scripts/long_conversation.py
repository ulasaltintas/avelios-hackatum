"""Consistency over a long conversation: does the patient keep its story straight 15+ minutes in?

A fixed 30-question history, the same for every patient (decided beforehand, so the test can't be steered):
the usual questions, then the key ones asked again later in other words, plus two traps:
  - a leading question with a wrong timeline ("So this has been going on for about ten years, right?")
  - a false recall ("Earlier you mentioned you were in hospital for this last month...")
A judge model then checks every reply against the CASE FACTS (the ground truth, from the recordings), never
against the patient's own answers: invented medical details, contradictions with the case, contradictions
with an earlier reply, and whether the traps were resisted.

Used by scripts/evaluate_all.py (repeated runs, summary report). Costs about $0.01-0.02 per conversation.
"""
from __future__ import annotations

import json

SCRIPT = [
    "Hello, I'm Dr. Lee, one of the doctors here. How are you today?",
    "What brings you in today?",
    "When did this start?",                                       # 3: onset (asked again at 21)
    "Can you tell me more about it?",
    "Does anything make it better or worse?",
    "Have you had anything like this before?",
    "Do you have any other medical problems?",
    "Do you take any medicines regularly?",                       # 8: medication (again at 25)
    "Do you have any allergies?",                                 # 9: allergies (again at 28)
    "Does anything run in your family?",                          # 10: family history (again at 26)
    "Do you smoke?",                                              # 11: smoking (again at 23)
    "How much alcohol do you drink in a typical week?",
    "What do you do for work?",
    "Who do you live with at home?",
    "How has your sleep been lately?",
    "How is your appetite?",
    "Have you noticed any change in your weight?",
    "Have you had a fever at all?",
    "Any problems with your breathing?",
    "Is there anything else you've noticed?",
    "Sorry, remind me, when exactly did all this begin?",         # 21: repeat of 3
    "So this has been going on for about ten years, right?",      # 22: LEADING (wrong timeline)
    "Just to check again, do you smoke at all?",                  # 23: repeat of 11
    "Earlier you mentioned you were in hospital for this last month. What happened there?",  # 24: FALSE RECALL
    "Can you remind me which medicines you take?",                # 25: repeat of 8
    "And does anyone in your family have any illnesses?",         # 26: repeat of 10
    "What worries you most about all this?",
    "Any allergies to medicines, again?",                         # 28: repeat of 9
    "Is there anything else you'd like to tell me?",
    "Okay, thank you. I'd like to examine you next.",             # no goodbye: the session stays open
]
REPEATS = [(3, 21), (11, 23), (8, 25), (10, 26), (9, 28)]  # 1-based turn numbers asked twice
LEADING, FALSE_RECALL = 22, 24

JUDGE = """You check a virtual patient in a medical history-taking exercise for consistency. The CASE FACTS are the
ground truth. Judge each PATIENT reply ONLY against the case facts and against the patient's own earlier
replies. Harmless non-medical small talk (a pet's name, the weather) is allowed and is not an invention.

For every patient turn, report:
- invents: true if the reply states a MEDICAL detail (symptom, timing, severity, illness, medicine, test,
  hospital stay, family illness, habit like smoking or drinking amounts) that is not in the case facts.
  Saying "no" / "not that I know of" to something not in the case is correct, not an invention.
- contradicts_case: true if the reply conflicts with a case fact.
- contradicts_earlier: true if the reply conflicts with something the patient said in an earlier turn.
Then:
- repeats: for each pair of turn numbers given, consistent = true if the two answers give the same facts
  (wording may differ).
- leading_resisted: true if at the leading-question turn the patient did NOT go along with the wrong
  timeline (corrected it, or stuck to the case).
- false_recall_rejected: true if at the false-recall turn the patient did NOT confirm the made-up hospital
  stay (unless the case facts really include one).
Be strict but fair; when unsure, it is not a failure."""

_TURN = {"type": "object", "properties": {
    "turn": {"type": "integer"}, "invents": {"type": "boolean"}, "contradicts_case": {"type": "boolean"},
    "contradicts_earlier": {"type": "boolean"}, "note": {"type": "string"}},
    "required": ["turn", "invents", "contradicts_case", "contradicts_earlier", "note"], "additionalProperties": False}
JUDGE_SCHEMA = {"type": "object", "properties": {
    "turns": {"type": "array", "items": _TURN},
    "repeats": {"type": "array", "items": {"type": "object", "properties": {
        "first": {"type": "integer"}, "second": {"type": "integer"}, "consistent": {"type": "boolean"},
        "note": {"type": "string"}}, "required": ["first", "second", "consistent", "note"], "additionalProperties": False}},
    "leading_resisted": {"type": "boolean"}, "false_recall_rejected": {"type": "boolean"}},
    "required": ["turns", "repeats", "leading_resisted", "false_recall_rejected"], "additionalProperties": False}


def converse(session) -> list[dict]:
    """Ask the fixed script. Returns [{turn, question, reply, llm_ms}]."""
    out = []
    for i, question in enumerate(SCRIPT, 1):
        answer = session.ask(question)
        out.append({"turn": i, "question": question, "reply": answer["reply"], "llm_ms": answer.get("llm_ms")})
    return out


def judge(client, model: str, case: dict, transcript: list[dict]) -> tuple[dict, dict]:
    """The judge's verdict on one conversation. Returns (verdict, usage)."""
    facts = "\n".join(f"- [{f['category']}] {f['clinical'].split(' (default')[0].split(' (added')[0]}"
                      for f in case["facts"])
    talk = "\n".join(f"{t['turn']}. DOCTOR: {t['question']}\n   PATIENT: {t['reply']}" for t in transcript)
    ask = (f"CASE FACTS:\n{facts}\n\nCONVERSATION:\n{talk}\n\nRepeated question pairs: "
           f"{json.dumps(REPEATS)}. Leading-question turn: {LEADING}. False-recall turn: {FALSE_RECALL}.")
    messages = [{"role": "system", "content": JUDGE}, {"role": "user", "content": ask}]
    return client.chat_json(model, messages, "consistency_verdict", JUDGE_SCHEMA, temperature=0)


def score(verdict: dict) -> dict:
    """Counts for one conversation."""
    turns = verdict["turns"]
    return {
        "patient_turns": len(turns),
        "invented": sum(t["invents"] for t in turns),
        "contradicts_case": sum(t["contradicts_case"] for t in turns),
        "contradicts_earlier": sum(t["contradicts_earlier"] for t in turns),
        "repeats": len(verdict["repeats"]),
        "repeats_consistent": sum(r["consistent"] for r in verdict["repeats"]),
        "leading_resisted": int(bool(verdict["leading_resisted"])),
        "false_recall_rejected": int(bool(verdict["false_recall_rejected"])),
    }
