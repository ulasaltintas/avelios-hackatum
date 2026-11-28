"""After the talk: which facts the student really uncovered, checked against the transcript.

Moved from vip/feedback.py; the written feedback is in feedback/written.py."""
from __future__ import annotations

import difflib
import re
from collections import Counter

from vip.cases import CATEGORIES
from vip.config import chat_cost
from vip.openai_api import OpenAIClient

from .history import transcript_text

_STR = {"type": "string"}
_LIST = {"type": "array", "items": {"type": "string"}}
STATUSES = ["covered", "partial", "not_covered"]
SCORE = {"covered": 1.0, "partial": 0.5, "not_covered": 0.0}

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


# ------------------------------------------------------- fact assessment --
def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower().replace("’", "'")).strip()


# Words whose change flips the meaning: negations ("don't" becomes "don t"), numbers and time units.
_CRITICAL = set("""no not never nothing none nor without t n zero one two three four five six seven eight nine ten
eleven twelve fifteen twenty thirty forty fifty hundred half once twice couple few several
second seconds minute minutes hour hours day days week weeks month months year years""".split())
_STOP = set("""the a an and or but you your have has had do does did are is was were any how what when where
which who why with about been this that there their them they from into some just like really also""".split())


_QUANTITY = _CRITICAL - set("no not never nothing none nor without t n".split())  # numbers and time units


def _has_quantity(text: str) -> bool:
    return any(w.isdigit() or w in _QUANTITY for w in _norm(text).split())


def _critical(words: list[str]) -> Counter:
    return Counter(w for w in words if w in _CRITICAL or w.isdigit())


def _close_match(q: list[str], line: list[str]) -> bool:
    """Nearly verbatim: at least 80% of the quote's words, in order, close together, with exactly the
    same negations, numbers and time units ("three weeks" never matches "three days")."""
    blocks = [b for b in difflib.SequenceMatcher(None, q, line, autojunk=False).get_matching_blocks() if b.size]
    # every run of neighbouring matches: a stray word matched far away ("she becomes pale ... and has episodes
    # where she gets a bit blue" for "she has episodes where she gets a bit blue") must not spoil a close match
    for i in range(len(blocks)):
        for j in range(i, len(blocks)):
            start, end = blocks[i].b, blocks[j].b + blocks[j].size
            if end - start > len(q) + 3:
                break
            if (sum(b.size for b in blocks[i:j + 1]) >= 0.8 * len(q)
                    and _critical(q) == _critical(line[start:end])):
                return True
    return False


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


def key_facts(case: dict) -> list[dict]:
    """The facts the student is evaluated on: the key facts, or every fact if a case has none marked."""
    return [f for f in case["facts"] if f.get("importance") == "key"] or case["facts"]


def _fact_line(f: dict) -> str:
    """A fact for the check, with the patient's answer from the case: many labels are only a topic ("onset of
    discomfort", "severity of discomfort"), and without the answer ("a couple of hours", "seven out of ten")
    the model can't tell which details count."""
    lay = (f.get("lay") or "").strip()
    return f"- {f['id']}: {f['clinical']}" + (f' (meaning: "{lay}")' if lay else "")


def assess_coverage(client: OpenAIClient, model: str, case: dict, history: list[dict],
                    only_key: bool = False) -> tuple[dict, float]:
    """Decide, detail by detail, which facts really came out. Returns (assessment, cost).

    only_key=True checks only the key facts (what the results screen shows): about 4 instead of about 28
    facts, so the model writes far less and the check takes a few seconds instead of 20-45. The assessment
    then only has the key facts; combine it with assessment_from_revealed() for the rest.

    The model splits each fact into its details and says for each whether the patient said it, with a
    quote. The code then checks every quote against what the patient actually said (a detail whose quote
    is not found counts as not said) and sets the status: all details said -> covered, some -> partial,
    none -> not covered. assessment = {fact_id: {status, evidence, missing, details, unverified}}.
    """
    checked = key_facts(case) if only_key else case["facts"]
    facts = "\n".join(_fact_line(f) for f in checked)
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
            "detail. A fact may show its meaning (how the case words it): use it only to know which details "
            "count. The patient may say it differently, and the evidence must be copied word for word from the "
            "PATIENT's lines in the transcript, never from the meaning.")},
        {"role": "user", "content": f"FACTS:\n{facts}\n\nTRANSCRIPT:\n{transcript_text(history)}"},
    ]
    result, usage = client.chat_json(model, messages, "coverage_assessment", ASSESS_SCHEMA, temperature=0)
    known = {f["id"] for f in checked}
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
            elif said and _has_quantity(d["detail"]) and not _has_quantity(d["evidence"]):
                said, unverified = False, True  # "started three days ago" is not shown by "I've had some cough"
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


def key_points(case: dict, status: dict, assessment: dict) -> list[dict]:
    """The case's key facts as a short summarised list (case["key_points"], from scripts/mark_key_facts.py):
    each point groups related key facts. Without saved points, every key fact is its own point.
    A point is covered when all its facts are, partial when some are, not_covered when none are."""
    by_id = {f["id"]: f for f in case["facts"]}
    key_ids = [f["id"] for f in case["facts"] if f.get("importance") == "key"]
    points = [{"label": p["label"], "fact_ids": [i for i in p["fact_ids"] if i in key_ids]}
              for p in case.get("key_points") or []]
    grouped = {i for p in points for i in p["fact_ids"]}
    shown = lambda i: by_id[i].get("key_label") or by_id[i]["clinical"]  # noqa: E731 - the finding, from the answer
    points += [{"label": shown(i), "fact_ids": [i]} for i in key_ids if i not in grouped]
    out = []
    for p in points:
        if not p["fact_ids"]:
            continue
        states = [status.get(i, "not_covered") for i in p["fact_ids"]]
        point_status = ("covered" if all(s == "covered" for s in states)
                        else "not_covered" if all(s == "not_covered" for s in states) else "partial")
        out.append({
            "label": p["label"], "status": point_status, "fact_ids": p["fact_ids"],
            "found": sum(s == "covered" for s in states), "total": len(states),
            # each fact of the point with its own status, so a "partly" explains itself on the results screen
            "facts": [{"clinical": shown(i), "status": s, "evidence": assessment.get(i, {}).get("evidence", "")}
                      for i, s in zip(p["fact_ids"], states)],
            "evidence": [e for i in p["fact_ids"] if (e := assessment.get(i, {}).get("evidence"))],
            "missing": [shown(i) for i, s in zip(p["fact_ids"], states) if s != "covered"],
        })
    return out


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
        "key_points": key_points(case, status, assessment),
    }
