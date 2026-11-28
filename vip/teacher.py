"""Patient Constructor: a teacher describes a patient in their own words, the AI writes the case.

Flow: prompt -> draft (overview + automatic checks) -> optional "regenerate with changes" -> publish.
The teacher's text is the ground truth: every fact says whether it came from the teacher's description or
was added by the AI, every detail the teacher wrote is checked to be in the case, and facts the teacher says
the patient hides are marked hidden (the patient dodges them at first, see vip/prompts.py). Defaults for
everything the teacher left out come from scripts/fill_missing.py; contradictions are checked by
scripts/check_cases.py. Published cases go to cases/teacher/ and work like every other case.
One model call per draft (gpt-4o-mini, about $0.002-0.004).
"""
from __future__ import annotations

import json
import re
import sys
import uuid

from .cases import CATEGORIES, diagnosis_known, mentions_diagnosis, names_in_history
from .config import ROOT, chat_cost

TEACHER_DIR = ROOT / "cases" / "teacher"
AREAS = ["respiratory", "cardiovascular", "gastrointestinal", "musculoskeletal", "neurological", "genitourinary",
         "endocrine", "infection_ent", "mental_health", "other"]

_S = {"type": "string"}
SCHEMA = {
    "type": "object",
    "properties": {
        "patient": {"type": "object", "properties": {
            "name": {"type": "string", "description": "First and last name; the teacher's if given."},
            "age": {"type": "integer"}, "gender": {"type": "string", "enum": ["female", "male"]},
            "occupation": _S}, "required": ["name", "age", "gender", "occupation"], "additionalProperties": False},
        "diagnosis": {"type": "string", "description": "The teacher's diagnosis if given, else the most likely one."},
        "diagnosis_known": {"type": "boolean", "description": "true if the teacher says the patient has ALREADY been "
                            "diagnosed with it (\"diagnosed with\", \"known\", \"has\", \"history of\"); false if the "
                            "student has to find it"},
        "specialty": {"type": "string", "enum": AREAS},
        "personality": {"type": "string", "enum": ["anxious", "chatty", "downplayer", "matter_of_fact", "reserved",
                                                   "frustrated", "sceptical", "none"],
                        "description": "The personality the teacher describes, or none."},
        "facts": {"type": "array", "items": {"type": "object", "properties": {
            "id": {"type": "string", "description": "short snake_case id, unique"},
            "category": {"type": "string", "enum": CATEGORIES},
            "clinical": {"type": "string", "description": "short clinical wording"},
            "lay": {"type": "string", "description": "what the patient says, first person, everyday words, every "
                                                     "detail of the clinical wording including numbers"},
            "importance": {"type": "string", "enum": ["key", "supporting"]},
            "hidden": {"type": "boolean", "description": "true only if the teacher says the patient hides, denies, "
                                                         "is embarrassed about or won't admit it"},
            "from_teacher": {"type": "boolean", "description": "true if the teacher's description states it"}},
            "required": ["id", "category", "clinical", "lay", "importance", "hidden", "from_teacher"],
            "additionalProperties": False}},
        "teacher_details": {"type": "array", "description": "Every separate detail in the teacher's description, "
                            "copied word for word, with the ids of the facts that contain it.",
                            "items": {"type": "object", "properties": {
                                "detail": _S, "fact_ids": {"type": "array", "items": _S}},
                                "required": ["detail", "fact_ids"], "additionalProperties": False}},
        "diagnosis_fit": {"type": "object", "properties": {
            "ok": {"type": "boolean"}, "note": {"type": "string", "description": "empty if ok, else why not"}},
            "required": ["ok", "note"], "additionalProperties": False},
        "realism": {"type": "object", "properties": {
            "ok": {"type": "boolean"}, "note": {"type": "string", "description": "empty if ok, else why not"}},
            "required": ["ok", "note"], "additionalProperties": False},
    },
    "required": ["patient", "diagnosis", "diagnosis_known", "specialty", "personality", "facts", "teacher_details",
                 "diagnosis_fit", "realism"],
    "additionalProperties": False,
}

INSTRUCTIONS = """You turn a medical teacher's short description of a patient into a complete case for students
practising history-taking with a virtual patient.

- The teacher's description is the ground truth. Keep EVERY detail exactly (numbers, timings, people, habits).
  Never contradict it, never leave a detail out. Mark those facts from_teacher: true.
- SETTING: an ordinary consultation at a GP practice or outpatient clinic; the patient came in themselves
  and can sit and talk calmly. Unless the teacher says otherwise (e.g. "in the emergency department").
- Fill in what the teacher did NOT specify with ordinary, lifelike values that match the description and the
  setting, never the most dramatic textbook version: symptoms over days to weeks, or since this morning but
  eased; pain that comes and goes with clear triggers; moderate severity (usually 4-7/10). A severe ongoing
  emergency (crushing pain that began an hour ago) does not fit a clinic visit. Details the teacher DID give
  always win, even if dramatic.
- Facts must not contradict each other (no "comes and goes" next to "constant", no symptom both present and
  denied), and added details must point to the same diagnosis, not to a different one.
- Add what a complete history needs and the teacher did not give, consistent with the diagnosis and the
  description: the main symptom in detail (onset, site, character, radiation, timing, what makes it better or
  worse, severity), 2-4 relevant negatives, past medical history, medication, allergies, family history, social
  history (smoking, alcohol, work, home), and the patient's ideas, concerns and expectations. Mark those
  from_teacher: false. Aim for 20-28 facts in total. Typical, textbook-consistent, no red herrings unless asked.
- One piece of information per fact. clinical: short clinical wording. lay: first person, everyday words, no
  jargon, containing every detail of the clinical wording.
- importance: 'key' for the 6-10 facts most useful for reaching the diagnosis, else 'supporting'.
- hidden: true only for things the teacher says the patient hides, denies, downplays or is embarrassed about.
- DIAGNOSIS MODE: follow the MODE line at the end of the teacher's request exactly.
- If the patient is under 16, still write the facts in the first person; a parent will speak for them.
- teacher_details: split the teacher's description into its separate details, each copied word for word,
  with the ids of the facts that contain it.
- diagnosis_fit: ok false if the description doesn't fit the diagnosis (say why in note), else true.
- realism: ok false if this patient would not realistically be having a calm conversation in this setting
  (e.g. an ongoing emergency in a clinic), or the timeline or severity is implausible; say why in note.
"""


MODE_HIDDEN = """MODE: HIDDEN DIAGNOSIS. The student must find the diagnosis; the patient doesn't know it. Even if
the teacher writes "diagnosed with X", NO fact may name the diagnosis or speak as if the patient has it (no "I have
diabetes", no "my diabetes"). Describe only what the patient feels and notices, their other illnesses, medicines
and life. Set diagnosis_known false."""
MODE_KNOWN = """MODE: KNOWN CONDITION GOT WORSE. The patient already knows they have the condition (a doctor told them
before) and came because it got worse or something new happened. Set diagnosis_known true. Add ONE past medical
history fact naming the condition in everyday words, with how long they've had it ("I have type 2 diabetes,
for about three years"), and its usual treatment as a medication fact unless the teacher gives the treatment or
says diet-controlled. The presenting complaint describes what is worse or new, WITHOUT naming the condition. Name
the condition ONLY in that past medical history fact and the medication fact: never in the presenting
complaint, the opening, the negatives or the patient's concerns."""


def _fill_and_check(case: dict) -> list[str]:
    """Defaults for what's missing (fill_missing.py) and contradictions (check_cases.py): returns problems."""
    scripts = str(ROOT / "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    from check_cases import problems  # noqa: PLC0415
    from fill_missing import fill_case  # noqa: PLC0415
    fill_case(case, {})
    return problems(case)


_STOP = set("""a an the and or of to in on at for with without is are was were be been has have had i my me it its
this that these those he she his her him they their patient patients about very really just also some any no not""".split())
_NUMBER_WORDS = re.compile(r"\b(\d+(?:\.\d+)?|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
                           r"twenty|thirty|forty|fifty|hundred|half|pack|packs)\b", re.I)


def _stems(text: str) -> set[str]:
    return {w[:5] for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in _STOP and len(w) > 1}


def from_teacher(fact: dict, prompt: str) -> bool:
    """Is this fact what the teacher wrote? Most of its clinical words must be in the teacher's text, and its
    lay wording must add no numbers or amounts the teacher didn't give ("about a pack a day")."""
    words = _stems(fact["clinical"])
    said = _stems(prompt)
    if not words or len(words & said) / len(words) < 0.75:
        return False
    return _numbers(fact["lay"]) <= _numbers(prompt)


_WORD_NUMBERS = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7",
                 "eight": "8", "nine": "9", "ten": "10", "eleven": "11", "twelve": "12", "twenty": "20",
                 "thirty": "30", "forty": "40", "fifty": "50", "hundred": "100", "pack": "pack", "packs": "pack",
                 "half": "half"}


def _numbers(text: str) -> set[str]:
    """Numbers and amounts in a text, written either way ("twenty" = "20")."""
    return {_WORD_NUMBERS.get(m.lower(), m.lower()) for m in _NUMBER_WORDS.findall(text)}


def _norm(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


_PERSONALITY_WORDS = re.compile(r"\b(anxious|nervous|worried|chatty|talkative|downplay\w*|matter[- ]of[- ]fact|reserved|"
                                r"quiet|shy|frustrated|angry|irritable|sceptical|skeptical|doubt\w*|personality)\b", re.I)


def _in_profile(detail: str, case: dict) -> bool:
    """A detail that lives in the profile, not in a fact: personality, name, age, sex, job or the diagnosis."""
    p, text = case["patient"], detail.lower()
    if _PERSONALITY_WORDS.search(text) or mentions_diagnosis(text, case.get("diagnosis") or "") \
            or re.search(r"\bdiagnos(is|ed)\b", text):
        return True
    profile = {str(p.get("age", "")), str(p.get("gender", "")), *(_norm(str(p.get("occupation") or "")).split()),
               *(_norm(str(p.get("name") or "")).split()), "year", "old", "male", "female", "man", "woman"}
    words = [w for w in _norm(text).split() if w not in _STOP]
    return bool(words) and all(w in profile or w.rstrip("s") in profile for w in words)


def checks(case: dict, prompt: str, details: list[dict], fit: dict, issues: list[str],
           realism: dict | None = None) -> list[dict]:
    """What the teacher sees before publishing: {"ok": bool, "text": str} per check."""
    ids = {f["id"] for f in case["facts"]}
    out, missing = [], []
    for d in details:
        if _norm(d["detail"]) and _norm(d["detail"]) in _norm(prompt) and not (set(d["fact_ids"]) & ids) \
                and not _in_profile(d["detail"], case):
            missing.append(d["detail"])
    out.append({"ok": not missing, "text": "Every detail you wrote is in the case." if not missing else
                "Not found in the case: " + "; ".join(missing)})
    out.append({"ok": bool(fit.get("ok")), "text": "The history fits the diagnosis." if fit.get("ok") else
                f"The history may not fit the diagnosis: {fit.get('note') or 'please check'}"})
    realism = realism or {"ok": True}
    out.append({"ok": bool(realism.get("ok")), "text": "Realistic for a clinic visit." if realism.get("ok") else
                f"May not be realistic: {realism.get('note') or 'please check the timeline and severity'}"})
    out.append({"ok": not issues, "text": "No contradictions found." if not issues else
                "Possible contradictions: " + "; ".join(issues)})
    dx = case.get("diagnosis") or ""
    if case.get("diagnosis_known"):
        if names_in_history(case):
            out.append({"ok": True, "text": f"Known condition: the patient knows they have {dx} and says so only when "
                                             "asked about their medical history or medicines."})
        else:
            out.append({"ok": False, "text": f"Known condition, but no past illness tells the patient they have {dx}. "
                                              "Regenerate."})
    else:
        if diagnosis_known(case):
            out.append({"ok": False, "text": f"A past illness gives away the diagnosis ({dx}). Regenerate: the patient "
                                              "must not know it."})
        else:
            out.append({"ok": True, "text": f"Hidden diagnosis: the patient never names {dx}; the student has to find it."})
    hidden = [f["clinical"] for f in case["facts"] if f.get("hidden")]
    if hidden:
        out.append({"ok": True, "text": "Hidden until asked well: " + "; ".join(hidden)})
    return out


def draft(client, model: str, prompt: str, form: dict | None = None, previous: dict | None = None,
          changes: str = "") -> tuple[dict, list[dict], float]:
    """A case from the teacher's description (or the previous draft revised with the requested changes).
    Returns (case, checks, cost)."""
    form = {k: v for k, v in (form or {}).items() if v not in (None, "")}
    known = form.pop("diagnosis_mode", "hidden") == "known"
    ask = f"TEACHER'S DESCRIPTION:\n{prompt.strip()}"
    ask += "\n\n" + (MODE_KNOWN if known else MODE_HIDDEN)
    if form:
        ask += "\n\nFIXED BY THE TEACHER (use exactly): " + json.dumps(form)
    if previous:
        ask += ("\n\nYOUR PREVIOUS CASE (keep everything that the changes don't touch):\n"
                + json.dumps({k: previous[k] for k in ("patient", "diagnosis", "facts") if k in previous})
                + f"\n\nCHANGES THE TEACHER WANTS:\n{changes.strip()}")
    messages = [{"role": "system", "content": INSTRUCTIONS}, {"role": "user", "content": ask}]
    result, usage = client.chat_json(model, messages, "teacher_case", SCHEMA, temperature=0.4)
    cost = chat_cost(model, usage)

    p = result["patient"]
    for key in ("name", "gender", "occupation"):
        if form.get(key):
            p[key] = str(form[key])
    if str(form.get("age", "")).isdigit():
        p["age"] = int(form["age"])
    seen, facts = set(), []
    for f in result["facts"]:  # unique ids, and the AI's own additions marked for the teacher
        fid = re.sub(r"[^a-z0-9_]+", "_", f["id"].lower()).strip("_") or "fact"
        n = 2
        while fid in seen:
            fid, n = f"{fid.rsplit('_', 1)[0] if n > 2 else fid}_{n}", n + 1
        seen.add(fid)
        category = f["category"]
        if category != "social history" and re.search(r"\b(smok|cigar|tobacco|alcohol|drinks?\b|beer|wine)", f["clinical"], re.I) \
                and category != "family history":
            category = "social history"  # habits are social history, whatever the teacher's wording ("medical background")
        fact = {"id": fid, "category": category, "clinical": f["clinical"], "lay": f["lay"],
                "importance": f["importance"]}
        if f["hidden"]:
            fact["hidden"] = True
        if not from_teacher(f, prompt):  # decided in code against the teacher's words, not the AI's opinion
            fact["added_by_ai"] = True
        facts.append(fact)
    case = {
        "case_id": (previous or {}).get("case_id") or f"T{uuid.uuid4().hex[:6].upper()}",
        "source": "teacher", "teacher_prompt": prompt.strip(), "speaker": "patient",
        "diagnosis": result["diagnosis"], "specialty": result["specialty"] if result["specialty"] != "other" else None,
        "diagnosis_known": known,  # teacher's choice: known condition got worse, or hidden (the default)
        "patient": p, "facts": facts, "opening_line": "Hello, doctor.",
    }
    persona = form.get("personality") or (result["personality"] if result["personality"] != "none" else None)
    if persona:
        case["personality"] = persona
    if form.get("difficulty"):
        case["difficulty"] = form["difficulty"]
    issues = _fill_and_check(case)
    return case, checks(case, prompt, result["teacher_details"], result["diagnosis_fit"], issues,
                        result.get("realism")), cost


def publish(case: dict) -> str:
    """Save an approved case to cases/teacher/ (a later publish of the same draft replaces it)."""
    TEACHER_DIR.mkdir(parents=True, exist_ok=True)
    clean = {k: v for k, v in case.items() if not k.startswith("_")}
    (TEACHER_DIR / f"{case['case_id']}.json").write_text(json.dumps(clean, indent=2, ensure_ascii=False) + "\n",
                                                         encoding="utf-8")
    return case["case_id"]
