"""Hints for a student who is stuck: what to ask about next, never the answer. Free: code only, no model.

A hint points at the most important part of the history the student hasn't uncovered yet (key facts first,
in the usual order of a history). After HINT_LIMIT hints the student gets a warning instead: which areas
they still missed, how to approach a history in a structured way, and which condition to read up on.
"""
from __future__ import annotations

import json
import re

from .config import ROOT

HINT_LIMIT = 3
ORDER = ["presenting complaint", "negatives", "past medical history", "medication", "allergies",
         "family history", "social history", "ideas, concerns, expectations"]
AREA_NAMES = {
    "presenting complaint": "the main symptom in detail", "negatives": "associated symptoms and red flags",
    "past medical history": "past illnesses", "medication": "medicines", "allergies": "allergies",
    "family history": "family history", "social history": "social history (smoking, alcohol, work, home)",
    "ideas, concerns, expectations": "their ideas, concerns and expectations",
}
AREA_HINTS = {
    "negatives": "Screen for other symptoms that often come with this problem, including warning signs.",
    "past medical history": "You haven't asked about past illnesses, operations or hospital stays yet.",
    "medication": "You haven't asked about medicines yet. Does {who} take anything regularly, "
                  "including over-the-counter remedies?",
    "allergies": "Ask about allergies, especially to medicines.",
    "family history": "Ask whether any illnesses run in the family.",
    "social history": "Ask about smoking, alcohol, work and who {who_short} lives with.",
    "ideas, concerns, expectations": "Ask what {who_short} thinks is going on, what worries them most, and what "
                                     "they hope to get from today (ICE).",
}
# Which part of the main symptom an uncovered fact is about (SOCRATES), checked in this order.
SYMPTOM_ASPECTS = [
    (r"start|onset|began|since|ago|duration|\d+ (day|week|month|year)s?", "Ask when it started and how it has changed since."),
    (r"worse|better|relie|eased|trigger|exertion|lying|movement|stairs|exercise", "Ask what makes it better or worse."),
    (r"radiat|spread|goes (to|into|down)", "Ask whether it spreads anywhere."),
    (r"severity|/10|out of 10|scale|mild|moderate|severe|worst", "Ask how bad it is, for example on a scale from 0 to 10."),
    (r"constant|intermittent|comes and goes|episod|night|morning|evening|frequen", "Ask whether it's constant or comes and goes, and when it happens."),
    (r"sharp|dull|burn|ach|throbb|stabb|tight|crush|pressure|character|feels like", "Ask what it feels like, in their own words."),
    (r"left|right|side|located|location|where|upper|lower|back|front", "Ask exactly where it is."),
]
STRUCTURE = ("A structured history helps: start with an open question, explore the main symptom fully (site, onset, "
             "character, radiation, associated symptoms, timing, what makes it better or worse, severity), then "
             "past illnesses, medicines and allergies, family and social history, and finish by asking about the "
             "patient's ideas, concerns and expectations.")


def _who(case: dict) -> tuple[str, str]:
    carer = str(case.get("speaker", "patient")).strip().lower() != "patient"
    return ("the child", "the family") if carer else ("the patient", "the patient")


def _uncovered(case: dict, revealed: list[str]) -> list[dict]:
    """Facts not yet uncovered: key facts from the source first, then the rest, each in history order."""
    seen = set(revealed)
    rank = {c: i for i, c in enumerate(ORDER)}
    facts = [f for f in case["facts"] if f["id"] not in seen]
    return sorted(facts, key=lambda f: (f.get("importance") != "key", bool(f.get("generated")),
                                        rank.get(f["category"], len(ORDER))))


def next_hint(case: dict, revealed: list[str], given: list[str]) -> str | None:
    """The next nudge (a different topic from the hints already given), or None if nothing is left."""
    who, who_short = _who(case)
    for f in _uncovered(case, revealed):
        if f["category"] == "presenting complaint":
            text = next((h for p, h in SYMPTOM_ASPECTS if re.search(p, f["clinical"], re.I)),
                        "Ask more about the main symptom: anything else about it you haven't explored?")
        else:
            text = AREA_HINTS.get(f["category"], "")
        text = text.format(who=who, who_short=who_short)
        if text and text not in given:
            return text
    return None


def study_link(case: dict) -> dict | None:
    """The condition to read up on, with its MedlinePlus page when reference/textbook_symptoms.json has one."""
    name = case.get("diagnosis")
    if not name:
        return None
    try:
        ref = json.loads((ROOT / "reference" / "textbook_symptoms.json").read_text(encoding="utf-8"))["conditions"]
        for entry in ref.values():
            if re.search(entry["diagnosis_pattern"], name, re.I):
                return {"condition": name, "url": entry["url"]}
    except (OSError, ValueError, KeyError):
        pass
    return {"condition": name, "url": None}


def limit_message(case: dict, revealed: list[str]) -> dict:
    """After the last hint: what the student missed, how to fix it, and what to study."""
    missing = list(dict.fromkeys(f["category"] for f in _uncovered(case, revealed)))
    areas = [AREA_NAMES.get(c, c) for c in ORDER if c in missing]
    struggled = ("You still haven't covered: " + ", ".join(areas) + ".") if areas else \
        "You've uncovered most of the history; try summarising it back to the patient and closing."
    return {"message": f"You've used all {HINT_LIMIT} hints for this consultation. {struggled}",
            "fix": STRUCTURE, "study": study_link(case)}
