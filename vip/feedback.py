"""After the talk: which facts the student really uncovered (with evidence), plus written feedback."""
from __future__ import annotations

import difflib
import re
from collections import Counter

from .cases import CATEGORIES
from .config import chat_cost
from .openai_api import OpenAIClient

_STR = {"type": "string"}
_LIST = {"type": "array", "items": {"type": "string"}}
HISTORY_KEYS = ["presenting_complaint", "history_of_presenting_complaint", "past_medical_history", "medication",
                "allergies", "family_history", "social_history", "ideas_concerns_expectations"]
STATUSES = ["covered", "partial", "not_covered"]
SCORE = {"covered": 1.0, "partial": 0.5, "not_covered": 0.0}

FEEDBACK_SCHEMA = {
    "type": "object",
    "properties": {
        "history": {
            "type": "object", "properties": {k: _STR for k in HISTORY_KEYS},
            "required": HISTORY_KEYS, "additionalProperties": False,
        },
        "likely_diagnoses_from_history": _LIST,
        "strengths": _LIST,
        "improvements": _LIST,
        "communication": {
            "type": "object",
            "properties": {"open_questions": _STR, "empathy": _STR, "jargon_used": _LIST, "structure": _STR},
            "required": ["open_questions", "empathy", "jargon_used", "structure"],
            "additionalProperties": False,
        },
        "overall": _STR,
    },
    "required": ["history", "likely_diagnoses_from_history", "strengths", "improvements", "communication", "overall"],
    "additionalProperties": False,
}

ASSESS_SCHEMA = {
    "type": "object",
    "properties": {"facts": {"type": "array", "items": {
        "type": "object",
        "properties": {"id": _STR, "details": {"type": "array", "items": {
            "type": "object",
            "properties": {"detail": _STR, "said": {"type": "boolean"}, "evidence": _STR},
            "required": ["detail", "said", "evidence"], "additionalProperties": False,
        }}},
        "required": ["id", "details"], "additionalProperties": False,
    }}},
    "required": ["facts"], "additionalProperties": False,
}


def transcript_text(history: list[dict]) -> str:
    return "\n".join(f"{'Student' if t['role'] == 'doctor' else 'Patient'}: {t['text']}" for t in history)


# ------------------------------------------------------- fact assessment --
def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower().replace("’", "'")).strip()


# Words whose change flips the meaning: negations ("don't" becomes "don t"), numbers and time units.
_CRITICAL = set("""no not never nothing none nor without t n zero one two three four five six seven eight nine ten
eleven twelve fifteen twenty thirty forty fifty hundred half once twice couple few several
second seconds minute minutes hour hours day days week weeks month months year years""".split())
_STOP = set("""the a an and or but you your have has had do does did are is was were any how what when where
which who why with about been this that there their them they from into some just like really also""".split())


def _critical(words: list[str]) -> Counter:
    return Counter(w for w in words if w in _CRITICAL or w.isdigit())


def _close_match(q: list[str], line: list[str]) -> bool:
    """Nearly verbatim: at least 80% of the quote's words, in order, close together, with exactly the
    same negations, numbers and time units ("three weeks" never matches "three days")."""
    blocks = [b for b in difflib.SequenceMatcher(None, q, line, autojunk=False).get_matching_blocks() if b.size]
    if not blocks:
        return False
    start, end = blocks[0].b, blocks[-1].b + blocks[-1].size
    matched = sum(b.size for b in blocks)
    return (matched >= 0.8 * len(q) and end - start <= len(q) + 3
            and _critical(q) == _critical(line[start:end]))


def quote_found(quote: str, patient_lines: list[str]) -> bool:
    """Is the quote (nearly) verbatim in one of the patient's lines? Guards against invented evidence."""
    q = _norm(quote).split()
    if not q:
        return False
    for line in (_norm(text).split() for text in patient_lines):
        if f" {' '.join(q)} " in f" {' '.join(line)} ":  # exact, whole words ("no" must not match "know")
            return True
        if len(q) >= 4 and _close_match(q, line):
            return True
    return False


def _topic_words(text: str) -> set[str]:
    return {w[:5] for w in _norm(text).split() if len(w) >= 4 and w not in _STOP}


def evidence_ok(quote: str, detail: str, history: list[dict]) -> bool:
    """Check a quote for one detail. A short answer ("Yes", "No, never") only counts if it is how the
    patient answered a question about that same topic; anything longer must be (nearly) verbatim."""
    q = _norm(quote).split()
    if not q:
        return False
    if len(q) > 2:
        return quote_found(quote, [t["text"] for t in history if t["role"] == "patient"])
    for i, turn in enumerate(history):
        if turn["role"] != "patient" or _norm(turn["text"]).split()[: len(q)] != q:
            continue
        question = next((h["text"] for h in reversed(history[:i]) if h["role"] == "doctor"), "")
        if _topic_words(question) & _topic_words(detail):
            return True
    return False


def assess_coverage(client: OpenAIClient, model: str, case: dict, history: list[dict]) -> tuple[dict, float]:
    """Decide, detail by detail, which facts really came out. Returns (assessment, cost).

    The model splits each fact into its details and says for each whether the patient said it, with a
    quote. The code then checks every quote against what the patient actually said (a detail whose quote
    is not found counts as not said) and sets the status: all details said -> covered, some -> partial,
    none -> not covered. assessment = {fact_id: {status, evidence, missing, details, unverified}}.
    """
    facts = "\n".join(f"- {f['id']}: {f['clinical']}" for f in case["facts"])
    messages = [
        {"role": "system", "content": (
            "You check which facts of a simulated-patient case a medical student actually uncovered. For EVERY "
            "fact: split it into its separate details (each distinct piece of information; 'Non-smoker, drinks "
            "1-2 drinks a week' has two: 'non-smoker' and 'drinks 1-2 drinks a week'). For EACH detail set said "
            "= true only if the patient's own words state that detail, or the patient clearly confirms the "
            "student's question about that exact detail. Be strict: a vague mention ('really bad headaches') "
            "does not state a specific detail ('lasting 4-6 hours'), and an answer on one topic does not cover "
            "another ('no major illnesses' says nothing about vision). 'evidence' = the patient's exact words "
            "for that detail, copied from the transcript; empty if not said. Every fact needs at least one "
            "detail.")},
        {"role": "user", "content": f"FACTS:\n{facts}\n\nTRANSCRIPT:\n{transcript_text(history)}"},
    ]
    result, usage = client.chat_json(model, messages, "coverage_assessment", ASSESS_SCHEMA, temperature=0)
    known = {f["id"] for f in case["facts"]}
    assessment = {i: {"status": "not_covered", "evidence": "", "missing": "", "details": [], "unverified": False}
                  for i in known}
    for item in result["facts"]:
        if item["id"] not in known or not item["details"]:
            continue
        details, unverified = [], False
        for d in item["details"]:
            said = bool(d["said"])
            if said and not evidence_ok(d["evidence"], d["detail"], history):
                said, unverified = False, True  # the quoted words are not in the transcript (or off-topic)
            details.append({"detail": d["detail"].strip(), "said": said, "evidence": d["evidence"].strip() if said else ""})
        n_said = sum(d["said"] for d in details)
        if assessment[item["id"]]["details"] and n_said <= sum(x["said"] for x in assessment[item["id"]]["details"]):
            continue  # the same fact listed twice: keep the better-supported entry
        status = "covered" if n_said == len(details) else "partial" if n_said else "not_covered"
        assessment[item["id"]] = {
            "status": status,
            "evidence": " … ".join(dict.fromkeys(d["evidence"] for d in details if d["said"])),
            "missing": ", ".join(d["detail"] for d in details if not d["said"]) if status == "partial" else "",
            "details": details, "unverified": unverified,
        }
    return assessment, chat_cost(model, usage)


def assessment_from_revealed(case: dict, revealed: list[str]) -> dict:
    """Fallback without an API key: the patient's own (strict) live tracking."""
    revealed = set(revealed)
    return {f["id"]: {"status": "covered" if f["id"] in revealed else "not_covered", "evidence": "", "missing": ""}
            for f in case["facts"]}


def _credit(a: dict) -> float:
    """Share of a fact that came out: by details when known (1 of 4 negatives = 0.25), else by status."""
    details = a.get("details") or []
    if a.get("status") == "partial" and details:
        return sum(d["said"] for d in details) / len(details)
    return SCORE[a.get("status", "not_covered")]


def coverage(case: dict, assessment: dict | list) -> dict:
    """Summarise an assessment (or a plain list of revealed ids). Partly covered facts get partial credit."""
    if isinstance(assessment, list):
        assessment = assessment_from_revealed(case, assessment)
    facts = case["facts"]
    status = {f["id"]: assessment.get(f["id"], {"status": "not_covered"})["status"] for f in facts}
    credit = {f["id"]: _credit(assessment.get(f["id"], {})) for f in facts}
    key = [f for f in facts if f.get("importance") == "key"]
    categories = []
    for category in CATEGORIES:
        in_cat = [f for f in facts if f["category"] == category]
        if not in_cat:
            continue
        entry = {"category": category, "found": [], "partial": [], "missed": []}
        for f in in_cat:
            a = assessment.get(f["id"], {})
            item = {"id": f["id"], "clinical": f["clinical"], "key": f.get("importance") == "key",
                    "evidence": a.get("evidence", ""), "missing": a.get("missing", ""),
                    "details": a.get("details", []), "unverified": a.get("unverified", False)}
            entry[{"covered": "found", "partial": "partial"}.get(status[f["id"]], "missed")].append(item)
        categories.append(entry)
    pct = lambda fs: round(100 * sum(credit[f["id"]] for f in fs) / len(fs)) if fs else None  # noqa: E731
    return {
        "percent": pct(facts),
        "key_percent": pct(key),
        "counts": {s: sum(v == s for v in status.values()) for s in STATUSES},
        "missed_key": [f["clinical"] for f in key if status[f["id"]] == "not_covered"],
        "partial_key": [{"clinical": f["clinical"], "missing": assessment[f["id"]].get("missing", "")}
                        for f in key if status[f["id"]] == "partial"],
        "categories": categories,
    }


# -------------------------------------------------------- written feedback --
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
                      "feedback and the history must agree with it: never say the student found or asked about "
                      "something marked NOT uncovered.") if assessment else ""
    messages = [
        {"role": "system", "content": (
            "You are an experienced clinical teacher. A medical student just practised taking a history from a "
            "simulated patient. Give specific, kind, honest feedback. Quote the student's own words as examples. "
            "The 'history' fields must contain ONLY what the patient actually said in the transcript, written as a "
            "doctor would document it; write 'Not asked' where nothing came up." + checklist_rule)},
        {"role": "user", "content": (
            f"Case answer key (the student never saw this):\nDiagnosis: {case.get('diagnosis', 'not given')}\n"
            f"Facts:\n{facts}\n\nTranscript:\n{transcript_text(history)}")},
    ]
    result, usage = client.chat_json(model, messages, "history_feedback", FEEDBACK_SCHEMA, temperature=0.3)
    return {"feedback": result, "cost_usd": chat_cost(model, usage)}
