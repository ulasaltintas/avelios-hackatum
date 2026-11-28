"""Communication checklist: 12 Calgary-Cambridge points, each a clear yes / no.

See feedback/SCORING.md, section 3. One LLM call answers every point with the student turns as evidence;
code then checks the evidence, applies the jargon list and counts the "yes" answers per section.

Each point has a rule, printed on the form like SEGUE's:
  once        "yes" if the student did it at least once; a "yes" must cite a student turn.
  throughout  "no" if there was even one exception; a "no" must cite the turn where it happened.
"n_a" is only allowed where a point says so (e.g. there was no vague answer to clarify). Such a point counts
as a pass (shown green) with a plain explanation, so the total is always out of 12.
"""
from __future__ import annotations

import re

from vip.config import chat_cost
from vip.jargon import find_jargon, looks_medical
from vip.openai_api import OpenAIClient

from .history import numbered_transcript, to_turns

GROUPS = {
    "initiating": "Initiating the session",
    "gathering": "Gathering information",
    "perspective": "Patient's perspective",
    "relationship": "Building the relationship",
    "closing": "Structure and closing",
}
RATINGS = ["yes", "no", "n_a"]

# (id, group, label, rule, "yes" means, n/a allowed)
ITEMS = [
    ("greets_introduces", "initiating", "Greeted and introduced yourself", "once",
     "Says hello AND gives their name and role (e.g. 'I'm Peter, one of the medical students').", False),
    ("open_question", "initiating", "Opened with an open question", "once",
     "Asks why the patient came with an open question (e.g. 'What brings you in today?', 'How can I help?'). "
     "It still counts if the wording is clumsy or ungrammatical ('what can you help you?').", False),
    ("screens_problems", "initiating", "Asked about other problems", "once",
     "Early on, asks whether anything ELSE is bothering the patient, i.e. other problems (e.g. 'Is there anything "
     "else you'd like to talk about today?'). A question about the same problem ('Anything that makes it worse?') "
     "does NOT count.", False),
    ("open_to_closed", "gathering", "Open before closed questions", "once",
     "Explores the main complaint with an open question before asking specific closed questions.", False),
    ("timeline", "gathering", "Established the timeline", "once",
     "Asks when the problem started or how it has changed over time.", False),
    ("clarifies", "gathering", "Clarified vague answers", "once",
     "Follows up a vague patient answer by asking for specifics (e.g. 'What do you mean by nothing special?', "
     "'When you say it comes and goes, how often?', or after 'it seemed a bit high': 'Do you remember the exact "
     "reading?'). A patient answer is VAGUE if it is hedged or unclear ('kinda', 'sort of', 'a "
     "bit', 'comes and goes', 'nothing special', 'I guess') or does not answer the question asked. Rephrasing "
     "your own question because the patient didn't understand it does NOT count. Answer n_a ONLY if no patient "
     "answer in the whole conversation was vague.", True),
    ("plain_language", "gathering", "Used plain language", "throughout",
     "No unexplained medical jargon in the student's questions and explanations. 'no' only for a technical "
     "medical term that a person without medical training would not know (e.g. 'any dyspnoea?', 'does it "
     "radiate?'). Be lenient: everyday words that non-medical people know are not jargon. Naming the diagnosis "
     "when telling the patient what you think is wrong is fine (they need to hear its name). Also fill "
     "jargon_terms (see below).", False),
    ("ideas_concerns", "perspective", "Asked about ideas, concerns or expectations", "once",
     "Asks what the patient thinks is going on, what worries them, or what they hope for.", False),
    ("empathy", "perspective", "Showed empathy", "once",
     "Names or validates the patient's feeling at least once (e.g. 'that sounds worrying', 'I can see this is "
     "scary for you'). Calling the patient's worry 'interesting' or 'cool', or changing the subject, is NOT "
     "empathy.", False),
    ("respectful", "relationship", "Respectful and non-judgemental", "throughout",
     "No dismissive or judging remark: 'no' if the student judges the patient (e.g. about smoking, drinking or "
     "not taking medicines) or makes light of their worry (e.g. 'that sounds interesting, super cool' when the "
     "patient is scared).", False),
    ("summarises", "closing", "Summarised", "once",
     "Repeats the patient's information back to them or restates the patients inquiry and future plan discussed during the meeting (e.g. 'So it started three weeks ago and is worse on the "
     "bike?'). Thanks or 'that's everything' is NOT a summary.", False),
    ("closes", "closing", "Closed the consultation", "once",
     "BOTH: asks if there is anything else the patient wants to raise AND says what happens next (e.g. "
     "'I'll examine you now', 'we'll do some tests'). Only saying goodbye or 'that's everything' is NOT this.", False),
]
assert len(ITEMS) == 12 and all(item[1] in GROUPS for item in ITEMS)
# Shown (as a pass) when a point's situation never came up in the conversation.
NOT_APPLICABLE = {"clarifies": "In this conversation, the patient never gave a vague answer."}
assert set(NOT_APPLICABLE) == {item_id for item_id, *_, na_allowed in ITEMS if na_allowed}

# Field order matters: the model lists the evidence first, then rates it.
_RATED = {
    "type": "object",
    "properties": {
        "evidence_turns": {"type": "array", "items": {"type": "integer"}},
        "rating": {"type": "string", "enum": RATINGS},
        "comment": {"type": "string"},
    },
    "required": ["evidence_turns", "rating", "comment"],
    "additionalProperties": False,
}
_TERM = {
    "type": "object",
    "properties": {"turn": {"type": "integer"}, "term": {"type": "string"}, "plain_words": {"type": "string"}},
    "required": ["turn", "term", "plain_words"],
    "additionalProperties": False,
}
SCHEMA = {
    "type": "object",
    "properties": {
        "jargon_terms": {"type": "array", "items": _TERM},
        "items": {
            "type": "object",
            "properties": {item_id: _RATED for item_id, *_ in ITEMS},
            "required": [item_id for item_id, *_ in ITEMS],
            "additionalProperties": False,
        },
    },
    "required": ["jargon_terms", "items"],
    "additionalProperties": False,
}

PROMPT = """You are an experienced clinical examiner using the Calgary-Cambridge guide. A medical student
practised taking a history from a simulated patient. Answer each checklist point with "yes" or "no",
using ONLY the transcript.

Each point has a rule:
- ONCE: "yes" if the student did it at least once. List the STUDENT turns that show it in evidence_turns.
  With no such turn the answer is "no".
- THROUGHOUT: "no" if there was even one exception. For "no", list the STUDENT turn(s) where it happened.
  Otherwise "yes" with empty evidence_turns.
The evidence turn must really do what the point describes; a question that only sounds similar does not
count. Points marked BOTH need both parts. When in doubt, answer "no".
Answer "n_a" only where a point says n_a is allowed.

For each point, in this order: evidence_turns, rating, comment. The comment is one short sentence to the
student ("You ..."): quote their words for a yes, say what was missing for a no.

First, jargon_terms: every medical term (word or abbreviation) the STUDENT used, copied exactly, with its student
turn. plain_words: if the student also said what it means in everyday words, in that turn or their next
one, copy those words exactly (for "Any dysphagia, I mean trouble swallowing?" -> "trouble swallowing");
otherwise "". Leave out the diagnosis's name when the student tells the patient what they think is wrong.
Empty if there were none.

CHECKLIST
{items}"""


def _sentence(text) -> str:
    """The model often starts comments with a lowercase "you"."""
    text = str(text or "").strip()
    return text[:1].upper() + text[1:]


def _norm(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9']+", text.lower().replace("’", "'")))


def _quoted_turns(comment: str, turns: list[dict]) -> list[int]:
    """Student turns whose words the comment quotes. The model often quotes the student ("You asked, 'How
    long has that been happening?'") but forgets to list the turn; a real quote is evidence enough."""
    quotes = [_norm(q) for q in re.findall(r"['\"‘“]([^'\"‘’“”]{8,})['\"’”]", comment)]
    return [t["turn"] for t in turns if t["speaker"] == "student"
            and any(q and q in _norm(t["text"]) for q in quotes)]


# Hedged or unclear wording in a patient answer. A "never came up" for "Clarified vague answers" is only
# accepted when no patient turn contains any of these.
VAGUE = re.compile(
    r"\b(kind of|kinda|sort of|sorta|a bit|a little|comes? and goes?|on and off|off and on|here and there|"
    r"now and then|nothing special|nothing much|not really|i guess|i suppose|not sure|hard to say|"
    r"something like that|i don'?t know)\b", re.IGNORECASE)


def _vague_patient_turn(turns: list[dict]) -> tuple[int, str] | None:
    """(turn, the vague words) for the first patient answer with hedged wording, if any."""
    for t in turns:
        m = VAGUE.search(t["text"].replace("’", "'")) if t["speaker"] == "patient" else None
        if m:
            return t["turn"], m.group(0)
    return None


def _validate(raw: dict, turns: list[dict]) -> dict:
    """Apply the rules: a "yes" (once) or a "no" (throughout) needs a student turn as evidence."""
    student = {t["turn"] for t in turns if t["speaker"] == "student"}
    rated = {}
    for item_id, _, _, rule, _, na_allowed in ITEMS:
        r = raw.get(item_id) or {}
        rating = r.get("rating") if r.get("rating") in RATINGS else "no"
        evidence = [n for n in dict.fromkeys(r.get("evidence_turns", [])) if n in student]
        comment = _sentence(r.get("comment", ""))
        if not evidence and rating in ("yes", "no"):
            evidence = _quoted_turns(comment, turns)
        if rating == "n_a" and na_allowed:  # "it never came up": a pass (green), unless code sees otherwise
            vague = _vague_patient_turn(turns) if item_id == "clarifies" else None
            if vague is None:
                rated[item_id] = {"rating": "yes", "evidence_turns": [], "comment": NOT_APPLICABLE[item_id]}
                continue
            turn, phrase = vague  # the model missed it: a vague answer was there and wasn't followed up
            rated[item_id] = {"rating": "no", "evidence_turns": [], "comment": (
                f"The patient gave a vague answer you didn't follow up (turn {turn}: '{phrase}'). "
                "Ask what they mean.")}
            continue
        if rating == "n_a":  # n/a isn't an option here: fall back to the rule's default
            rating = "no" if rule == "once" else "yes"
        if rule == "once" and rating == "yes" and not evidence:
            rating, comment = "no", "No clear example of this was found in your questions."
        if rule == "throughout" and rating == "no" and not evidence:
            rating, comment = "yes", "No example of this was found in your questions."
        if not comment:  # the model sometimes leaves a "yes" on a throughout point without a comment
            comment = "No problems found in your questions." if rating == "yes" else ""
        cited = (rule == "once" and rating == "yes") or (rule == "throughout" and rating == "no")
        rated[item_id] = {"rating": rating, "evidence_turns": evidence if cited else [], "comment": comment}
    return rated


def section_counts(checklist: list[dict]) -> dict:
    """Per section: how many points were "yes" out of those that applied (n/a left out)."""
    counts = {}
    for group in GROUPS:
        applied = [c for c in checklist if c["group"] == group and c["rating"] != "n_a"]
        counts[group] = {"yes": sum(c["rating"] == "yes" for c in applied), "applicable": len(applied)}
    return counts


def _same_answer(rating: str, evidence: list[int], comment: str) -> dict:
    return {"items": {item_id: {"rating": rating, "evidence_turns": evidence, "comment": comment}
                      for item_id, *_ in ITEMS}}


def ask_checklist(client: OpenAIClient | None, model: str | None, history: list[dict],
                  fixed: bool = False) -> tuple[dict, float]:
    """The slow part: the one LLM call. Needs only the conversation, so the server can start it while the
    fact check is still running. Returns (raw answer, cost). fixed=True: placeholder answer, no call."""
    turns = to_turns(history)
    first_student = next((t["turn"] for t in turns if t["speaker"] == "student"), None)
    if first_student is None:
        return _same_answer("n_a", [], "There were no student turns to judge."), 0.0
    if fixed:  # --fixed-feedback: every point "yes", citing the first student turn, no LLM call
        return _same_answer("yes", [first_student], "Fixed feedback (--fixed-feedback): no LLM was called."), 0.0
    items = "\n".join(f"- {item_id} [{rule.upper()}]: {yes_means}" for item_id, _, _, rule, yes_means, _ in ITEMS)
    messages = [
        {"role": "system", "content": PROMPT.format(items=items)},
        {"role": "user", "content": f"TRANSCRIPT\n{numbered_transcript(turns)}"},
    ]
    raw, usage = client.chat_json(model, messages, "communication_checklist", SCHEMA, temperature=0)
    return raw, chat_cost(model, usage)


def _contains(text: str, term: str) -> bool:
    """Whole-word containment, ignoring case and punctuation."""
    return bool(_norm(term)) and f" {_norm(term)} " in f" {_norm(text)} "


# Right after a term, these words start an explanation ("any dysphagia, I mean trouble swallowing?").
_EXPLAINS = re.compile(r"^\W{0,3}(i mean|which means|meaning|that is|that's|in other words|i\.e\.|as in|"
                       r"so basically|basically|by that i mean|\()", re.IGNORECASE)


def _explained_in_turn(text: str, term: str) -> bool:
    m = re.search(re.escape(term), text, re.IGNORECASE)
    return bool(m and _EXPLAINS.search(text[m.end():]))


def _jargon(turns: list[dict], model_terms: list, names: str) -> tuple[list[str], list[int], list[str]]:
    """(unexplained jargon, the student turns with it, jargon the student explained).

    Code finds the terms (vip/jargon.py). The model's jargon_terms add two things: terms code doesn't know,
    which count only if they really are in that student turn and look medical (so "pastilles" or "vitamins"
    never count), and whether the student explained a term. Diagnosis names are never jargon: naming the
    diagnosis to the patient is fine ("I think this is angina"), using medical terms to ask or explain is not."""
    student = {t["turn"]: t["text"] for t in turns if t["speaker"] == "student"}
    following = dict(zip(sorted(student), sorted(student)[1:]))  # each student turn -> the student's next one

    def explained_by(turn: int, plain: str) -> bool:
        """The explanation must really be in that student turn or their next one, and be plain itself."""
        nearby = student[turn] + " " + student.get(following.get(turn), "")
        return len(_norm(plain)) >= 4 and _contains(nearby, plain) and not find_jargon(plain)

    said = [(m.get("turn"), str(m.get("term", "")).strip(), str(m.get("plain_words", "")).strip())
            for m in model_terms if isinstance(m, dict)]
    said = [(turn, term, explained_by(turn, plain)) for turn, term, plain in said
            if turn in student and _contains(student[turn], term)]
    unexplained, cited, explained = [], [], []
    for turn, text in student.items():
        found = find_jargon(text)
        found += [term.lower() for t, term, _ in said
                  if t == turn and looks_medical(term) and not any(_contains(term, f) for f in found)]
        for term in dict.fromkeys(found):
            if names and _contains(names, term):
                continue
            if _explained_in_turn(text, term) or any(
                    t == turn and expl and (_contains(m, term) or _contains(term, m)) for t, m, expl in said):
                explained.append(term)
            else:
                unexplained.append(term)
                cited.append(turn)
    return sorted(set(unexplained)), sorted(set(cited)), sorted(set(explained) - set(unexplained))


def score_checklist(history: list[dict], raw: dict, cost: float = 0.0, fixed: bool = False,
                    diagnosis_names: list[str | None] | None = None) -> dict:
    """The fast part, all code: apply the rules and the jargon list, count the yes answers.
    diagnosis_names: the case diagnosis and what the student told the patient; their words aren't jargon."""
    turns = to_turns(history)
    has_student = any(t["speaker"] == "student" for t in turns)
    if has_student:
        rated = _validate(raw.get("items", {}), turns)
    else:
        rated = {item_id: {"rating": "n_a", "evidence_turns": [], "comment": "There were no student turns to judge."}
                 for item_id, *_ in ITEMS}
    names = " ".join(n for n in (diagnosis_names or []) if n).lower()
    jargon, cited, explained = _jargon(turns, raw.get("jargon_terms") or [], names)
    plain = rated["plain_language"]
    if jargon:  # code decides point 7: unexplained jargon outside a diagnosis name is a "no"
        rated["plain_language"] = {"rating": "no", "evidence_turns": cited,
                                   "comment": f"You used medical terms without explaining them: {', '.join(jargon)}."}
    elif plain["rating"] == "no" or (plain["rating"] == "yes" and explained):
        # the model's "no" named no real medical term (e.g. "pastilles", or the diagnosis's own name): overruled
        rated["plain_language"] = {"rating": "yes", "evidence_turns": [], "comment": (
            f"You used plain language and explained the medical terms you used ({', '.join(explained)})."
            if explained else "You used plain language.")}

    checklist = [{"id": item_id, "label": label, "group": group, "rule": rule, **rated[item_id]}
                 for item_id, group, label, rule, _, _ in ITEMS]
    sections = section_counts(checklist)
    result = {
        "turns": turns,
        "checklist": checklist,
        "sections": sections,
        "total": {"yes": sum(s["yes"] for s in sections.values()),
                  "applicable": sum(s["applicable"] for s in sections.values())},
        "group_labels": GROUPS,
        "jargon_used": jargon,
        "cost_usd": cost,
    }
    if fixed:
        result["fixed"] = True
    return result


def evaluate_session(client: OpenAIClient | None, model: str | None, history: list[dict],
                     fixed: bool = False, diagnosis_names: list[str | None] | None = None) -> dict:
    """The communication checklist for one consultation (vip history format), in one go.

    fixed=True skips the LLM call (no client needed). Returns
    {"turns", "checklist", "sections", "total", "group_labels", "jargon_used", "cost_usd", "fixed"?}.
    """
    raw, cost = ask_checklist(client, model, history, fixed)
    return score_checklist(history, raw, cost, fixed, diagnosis_names)
