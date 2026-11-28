"""Creates a brand-new patient case for every consultation.

Code picks the condition, name, age and sex (so patients really vary); the
LLM writes the medical story as a case file in the usual format. Without an
API key, mock_case() reuses a bundled case under a new name.
"""
from __future__ import annotations

import copy
import random
import re
import uuid

from .cases import CATEGORIES, MIN_PATIENT_AGE, validate_case
from .config import chat_cost
from .openai_api import OpenAIClient, OpenAIError

SPECIALTIES = {
    "respiratory": "Respiratory", "cardiovascular": "Heart & circulation", "gastrointestinal": "Digestive",
    "musculoskeletal": "Muscles & joints", "neurological": "Neurological", "genitourinary": "Kidney & urinary",
    "endocrine": "Hormones & metabolism", "infection_ent": "Infections & ENT", "mental_health": "Mental health",
}

# (specialty, condition, min age, max age, sex: "M"/"F"/None)
CONDITIONS = [
    ("respiratory", "community-acquired pneumonia", 30, 80, None),
    ("respiratory", "asthma exacerbation", 16, 45, None),
    ("respiratory", "COPD exacerbation", 55, 80, None),
    ("respiratory", "pulmonary embolism", 25, 70, None),
    ("respiratory", "primary spontaneous pneumothorax", 18, 35, "M"),
    ("respiratory", "lung cancer", 55, 80, None),
    ("cardiovascular", "stable angina", 50, 80, None),
    ("cardiovascular", "acute coronary syndrome", 45, 80, None),
    ("cardiovascular", "new atrial fibrillation", 55, 85, None),
    ("cardiovascular", "congestive heart failure", 60, 85, None),
    ("cardiovascular", "acute pericarditis", 20, 50, None),
    ("cardiovascular", "deep vein thrombosis", 25, 75, None),
    ("gastrointestinal", "acute appendicitis", 14, 40, None),
    ("gastrointestinal", "biliary colic / cholecystitis", 30, 60, "F"),
    ("gastrointestinal", "gastro-oesophageal reflux disease", 25, 65, None),
    ("gastrointestinal", "peptic ulcer disease", 30, 70, None),
    ("gastrointestinal", "irritable bowel syndrome", 20, 45, None),
    ("gastrointestinal", "viral gastroenteritis", 18, 60, None),
    ("gastrointestinal", "Crohn's disease", 16, 35, None),
    ("gastrointestinal", "colorectal cancer", 55, 85, None),
    ("musculoskeletal", "lumbar disc herniation with sciatica", 30, 55, None),
    ("musculoskeletal", "knee osteoarthritis", 55, 80, None),
    ("musculoskeletal", "acute gout", 40, 70, "M"),
    ("musculoskeletal", "rheumatoid arthritis", 30, 60, "F"),
    ("musculoskeletal", "rotator cuff tear", 45, 70, None),
    ("neurological", "migraine", 18, 45, "F"),
    ("neurological", "tension-type headache", 20, 50, None),
    ("neurological", "subarachnoid haemorrhage", 35, 65, None),
    ("neurological", "transient ischaemic attack", 60, 85, None),
    ("neurological", "carpal tunnel syndrome", 35, 60, "F"),
    ("neurological", "early Parkinson's disease", 60, 80, None),
    ("genitourinary", "lower urinary tract infection", 18, 60, "F"),
    ("genitourinary", "kidney stone (renal colic)", 25, 55, None),
    ("genitourinary", "acute pyelonephritis", 18, 50, "F"),
    ("genitourinary", "benign prostatic hyperplasia", 55, 80, "M"),
    ("endocrine", "newly presenting type 2 diabetes", 40, 70, None),
    ("endocrine", "hypothyroidism", 30, 60, "F"),
    ("endocrine", "hyperthyroidism (Graves' disease)", 25, 50, "F"),
    ("infection_ent", "infectious mononucleosis", 15, 25, None),
    ("infection_ent", "streptococcal tonsillitis", 15, 35, None),
    ("infection_ent", "acute bacterial sinusitis", 20, 60, None),
    ("infection_ent", "influenza", 18, 70, None),
    ("infection_ent", "lower-leg cellulitis", 30, 70, None),
    ("mental_health", "generalised anxiety disorder", 20, 45, None),
    ("mental_health", "major depressive episode", 20, 60, None),
]

FIRST_NAMES = {
    "male": ["James", "Mohammed", "Luca", "Daniel", "Kwame", "Tomasz", "Arjun", "Mateo", "Oliver", "Hiroshi",
             "Emre", "Samuel", "Liam", "Pedro", "Nikolai", "Ahmed", "Jonas", "Ethan", "Rafael", "Ben"],
    "female": ["Sophie", "Aisha", "Maria", "Emma", "Priya", "Chloe", "Fatima", "Hannah", "Mei", "Olivia",
               "Elif", "Grace", "Leila", "Anna", "Zoe", "Ines", "Nora", "Amara", "Julia", "Sara"],
}
LAST_NAMES = ["Fischer", "Okafor", "Novak", "Rossi", "Khan", "Murphy", "Schmidt", "Garcia", "Nguyen", "Kowalski",
              "Yilmaz", "Brown", "Haddad", "Silva", "Andersen", "Patel", "Weber", "Moreau", "Ivanova", "Clarke"]

_S = {"type": "string"}
CASE_SCHEMA = {
    "type": "object",
    "properties": {
        "diagnosis": _S,
        "patient": {
            "type": "object",
            "properties": {"name": _S, "age": {"type": "integer"}, "gender": _S, "occupation": _S},
            "required": ["name", "age", "gender", "occupation"], "additionalProperties": False,
        },
        "opening_line": _S,
        "facts": {"type": "array", "items": {
            "type": "object",
            "properties": {"id": _S, "category": {"type": "string", "enum": CATEGORIES}, "clinical": _S, "lay": _S,
                           "importance": {"type": "string", "enum": ["key", "supporting"]},
                           "keywords": {"type": "array", "items": _S}},
            "required": ["id", "category", "clinical", "lay", "importance", "keywords"],
            "additionalProperties": False,
        }},
    },
    "required": ["diagnosis", "patient", "opening_line", "facts"],
    "additionalProperties": False,
}

# Generated patients are written into a fixed form: one slot per piece of history. This makes bundled facts
# impossible and the number of facts right by design. slot -> (category, must be filled, what goes in it)
SLOTS = {
    "main_complaint": ("presenting complaint", True, "the main problem, in a few words"),
    "onset": ("presenting complaint", True, "when and how it started"),
    "location": ("presenting complaint", False, "where it is"),
    "character": ("presenting complaint", False, "what it feels like"),
    "radiation": ("presenting complaint", False, "whether it spreads anywhere"),
    "duration": ("presenting complaint", False, "how long each episode lasts"),
    "frequency": ("presenting complaint", False, "how often it happens"),
    "timing": ("presenting complaint", False, "time-of-day or other pattern"),
    "severity": ("presenting complaint", True, "how bad it is, e.g. out of 10 or effect on daily life"),
    "aggravating": ("presenting complaint", False, "ONE thing that makes it worse"),
    "relieving": ("presenting complaint", False, "ONE thing that makes it better"),
    "associated_1": ("presenting complaint", False, "ONE associated symptom"),
    "associated_2": ("presenting complaint", False, "ONE more associated symptom"),
    "associated_3": ("presenting complaint", False, "ONE more associated symptom"),
    "previous_episodes": ("presenting complaint", False, "earlier similar episodes (never called by the diagnosis)"),
    "negatives_1": ("negatives", True, "2-4 related pertinent negatives grouped (red flags absent)"),
    "negatives_2": ("negatives", False, "2-4 more related pertinent negatives grouped"),
    "negatives_3": ("negatives", False, "2-4 more related pertinent negatives grouped"),
    "past_history_1": ("past medical history", True, "past illness, operation or 'none'"),
    "past_history_2": ("past medical history", False, "another past illness or operation"),
    "medication": ("medication", True, "regular medicines with doses, or 'none'"),
    "allergies": ("allergies", True, "drug allergies, or 'none known'"),
    "family_history": ("family history", True, "relevant family history"),
    "occupation": ("social history", True, "job and how the problem affects it"),
    "living_situation": ("social history", False, "who they live with"),
    "smoking": ("social history", True, "smoking status ONLY"),
    "alcohol": ("social history", True, "alcohol ONLY"),
    "drugs": ("social history", False, "recreational drugs"),
    "activity_diet": ("social history", False, "exercise and/or diet"),
    "ideas": ("ideas, concerns, expectations", False, "what they think is causing it"),
    "concerns": ("ideas, concerns, expectations", True, "what worries them"),
    "expectations": ("ideas, concerns, expectations", False, "what they hope the doctor will do"),
}
_SLOT_FACT = {
    "type": "object",
    "properties": {"clinical": {"type": "string"}, "lay": {"type": "string"},
                   "importance": {"type": "string", "enum": ["key", "supporting"]},
                   "keywords": {"type": "array", "items": {"type": "string"}}},
    "required": ["clinical", "lay", "importance", "keywords"], "additionalProperties": False,
}
GEN_SCHEMA = {
    "type": "object",
    "properties": {
        "diagnosis": _S, "occupation": _S, "opening_line": _S,
        "slots": {"type": "object", "properties": {s: {"anyOf": [_SLOT_FACT, {"type": "null"}]} for s in SLOTS},
                  "required": list(SLOTS), "additionalProperties": False},
    },
    "required": ["diagnosis", "occupation", "opening_line", "slots"],
    "additionalProperties": False,
}

INSTRUCTIONS = "\n".join([
    "You write realistic standardised-patient cases for medical students practising history-taking.",
    "Write ONE case for the condition and patient given by filling in the slots below. Rules:",
    "- Each filled slot holds exactly ONE piece of information (only negatives_* group 2-4 related negatives).",
    "- Slots marked REQUIRED must be filled. Fill the others whenever they apply to this condition; use null "
    "only if a slot truly does not apply (e.g. radiation for a cough). Aim for 22-30 filled slots.",
    "- SETTING: an ordinary GP or outpatient consultation; the patient came in themselves and can talk calmly.",
    "  Timings and severity must be ordinary and lifelike (symptoms over days to weeks, or since this morning but",
    "  eased; moderate severity, usually 4-7/10), never an ongoing emergency (crushing pain that began an hour ago).",
    "- A typical, textbook-consistent presentation for an exam, plus 1-2 realistic personal details. Every slot",
    "  must fit the condition and each other: no contradictions (if a negative rules a symptom out, no other slot",
    "  may contain it), no red-flag features unless typical of this condition, nothing pointing to another diagnosis.",
    "- The patient has NEVER been diagnosed with this condition (unless the request says they already know it):",
    "  no slot may name the condition or describe earlier episodes diagnosed as it. Family members having it is fine.",
    "- clinical: short clinical wording. lay: first person, everyday words this patient would say, no jargon. The",
    "  lay wording must contain EVERY detail of the clinical wording, numbers included ('lasts 4-6 hours' ->",
    "  'they last four to six hours').",
    "- importance: 'key' for 6-10 slots in total (no more!) most useful for reaching the diagnosis; otherwise",
    "  'supporting'. keywords: 3-8 words a doctor might use when asking about it.",
    "- diagnosis: the condition, then 2-3 differentials. occupation: a job that fits the patient; the",
    "  'occupation' slot must describe this same job.",
    "- opening_line: a short greeting that does NOT mention the complaint (e.g. 'Hello, doctor.').",
    "SLOTS:",
    *[f"- {name}{' (REQUIRED)' if required else ''}: {what}" for name, (_, required, what) in SLOTS.items()],
])


class GenerationError(OpenAIError):
    pass


# Chronic conditions the patient already knows they have (an exacerbation of a known diagnosis).
KNOWN_CONDITIONS = {"asthma exacerbation": "asthma", "COPD exacerbation": "COPD"}
# Words in condition names that patients say naturally, so they are not counted as give-aways.
_COMMON_WORDS = set("""acute chronic disease syndrome infection lower upper early newly presenting type primary
with stable major episode disorder tract attack spontaneous community acquired exacerbation deep transient new
headache pain heart lung kidney stone knee lower-leg cancer tension failure anxiety reflux bowel tear""".split())
_GIVEAWAY_CATEGORIES = {"presenting complaint", "past medical history", "medication"}
# Words that name a condition outright. A patient who has never been diagnosed must not say these about
# themselves (symptom words like "pee", "veins" or "discomfort" are fine).
GIVEAWAYS = {
    "community-acquired pneumonia": ["pneumonia"],
    "pulmonary embolism": ["embolism", "embolus", "blood clot in my lung"],
    "primary spontaneous pneumothorax": ["pneumothorax", "collapsed lung"],
    "lung cancer": ["lung cancer", "tumour", "tumor"],
    "stable angina": ["angina"],
    "acute coronary syndrome": ["heart attack", "coronary"],
    "new atrial fibrillation": ["atrial fibrillation", "afib", "a-fib"],
    "congestive heart failure": ["heart failure"],
    "acute pericarditis": ["pericarditis"],
    "deep vein thrombosis": ["thrombosis", "dvt", "blood clot in my leg"],
    "acute appendicitis": ["appendicitis"],
    "biliary colic / cholecystitis": ["gallstone", "cholecystitis", "biliary colic"],
    "gastro-oesophageal reflux disease": ["reflux disease", "gord", "gerd"],
    "peptic ulcer disease": ["ulcer"],
    "irritable bowel syndrome": ["irritable bowel", "ibs"],
    "viral gastroenteritis": ["gastroenteritis"],
    "Crohn's disease": ["crohn", "crohn's"],
    "colorectal cancer": ["bowel cancer", "colon cancer", "colorectal", "tumour", "tumor"],
    "lumbar disc herniation with sciatica": ["slipped disc", "herniated", "herniation", "sciatica"],
    "knee osteoarthritis": ["osteoarthritis", "arthritis"],
    "acute gout": ["gout"],
    "rheumatoid arthritis": ["rheumatoid", "arthritis"],
    "rotator cuff tear": ["rotator cuff"],
    "migraine": ["migraine"],
    "tension-type headache": ["tension headache", "tension-type"],
    "subarachnoid haemorrhage": ["subarachnoid", "brain bleed", "haemorrhage"],
    "transient ischaemic attack": ["tia", "mini-stroke", "mini stroke", "transient ischaemic"],
    "carpal tunnel syndrome": ["carpal tunnel"],
    "early Parkinson's disease": ["parkinson", "parkinson's"],
    "lower urinary tract infection": ["uti", "urine infection", "urinary infection", "urinary tract infection",
                                      "cystitis"],
    "kidney stone (renal colic)": ["kidney stone", "renal colic"],
    "acute pyelonephritis": ["pyelonephritis", "kidney infection"],
    "benign prostatic hyperplasia": ["bph", "enlarged prostate", "prostatic hyperplasia"],
    "newly presenting type 2 diabetes": ["diabetes", "diabetic"],
    "hypothyroidism": ["hypothyroid", "hypothyroidism", "underactive thyroid"],
    "hyperthyroidism (Graves' disease)": ["hyperthyroid", "hyperthyroidism", "graves", "overactive thyroid"],
    "infectious mononucleosis": ["mononucleosis", "glandular fever", "mono"],
    "streptococcal tonsillitis": ["tonsillitis", "strep throat"],
    "acute bacterial sinusitis": ["sinusitis", "sinus infection"],
    "influenza": ["influenza", "flu"],
    "lower-leg cellulitis": ["cellulitis"],
    "generalised anxiety disorder": ["anxiety disorder", "generalised anxiety", "generalized anxiety"],
    "major depressive episode": ["depression"],
}

REVIEW_SCHEMA = {
    "type": "object",
    "properties": {"issues": {"type": "array", "items": {"type": "string"}}},
    "required": ["issues"], "additionalProperties": False,
}


_ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
         "seventeen eighteen nineteen").split()
_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()
_EXTRA_WORDS = {2: ["twice", "couple"], 1: ["once"], 3: ["three times", "thrice"], 12: ["dozen"]}


def number_words(n: int) -> list[str]:
    """Ways a patient might say a whole number (0-999)."""
    if n < 20:
        words = [_ONES[n]]
    elif n < 100:
        words = [_TENS[n // 10] + ("" if n % 10 == 0 else f"[- ]{_ONES[n % 10]}")]
    elif n < 1000:
        rest = n % 100
        words = [f"{_ONES[n // 100]} hundred" + ("" if rest == 0 else rf"(?: and)? {number_words(rest)[0]}")]
    else:
        words = []
    return words + _EXTRA_WORDS.get(n, [])


def lay_misses_numbers(fact: dict) -> bool:
    """True if a number in the clinical wording is missing from what the patient says (digits or words)."""
    lay = fact["lay"].lower()
    for raw in re.findall(r"\d+(?:\.\d+)?", fact["clinical"]):
        if raw == "1":  # "1 pack a day" is usually "a pack a day"
            continue
        if re.search(rf"(?<![\d.]){re.escape(raw)}(?![\d])", lay):  # "400" also matches "400mg"
            continue
        whole, _, frac = raw.partition(".")
        spoken = [rf"\b{w}\b" for w in number_words(int(whole))] if len(whole) <= 3 else []
        if frac:
            spoken = [rf"{s}(?: point \w+| and a half)" for s in spoken] + (
                [rf"\b{_ONES[int(whole)]} and a half\b"] if frac == "5" and int(whole) < 20 else [])
            if whole == "0" and frac == "5":
                spoken.append(r"\bhalf\b")
        if not any(re.search(p, lay) for p in spoken):
            return True
    return False


def quality_problems(case: dict, condition: str) -> list[str]:
    """Cheap code checks for a generated case. Empty list = passes."""
    facts = case["facts"]
    problems = list(validate_case(case))
    key = sum(f.get("importance") == "key" for f in facts)
    if not 18 <= len(facts) <= 32:
        problems.append(f"it has {len(facts)} facts; fill more of the slots that apply (aim for 22-30)")
    if not 5 <= key <= 10:
        problems.append(f"it marks {key} facts as key; mark only 6-10 as key")
    missing = [c for c in CATEGORIES if not any(f["category"] == c for f in facts)]
    if missing:
        problems.append("no facts in these categories: " + ", ".join(missing))
    for f in facts:
        if lay_misses_numbers(f):
            problems.append(f"fact '{f['id']}': the lay wording leaves out the numbers in '{f['clinical']}'")
    for f in facts:
        hit = giveaway_in(f, condition)
        if hit:
            problems.append(f"fact '{f['id']}' gives the diagnosis away ('{hit}'); the patient has never "
                            "been diagnosed with it")
    return problems


def giveaway_in(fact: dict, condition: str) -> str | None:
    """A term in what the patient says that names their (undiagnosed) condition, or None.

    Only the patient's own words are checked (clinical wording may use medical terms), and only in the
    complaint, past history and medication: family members having it, worries in "concerns" and pertinent
    negatives ("never had a blood clot") are fine.
    """
    if condition in KNOWN_CONDITIONS or fact["category"] not in _GIVEAWAY_CATEGORIES:
        return None
    terms = GIVEAWAYS.get(condition)
    if terms is None:  # a condition without a list: its distinctive words, whole words only
        terms = [w for w in re.findall(r"[a-z]+", condition.lower()) if len(w) >= 5 and w not in _COMMON_WORDS]
    lay = fact["lay"].lower()
    for term in terms:
        spelling = term.replace("ae", "a?e").replace("oe", "o?e")  # haemorrhage / hemorrhage
        if re.search(rf"\b{spelling.replace(' ', r'[- ]')}(?:s|es|'s)?\b", lay):
            return term
    return None


def review_case(client: OpenAIClient, model: str, case: dict, condition: str) -> tuple[list[str], float]:
    """An LLM second opinion on medical consistency. Returns (issues, cost)."""
    facts = "\n".join(f"- {f['id']} [{f['category']}, {f.get('importance')}] {f['clinical']} | says: {f['lay']}"
                      for f in case["facts"])
    known = KNOWN_CONDITIONS.get(condition)
    messages = [
        {"role": "system", "content": (
            "You are a senior clinician checking a simulated-patient case written for students. List ONLY real "
            "problems, each in one sentence naming the fact ids: (1) facts that contradict each other; (2) features "
            "that are atypical for the condition, are red flags that should not be there, or point to a different "
            "diagnosis; (3) facts that reveal the diagnosis or a previous diagnosis of this condition"
            + (f" (the patient already knows they have {known}; that is fine)" if known else "")
            + "; (4) medical jargon in what the patient says; (5) facts that bundle several separate pieces of "
            "history, such as severity and duration together (grouped pertinent negatives are fine); (6) facts "
            "whose 'says' wording leaves out details of the clinical wording; (7) an 'occupation' fact that "
            "contradicts the patient's occupation. Ignore style. Return an empty list if the case is acceptable.")},
        {"role": "user", "content": f"Condition: {condition}\nPatient: {case['patient']}\nFacts:\n{facts}"},
    ]
    result, usage = client.chat_json(model, messages, "case_review", REVIEW_SCHEMA, temperature=0)
    return [i for i in result["issues"] if i.strip()], chat_cost(model, usage)


def _pool(specialty: str | None) -> list[tuple]:
    return [c for c in CONDITIONS if not specialty or specialty == "any" or c[0] == specialty] or CONDITIONS


def _fits(condition: tuple, age: int, gender: str) -> bool:
    _, _, lo, hi, sex = condition
    return lo <= age <= hi and (sex is None or {"M": "male", "F": "female"}[sex] == gender)


def pick_identity(specialty: str | None, rng: random.Random) -> dict:
    """Name, age and sex for the next patient: code only, no API call, so it costs nothing.
    Drawn from a condition in the chosen area, so at least one condition always fits."""
    _, _, lo, hi, sex = rng.choice(_pool(specialty))
    gender = {"M": "male", "F": "female"}.get(sex) or rng.choice(["male", "female"])
    return {"name": f"{rng.choice(FIRST_NAMES[gender])} {rng.choice(LAST_NAMES)}",
            "age": rng.randint(max(lo, MIN_PATIENT_AGE), hi), "gender": gender}


def pick_profile(specialty: str | None, rng: random.Random, identity: dict | None = None) -> dict:
    """The condition (chosen now) plus who the patient is (the given identity, or a new one)."""
    if identity and identity["age"] < MIN_PATIENT_AGE:
        identity = None
    identity = identity or pick_identity(specialty, rng)
    fitting = [c for c in _pool(specialty) if _fits(c, identity["age"], identity["gender"])] \
        or [c for c in CONDITIONS if _fits(c, identity["age"], identity["gender"])]
    if not fitting:  # e.g. a 10-year-old: nothing in the list fits, so start over with a fitting identity
        return pick_profile(specialty, rng)
    spec, condition, *_ = rng.choice(fitting)
    return {"specialty": spec, "condition": condition, **identity}


def sanitize_fact_ids(case: dict) -> None:
    seen = set()
    for fact in case["facts"]:
        base = re.sub(r"[^a-z0-9_]+", "_", fact["id"].lower()).strip("_") or "fact"
        new, n = base, 2
        while new in seen:  # always unique, even if "x_2" already exists
            new, n = f"{base}_{n}", n + 1
        fact["id"] = new
        seen.add(new)


def generate_case(client: OpenAIClient, model: str, specialty: str | None = None,
                  rng: random.Random | None = None, attempts: int = 3,
                  review_model: str | None = None, identity: dict | None = None) -> tuple[dict, float]:
    """Write a case, check it in code, have an LLM review it, and retry with the problems listed.

    Returns (case, cost in USD). If every attempt still has problems, the draft with the fewest is
    returned with them listed under case["quality"]["issues"]; only an invalid case raises.
    """
    rng = rng or random.Random()
    profile = pick_profile(specialty, rng, identity)
    condition = profile["condition"]
    request = f"Condition: {condition}\nPatient: {profile['name']}, {profile['age']}-year-old {profile['gender']}."
    if condition in KNOWN_CONDITIONS:
        request += f"\nThe patient already knows they have {KNOWN_CONDITIONS[condition]}."
    def review(case: dict) -> list[str]:
        nonlocal cost
        try:
            issues, review_cost = review_case(client, review_model or model, case, condition)
        except OpenAIError as err:  # keep the draft; just note that the review could not run
            case["quality"]["review_error"] = str(err)
            return []
        cost += review_cost
        case["quality"]["reviewed"] = True
        return issues

    def rank(case: dict) -> tuple[int, int]:
        """Lower is better: a draft that passed the cheap checks always beats one that did not."""
        return (0 if case["quality"]["checks_passed"] else 1, len(case["quality"]["issues"]))

    cost, best, feedback = 0.0, None, []
    for attempt in range(1, attempts + 1):
        content = request + ("\n\nA previous draft had these problems. Avoid them:\n- " + "\n- ".join(feedback)
                             if feedback else "")
        data, usage = client.chat_json(model, [{"role": "system", "content": INSTRUCTIONS},
                                               {"role": "user", "content": content}],
                                       "patient_case", GEN_SCHEMA, temperature=0.9)
        cost += chat_cost(model, usage)
        case = slots_to_case(data, profile, model)
        invalid = validate_case(case)
        if invalid:  # unusable (e.g. missing fields): never keep it
            feedback = invalid[:5]
            continue
        problems = missing_required(data["slots"]) + quality_problems(case, condition)
        case["quality"] = {"attempts": attempt, "issues": problems, "checks_passed": not problems, "reviewed": False}
        if not problems:  # the cheap checks passed: get the LLM's second opinion
            case["quality"]["issues"] = problems = review(case)
        if best is None or rank(case) < rank(best):
            best = case
        if not problems:
            break
        feedback = problems[:8]
    if best is None:
        raise GenerationError("Could not generate a valid patient: " + "; ".join(feedback[:3]))
    if not best["quality"]["reviewed"] and "review_error" not in best["quality"]:
        best["quality"]["issues"] += review(best)  # no draft passed the cheap checks: still review the kept one
    return best, cost


def _filled(slot) -> bool:
    return isinstance(slot, dict) and bool(str(slot.get("clinical", "")).strip()) and bool(
        str(slot.get("lay", "")).strip())


def missing_required(slots: dict) -> list[str]:
    empty = [name for name, (_, required, _) in SLOTS.items() if required and not _filled(slots.get(name))]
    return [f"required slots left empty: {', '.join(empty)}"] if empty else []


def slots_to_case(data: dict, profile: dict, model: str) -> dict:
    """The filled form -> a case file in the usual format (fact id = slot name)."""
    facts = []
    for name, (category, _, _) in SLOTS.items():
        slot = data["slots"].get(name)
        if _filled(slot):
            facts.append({"id": name, "category": category, **slot})
    patient = {"name": profile["name"], "age": profile["age"], "gender": profile["gender"],
               "occupation": str(data.get("occupation") or "").strip() or "office worker"}
    # "reviewed" = checked by a human; the automatic checks are recorded under "quality".
    return {"case_id": f"gen_{uuid.uuid4().hex[:10]}", "diagnosis": data["diagnosis"], "patient": patient,
            "opening_line": str(data.get("opening_line") or "").strip() or "Hello, doctor.", "facts": facts,
            "specialty": profile["specialty"], "condition": profile["condition"],
            "source": f"Generated with {model} for: {profile['condition']}", "reviewed": False}


def mock_identity(static_cases: list[dict], rng: random.Random | None = None) -> dict:
    """Offline: the age and sex of one of the bundled cases, under a new name."""
    rng = rng or random.Random()
    p = rng.choice(static_cases)["patient"]
    gender = "female" if str(p["gender"]).lower().startswith("f") else "male"
    return {"name": f"{rng.choice(FIRST_NAMES[gender])} {rng.choice(LAST_NAMES)}", "age": p["age"], "gender": gender}


def mock_case(static_cases: list[dict], rng: random.Random | None = None, identity: dict | None = None) -> dict:
    """Offline stand-in: a bundled case (the closest match to the identity) under the identity's name."""
    rng = rng or random.Random()
    identity = identity or mock_identity(static_cases, rng)
    same_sex = [c for c in static_cases if str(c["patient"]["gender"]).lower()[:1] == identity["gender"][:1]]
    pool = same_sex or static_cases
    nearest = min(abs(c["patient"]["age"] - identity["age"]) for c in pool)
    case = copy.deepcopy(rng.choice([c for c in pool if abs(c["patient"]["age"] - identity["age"]) == nearest]))
    case["patient"].update(name=identity["name"], age=identity["age"], gender=identity["gender"])
    case["case_id"] = f"gen_{uuid.uuid4().hex[:10]}"
    case["specialty"] = case.get("specialty", "any")
    case.pop("_generated", None)
    return case
