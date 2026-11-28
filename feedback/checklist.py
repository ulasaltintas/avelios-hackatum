"""Communication checklist (Calgary-Cambridge, adapted for voice/text) with scores computed in code.

See feedback/SCORING.md, sections 3-4. One LLM call answers narrow questions per checklist item
(done / partly / not_done / n_a, with the student turns as evidence) and judges each emotional moment.
Code then checks the evidence, adds the items it can judge itself, and computes one 1-5 score per group.
There is deliberately no overall score.
"""
from __future__ import annotations

from vip.config import chat_cost
from vip.jargon import find_jargon
from vip.openai_api import OpenAIClient

from .history import numbered_transcript, to_turns

GROUPS = {
    "opening": "Opening",
    "gathering_information": "Gathering information",
    "patient_perspective": "Patient perspective",
    "relationship": "Relationship",
    "structure_closing": "Structure and closing",
}
RATINGS = ["done", "partly", "not_done", "n_a"]
VALUE = {"done": 1.0, "partly": 0.5, "not_done": 0.0}  # n_a is left out of the scores

# (id, group, judged by, what "done" means). "llm+code": the LLM rates it, code may cap it.
ITEMS = [
    ("greets_patient", "opening", "llm", "Says hello or uses the patient's name near the start."),
    ("introduces_self_role", "opening", "llm",
     "Gives their name AND their role (e.g. 'I'm Peter, one of the medical students')."),
    ("identifies_problem_list", "opening", "llm",
     "Early on, asks whether anything else is bothering the patient before going into detail."),
    ("encourages_story", "gathering_information", "llm",
     "Opens with an open question and lets the patient answer before narrowing down."),
    ("open_to_closed", "gathering_information", "llm",
     "Each topic starts with an open question and then narrows; few leading or stacked questions."),
    ("listens_attentively", "gathering_information", "llm+code",
     "Builds on the patient's answers and does not re-ask questions that were already answered."),
    ("facilitates", "gathering_information", "llm", "Uses verbal encouragers such as 'go on' or 'tell me more'."),
    ("clarifies_statements", "gathering_information", "llm",
     "Follows up on vague answers (e.g. 'what do you mean by nothing special?')."),
    ("establishes_dates", "gathering_information", "llm",
     "Asks when the problem started and how it has changed over time."),
    ("understandable_language", "gathering_information", "llm+code",
     "Uses plain words: no medical jargon, or explains any term used."),
    ("explores_ideas_concerns", "patient_perspective", "code",
     "Finds out what the patient thinks is going on, what worries them and what they hope for."),
    ("encourages_emotions", "patient_perspective", "llm",
     "Invites the patient to say how they feel (e.g. 'how has this been for you?')."),
    ("responds_to_cues", "patient_perspective", "code", "Notices the patient's emotional cues and responds to them."),
    ("demonstrates_respect", "relationship", "llm",
     "Polite and takes the patient seriously, even when they downplay things."),
    ("non_judgemental", "relationship", "llm", "Neutral wording about smoking, alcohol, drugs and taking medicines."),
    ("empathises_supports", "relationship", "llm",
     "Names or validates a feeling at least once (e.g. 'that sounds worrying')."),
    ("summarises_inquiry", "structure_closing", "llm", "Recaps a topic back to the patient before moving on."),
    ("signposting", "structure_closing", "llm",
     "Announces topic changes (e.g. 'now I'd like to ask about your family')."),
    ("logical_sequence", "structure_closing", "llm",
     "Roughly: complaint, its history, past history, medication and allergies, family, social, "
     "the patient's ideas and concerns."),
    ("invites_additional_points", "structure_closing", "llm",
     "Near the end, asks if there is anything else the patient wants to mention."),
    ("closing_summary", "structure_closing", "llm", "Closes with a short recap of the main findings."),
    ("next_steps", "structure_closing", "llm", "Tells the patient what happens next (examination, tests, plan)."),
]
assert len(ITEMS) == 22 and all(group in GROUPS for _, group, _, _ in ITEMS)
LLM_ITEMS = [item for item in ITEMS if item[2] != "code"]
# Short names for the results screen.
LABELS = {
    "greets_patient": "Greeted the patient",
    "introduces_self_role": "Said who you are",
    "identifies_problem_list": "Asked what else is bothering them",
    "encourages_story": "Let them tell their story",
    "open_to_closed": "Open, then closed questions",
    "listens_attentively": "Listened and built on answers",
    "facilitates": "Encouraged them to go on",
    "clarifies_statements": "Clarified vague answers",
    "establishes_dates": "Established the timeline",
    "understandable_language": "Plain language, no jargon",
    "explores_ideas_concerns": "Explored their ideas and concerns",
    "encourages_emotions": "Invited them to share feelings",
    "responds_to_cues": "Responded to emotional cues",
    "demonstrates_respect": "Showed respect",
    "non_judgemental": "Stayed non-judgemental",
    "empathises_supports": "Showed empathy",
    "summarises_inquiry": "Summarised as you went",
    "signposting": "Signposted topic changes",
    "logical_sequence": "Logical order",
    "invites_additional_points": "Asked \"anything else?\"",
    "closing_summary": "Summarised at the end",
    "next_steps": "Explained next steps",
}
assert set(LABELS) == {item_id for item_id, *_ in ITEMS}

ICE_CATEGORY = "ideas, concerns, expectations"  # as in vip/cases.py CATEGORIES
CUES_DONE_SHARE = 0.75   # responds_to_cues is "done" from this share of handled cues
INTERRUPTIONS_CAP = 3    # this many cut-offs caps listens_attentively at "partly"

# Field order matters: the model writes the evidence first, then rates it, so a rating follows the evidence.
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
SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "object",
            "properties": {item_id: _RATED for item_id, *_ in LLM_ITEMS},
            "required": [item_id for item_id, *_ in LLM_ITEMS],
            "additionalProperties": False,
        },
        "emotion_moments": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "turn": {"type": "integer"},
                "handled": {"type": "boolean"},
                "cues": {"type": "array", "items": {"type": "string"}},
                "comment": {"type": "string"},
            },
            "required": ["turn", "handled", "cues", "comment"],
            "additionalProperties": False,
        }},
    },
    "required": ["items", "emotion_moments"],
    "additionalProperties": False,
}

PROMPT = """You are an experienced clinical examiner. A medical student practised taking a history from a
simulated patient. Rate the student's communication on the checklist below, using ONLY the transcript.

For each item, in this order:
- evidence_turns: FIRST list the numbers of the STUDENT turns that show the student doing it. If your
  comment refers to something the student said, that turn belongs here.
- rating: "done" (clearly done at least once), "partly" (attempted but incomplete, late or clumsy),
  "not_done" (the student had the chance and did not), or "n_a" (the situation never came up, e.g. there
  was no vague answer to clarify). "done" and "partly" need at least one evidence turn; with no evidence
  turn the rating must be "not_done" or "n_a".
- comment: one short sentence to the student ("you ..."), for EVERY item: quote their words for done and
  partly, say what was missing for not_done.

CHECKLIST
{items}

EMOTIONAL MOMENTS
Patient turns carry the patient's emotion in brackets. For EVERY patient turn whose emotion is not neutral
and that is followed by a student turn, add one emotion_moment:
- turn: that patient turn's number
- handled: true only if the student's next turn acknowledged or explored that feeling
- cues: the short phrases, copied exactly from that patient turn, that show the FEELING (e.g. "it's
  probably nothing", "I can't afford to..."), not the symptoms
- comment: one short sentence to the student
Use only the emotion labels shown; never assume feelings that are not labelled."""


def _sentence(text) -> str:
    """The model often starts comments with a lowercase "you" (copying the prompt)."""
    text = str(text or "").strip()
    return text[:1].upper() + text[1:]


def _validate_items(raw: dict, turns: list[dict]) -> dict:
    """A done/partly rating must cite a student turn; anything else is downgraded to not_done."""
    student = {t["turn"] for t in turns if t["speaker"] == "student"}
    rated = {}
    for item_id, *_ in LLM_ITEMS:
        r = raw.get(item_id) or {}
        rating = r.get("rating") if r.get("rating") in RATINGS else "not_done"
        evidence = [n for n in dict.fromkeys(r.get("evidence_turns", [])) if n in student]
        comment = _sentence(r.get("comment", ""))
        if rating in ("done", "partly") and not evidence:
            rating, comment = "not_done", f"(Not counted: no example from your questions.) {comment}".strip()
        rated[item_id] = {"rating": rating, "evidence_turns": evidence if rating in ("done", "partly") else [],
                          "comment": comment}
    return rated


def _validate_moments(raw: list[dict], turns: list[dict]) -> list[dict]:
    """Keep moments on a non-neutral patient turn (the patient's own tag) that a student turn followed.
    Cues must be words the patient really said. The kept cues are also written into the turns."""
    by_turn = {t["turn"]: t for t in turns}
    kept, seen = [], set()
    for m in raw:
        t = by_turn.get(m.get("turn"))
        if (t is None or t["speaker"] != "patient" or t["patient_emotion"] in (None, "neutral")
                or t["turn"] in seen
                or not any(u["speaker"] == "student" and u["turn"] > t["turn"] for u in turns)):
            continue
        said = t["text"].lower()
        cues = [c.strip() for c in m.get("cues", []) if c.strip() and c.strip().lower() in said]
        t["emotional_cue"] = cues
        kept.append({"turn": t["turn"], "patient_emotion": t["patient_emotion"], "handled": bool(m.get("handled")),
                     "cues": cues, "comment": _sentence(m.get("comment", ""))})
        seen.add(t["turn"])
    return sorted(kept, key=lambda m: m["turn"])


def _next_student_turn(turns: list[dict], after: int) -> int | None:
    return next((t["turn"] for t in turns if t["speaker"] == "student" and t["turn"] > after), None)


def _ice_item(coverage: dict | None) -> dict:
    """From the fact coverage: how many of the patient's ideas/concerns/expectations came out."""
    cat = next((c for c in (coverage or {}).get("categories", []) if c["category"] == ICE_CATEGORY), None)
    total = len(cat["found"]) + len(cat["partial"]) + len(cat["missed"]) if cat else 0
    if not total:
        return {"rating": "n_a", "evidence_turns": [], "comment": "This case has no ideas/concerns facts."}
    found, partial = len(cat["found"]), len(cat["partial"])
    rating = "done" if found == total else "partly" if found or partial else "not_done"
    extra = f" ({partial} partly)" if partial else ""
    return {"rating": rating, "evidence_turns": [],
            "comment": f"You uncovered {found} of {total} of the patient's ideas, concerns and expectations{extra}."}


def _cues_item(moments: list[dict], turns: list[dict]) -> dict:
    raised, handled = len(moments), [m for m in moments if m["handled"]]
    if not raised:
        return {"rating": "n_a", "evidence_turns": [], "comment": "The patient showed no emotional cues to respond to."}
    share = len(handled) / raised
    rating = "done" if share >= CUES_DONE_SHARE else "partly" if handled else "not_done"
    evidence = [n for n in (_next_student_turn(turns, m["turn"]) for m in handled) if n is not None]
    return {"rating": rating, "evidence_turns": evidence,
            "comment": f"You responded to {len(handled)} of {raised} emotional cues."}


def _cap(item: dict, reason: str) -> None:
    """Lower a "done" to "partly" and say why."""
    if item["rating"] == "done":
        item["rating"] = "partly"
    item["comment"] = f"{reason} {item['comment']}".strip()


def group_scores(checklist: list[dict]) -> dict:
    """1 + 4 x mean(item values) per group, n_a left out; None if every item of the group is n_a."""
    scores = {}
    for group in GROUPS:
        values = [VALUE[c["rating"]] for c in checklist if c["group"] == group and c["rating"] in VALUE]
        scores[group] = round(1 + 4 * sum(values) / len(values), 1) if values else None
    return scores


def _same_answer(rating: str, evidence: list[int], comment: str) -> dict:
    answer = {"rating": rating, "evidence_turns": evidence, "comment": comment}
    return {"items": {item_id: dict(answer) for item_id, *_ in LLM_ITEMS}, "emotion_moments": []}


def _student_jargon(turns: list[dict]) -> list[str]:
    return find_jargon(" ".join(t["text"] for t in turns if t["speaker"] == "student"))


def ask_checklist(client: OpenAIClient | None, model: str | None, history: list[dict],
                  fixed: bool = False) -> tuple[dict, float]:
    """The slow part: the one LLM call. Needs only the conversation, so the server can start it while the
    fact check is still running. Returns (raw answer, cost). fixed=True: placeholder answer, no call."""
    turns = to_turns(history)
    first_student = next((t["turn"] for t in turns if t["speaker"] == "student"), None)
    if first_student is None:
        return _same_answer("n_a", [], "There were no student turns to judge."), 0.0
    if fixed:  # --fixed-feedback: every item "partly", every emotional turn "not handled", no LLM call
        raw = _same_answer("partly", [first_student], "Fixed feedback (--fixed-feedback): no LLM was called.")
        raw["emotion_moments"] = [{"turn": t["turn"], "handled": False, "cues": [], "comment": "Fixed feedback."}
                                  for t in turns if t["speaker"] == "patient" and t["patient_emotion"] != "neutral"]
        return raw, 0.0
    items = "\n".join(f"- {item_id}: {done_means}" for item_id, _, _, done_means in LLM_ITEMS)
    messages = [
        {"role": "system", "content": PROMPT.format(items=items)},
        {"role": "user", "content": (f"Words from our jargon list that the student used: "
                                     f"{', '.join(_student_jargon(turns)) or 'none'}"
                                     f"\n\nTRANSCRIPT\n{numbered_transcript(turns)}")},
    ]
    raw, usage = client.chat_json(model, messages, "communication_checklist", SCHEMA, temperature=0)
    return raw, chat_cost(model, usage)


def score_checklist(history: list[dict], raw: dict, coverage: dict | None = None, cost: float = 0.0,
                    fixed: bool = False) -> dict:
    """The fast part, all code: check the evidence, add the code-judged items, compute the group scores.
    coverage is the fact-coverage summary from feedback.coverage(); it feeds explores_ideas_concerns."""
    turns = to_turns(history)
    jargon = _student_jargon(turns)
    rated = _validate_items(raw.get("items", {}), turns)
    moments = _validate_moments(raw.get("emotion_moments", []), turns)
    rated["explores_ideas_concerns"] = _ice_item(coverage)
    rated["responds_to_cues"] = _cues_item(moments, turns)
    if jargon:
        _cap(rated["understandable_language"], f"You used: {', '.join(jargon)}.")
    cut_offs = sum(t["interrupted_by_student"] for t in turns)
    if cut_offs >= INTERRUPTIONS_CAP:
        _cap(rated["listens_attentively"], f"You cut the patient off {cut_offs} times.")

    checklist = [{"id": item_id, "label": LABELS[item_id], "group": group, "method": method, **rated[item_id]}
                 for item_id, group, method, _ in ITEMS]
    result = {
        "turns": turns,
        "checklist": checklist,
        "scores": group_scores(checklist),
        "group_labels": GROUPS,
        "emotion_moments": moments,
        "cues": {"handled": sum(m["handled"] for m in moments), "raised": len(moments)},
        "jargon_used": jargon,
        "cost_usd": cost,
    }
    if fixed:
        result["fixed"] = True
    return result


def evaluate_session(client: OpenAIClient | None, model: str | None, history: list[dict],
                     coverage: dict | None = None, fixed: bool = False) -> dict:
    """The communication checklist for one consultation (vip history format), in one go.

    fixed=True skips the LLM call (no client needed). Returns
    {"turns", "checklist", "scores", "emotion_moments", "cues", "jargon_used", "cost_usd", "fixed"?}.
    """
    raw, cost = ask_checklist(client, model, history, fixed)
    return score_checklist(history, raw, coverage, cost, fixed)
