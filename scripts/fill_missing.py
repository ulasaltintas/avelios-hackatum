"""Fill gaps in case files with plausible NON-medical values. Free: no API calls.

The source interviews often never mention the patient's age or job, or never ask about allergies. A missing
age breaks the header, the voice and the age-based onboarding filters, so we fill:
  - age:        from cases with the same diagnosis, else a typical age range for the condition, else 25-65;
                clues in the case's own facts win ("I retired" -> 62+, "my grandkids" -> 55+, ...)
  - occupation: fitting the age (school pupil, student, retired, a common job); skipped if any fact
                mentions work, so it can't contradict the case
  - allergies:  a neutral "no known allergies" fact, only if nothing in the case mentions allergies
  - gender:     when missing (or the text "null"): from clues in the case (pronouns used by a carer,
                pregnancy/periods, prostate, "my wife"/"my husband"), else a seeded choice
  - name:       when the source never says it (most transcripts are anonymised), the extractor fell back on
                the same few names (Alex, Emily, John), so a varied first name fitting the gender is picked.
                A name the source really uses is kept. Needs the downloaded source (data/); without it, kept.
Medical history, medication, family history and symptoms are never invented.

Every filled value is listed in case["generated"] and generated facts carry "generated": true, so the
quote-checked facts stay separate (the replay test and feedback should score only those).
Values are seeded by case id, so every machine gets the same result.

Run: python scripts/fill_missing.py    # fill all case folders in place (idempotent)
scripts/extract_cases.py also applies fill_case() to every new case before saving it.
"""
import json
import random
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CASE_DIRS = ["fareez", "primock57", "agentclinic"]

# Typical age range (years) by diagnosis keyword, used when no similar case has an age.
TYPICAL_AGE = [
    (r"bronchiolitis", (0, 0)), (r"croup", (1, 5)), (r"otitis media", (1, 8)),
    (r"copd|emphysema|chronic obstructive", (55, 80)), (r"heart failure", (60, 85)),
    (r"angina|coronary|myocardial|acs\b", (50, 80)), (r"atrial fibrillation", (55, 85)),
    (r"lung cancer|malignan|carcinoma", (55, 80)), (r"pneumothorax", (18, 35)),
    (r"pulmonary embol|\bpe\b|dvt|deep vein", (25, 70)), (r"asthma", (16, 45)),
    (r"pneumonia", (30, 80)), (r"tuberculosis", (20, 60)),
    (r"osteoarthritis", (55, 80)), (r"gout", (40, 70)), (r"rheumatoid", (30, 60)),
    (r"sciatica|radiculopathy|disc|back pain", (30, 55)), (r"parkinson", (60, 80)),
    (r"stroke|transient ischaemic|transient ischemic|\btia\b", (60, 85)), (r"migraine", (18, 45)),
    (r"diabetes", (40, 70)), (r"appendicitis", (14, 40)), (r"gastroenteritis", (18, 60)),
]
DEFAULT_AGE = (25, 65)

# Clues in the case's own facts that constrain the age (and sometimes the job).
CLUES = [
    (r"\bretire", (62, 80), "retired"),
    (r"\bpension", (65, 82), "retired"),
    (r"grand(child|kid|son|daughter)", (55, 80), None),
    (r"\b(university|college|uni)\b|\bstudent\b", (18, 24), "university student"),
    (r"high school", (14, 18), "school pupil"),
    (r"pregnan", (20, 40), None),
    (r"\bmy (husband|wife|partner|kids|children)\b", (25, 70), None),
]

JOBS = ["office administrator", "shop assistant", "teacher", "nurse", "software developer", "accountant",
        "bus driver", "electrician", "chef", "warehouse worker", "hairdresser", "sales manager",
        "construction worker", "receptionist", "mechanic", "cleaner", "graphic designer", "pharmacist"]

PARENT = re.compile(r"\b(mother|father|mum|mom|dad|parent|guardian)\b", re.IGNORECASE)
ADULT_CHILD = re.compile(r"\b(son|daughter|child)\b", re.IGNORECASE)
WORK = re.compile(r"\b(work|works|working|worked|job|employ|occupation|career|office|retired|unemployed|"
                  r"student|school|university|college)\b", re.IGNORECASE)


def _text(case):
    return " ".join(f"{f['clinical']} {f['lay']}" for f in case["facts"]).lower()


def _age_number(age):
    m = re.search(r"(\d+)", str(age or ""))  # also "almost 75 years"
    if not m:
        return None
    return 0 if re.search(r"month|week|day", str(age), re.IGNORECASE) else int(m.group(1))


def _diagnosis_key(case):
    return re.sub(r"[^a-z ]+", "", str(case.get("diagnosis", "")).lower()).strip()


def known_ages_by_diagnosis(cases):
    by_dx = {}
    for c in cases:
        if c["patient"].get("age") and not c.get("generated", {}).get("age"):
            by_dx.setdefault(_diagnosis_key(c), []).append(c["patient"]["age"])
    return by_dx


def age_limits(case):
    """The age range the case itself allows, from the speaker, the real occupation and clues in the facts."""
    speaker = str(case.get("speaker", "patient"))
    if speaker.lower() != "patient":
        # A carer speaks, so the facts' wording ("my husband", "my kids") is about the SPEAKER, not the patient:
        # only the speaker's role tells us the patient's age.
        if PARENT.search(speaker):  # a parent speaks: the patient is a child
            return (0, 0) if re.search(r"bronchiolitis", _diagnosis_key(case)) else (1, 10)
        if ADULT_CHILD.search(speaker):  # an adult son/daughter speaks: an older patient
            return (70, 90)
        return (1, 12)  # "parent or carer of the patient" etc.
    limits = [(16, 90)]  # someone who speaks for themselves at the doctor's is very likely 16+
    job = str(case["patient"].get("occupation") or "").lower()
    if job and not case.get("generated", {}).get("occupation"):
        if "retired" in job:
            limits.append((60, 90))
        elif re.search(r"\bpupil\b|schoolchild|school student|high school", job):
            limits.append((11, 18))
        elif re.search(r"\bstudent\b", job):
            limits.append((16, 30))
        else:
            limits.append((18, 75))  # a real job (incl. "school teacher"): an adult of working age
    text = _text(case)
    limits += [r for pattern, r, _ in CLUES if re.search(pattern, text)]
    lo, hi = max(r[0] for r in limits), min(r[1] for r in limits)
    if lo > hi:  # conflicting clues: trust the most specific (last) one, but never below 16
        lo, hi = max(16, limits[-1][0]), max(16, limits[-1][1])
    return lo, hi


def pick_age(case, rng, ages_by_dx):
    """Same-diagnosis ages first, then the condition's typical range, then the default, always within the
    limits the case itself sets (so an accountant with children never gets a child's age)."""
    lo, hi = age_limits(case)
    similar = [a for a in ages_by_dx.get(_diagnosis_key(case), [])
               if _age_number(a) is not None and lo <= _age_number(a) <= hi]
    if similar:
        return rng.choice(similar)
    dx = _diagnosis_key(case)
    t_lo, t_hi = next((r for pattern, r in TYPICAL_AGE if re.search(pattern, dx)), DEFAULT_AGE)
    if max(lo, t_lo) <= min(hi, t_hi):  # typical range fits the case's limits
        lo, hi = max(lo, t_lo), min(hi, t_hi)
    return _format(rng.randint(lo, hi), rng)


def _format(years, rng):
    if years == 0:
        return f"{rng.randint(2, 11)} months"
    return "1 year" if years == 1 else f"{years} years"


def pick_occupation(case, rng):
    if str(case.get("speaker", "patient")).lower() == "patient":  # clues describe the speaker
        text = _text(case)
        for pattern, _, job in CLUES:
            if job and re.search(pattern, text):
                return job
    age = _age_number(case["patient"].get("age"))
    if age is None:
        return None
    if age < 5:
        return None  # toddlers and babies have no occupation
    if age < 18:
        return "school pupil"
    if age >= 67:
        return "retired"
    return rng.choice(JOBS)


# Varied first names for patients whose source never gives one (UK/Canadian interviews, a mixed population).
NAMES = {
    "female": ["Olivia", "Sophie", "Hannah", "Chloe", "Grace", "Megan", "Laura", "Rachel", "Amira", "Priya",
               "Fatima", "Zeynep", "Elif", "Anna", "Maria", "Sofia", "Lucy", "Charlotte", "Emma", "Jasmine",
               "Aisha", "Mei", "Yuki", "Ines", "Leah", "Natalie", "Rebecca", "Claire", "Helen", "Margaret",
               "Susan", "Linda", "Patricia", "Joanne", "Nicole", "Kate", "Ruth", "Ayesha", "Chiara", "Freya"],
    "male": ["Oliver", "Thomas", "Daniel", "Michael", "James", "Ryan", "Adam", "Samuel", "Omar", "Arjun",
             "Mehmet", "Emre", "Lukas", "Mateo", "Ahmed", "Kwame", "David", "Robert", "Peter", "George",
             "Hassan", "Wei", "Kenji", "Marco", "Noah", "Ethan", "Ben", "Chris", "Paul", "Richard",
             "Steven", "Andrew", "Mark", "Gareth", "Patrick", "Ravi", "Tariq", "Ivan", "Nikos", "Callum"],
}

_MISSING = {"", "null", "none", "unknown", "n/a", "not stated", "not mentioned"}
FEMALE_CLUES = re.compile(r"\b(pregnan\w*|period|periods|menstrua\w*|hysterectomy|miscarriage|my husband|"
                          r"breastfeed\w*|ovar\w*|uterus|vagina\w*)\b")
MALE_CLUES = re.compile(r"\b(prostate|testic\w*|erectile|my wife)\b")


def pick_gender(case, rng):
    text = _text(case)
    if str(case.get("speaker", "patient")).lower() != "patient":  # a carer talks ABOUT the patient
        she = len(re.findall(r"\b(she|her|hers|daughter|girl)\b", text))
        he = len(re.findall(r"\b(he|him|his|son|boy)\b", text))
        if she != he:
            return "female" if she > he else "male"
    female, male = bool(FEMALE_CLUES.search(text)), bool(MALE_CLUES.search(text))
    if female != male:
        return "female" if female else "male"
    return rng.choice(["female", "male"])


def source_text(case):
    """The source interview the case was extracted from, or None if it isn't downloaded."""
    path, _, line = str(case.get("source_transcript") or case.get("source") or "").partition("#")
    file = ROOT / path
    if not path or not file.is_file():
        return None
    text = file.read_text(encoding="utf-8", errors="replace")
    if line.isdigit():  # one record of a JSON-lines dataset (AgentClinic: "...jsonl#3")
        lines = text.splitlines()
        return lines[int(line) - 1] if 0 < int(line) <= len(lines) else None
    return text


# Words the extractor sometimes put in the name field instead of a name.
NOT_A_NAME = re.compile(r"^(the )?(patient|child|baby|infant|son|daughter|boy|girl|mother|father|mum|mom|dad|"
                        r"husband|wife|partner|unknown|null|none|n/?a)$", re.IGNORECASE)


def pick_name(case, rng):
    """A new first name if the source never uses this one; None to keep it (or when the source is missing)."""
    name = str(case["patient"].get("name") or "").strip()
    real = bool(name) and not NOT_A_NAME.match(name)
    text = source_text(case)
    if text is None and real:
        return None  # can't check without the source: keep a real-looking name
    gender = "female" if str(case["patient"].get("gender", "")).lower().startswith("f") else "male"
    other = NAMES["male" if gender == "female" else "female"]
    if real and name not in other and re.search(rf"\b{re.escape(name)}\b", text, re.IGNORECASE):
        return None  # said in the source and fits: a real name (a name of the other gender is someone else's)
    return rng.choice([n for n in NAMES[gender] if n != name])


def _replace_name(case, old, new):
    """The invented name may also appear in the case's own wording: change it there too."""
    if not old:
        return
    pattern = re.compile(rf"\b{re.escape(old)}\b")
    for fact in case["facts"]:
        for key in ("lay", "clinical"):
            fact[key] = pattern.sub(new, fact[key])
    if case.get("opening_line"):
        case["opening_line"] = pattern.sub(new, case["opening_line"])


GENDER_WORDS = {"f": "female", "female": "female", "woman": "female", "w": "female",
                "m": "male", "male": "male", "man": "male"}
NEWBORN = re.compile(r"^\s*(newborn|neonate|neonatal)\b", re.IGNORECASE)
THIRD_PERSON = re.compile(r"\b(he|she|his|her|him|hers)\b", re.IGNORECASE)
FIRST_PERSON = re.compile(r"\b(I|I'm|I've|[Mm]y|[Mm]e)\b")
OWN_WORK = re.compile(r"\b(my (?:work|job|boss|shift|manager|colleagues?)|at work|from work|off work|"
                      r"away from work|go(?:ing)? to work)\b", re.IGNORECASE)


def _patient_lines(case):
    """What the patient says in the source transcript ("P:" lines), or "" without the source."""
    text = source_text(case) or ""
    return " ".join(line[2:] for line in text.splitlines() if line.startswith("P:"))


def tidy(case):
    """Make extracted values consistent before filling: "F" -> "female", "newborn" -> "2 weeks", and a
    case marked as a carer speaking whose words are all the patient's own ("I was stung...") -> patient."""
    p = case["patient"]
    gender = str(p.get("gender") or "").strip().lower()
    if gender in GENDER_WORDS and p.get("gender") != GENDER_WORDS[gender]:
        p["gender"] = GENDER_WORDS[gender]
    if NEWBORN.match(str(p.get("age") or "")):
        p["age"] = "2 weeks"
    lay = " ".join(f["lay"] for f in case["facts"] if f["category"] != "family history")
    if str(case.get("speaker", "patient")).strip().lower() != "patient":
        if len(FIRST_PERSON.findall(lay)) >= 3 and not THIRD_PERSON.search(lay):
            case["speaker"] = "patient"
    age = _age_number(p.get("age"))
    if str(case.get("speaker", "patient")).strip().lower() == "patient" and age is not None and age < 16 \
            and (OWN_WORK.search(lay) or OWN_WORK.search(_patient_lines(case))):
        p["age"] = None  # e.g. an actor's made-up date of birth: someone who goes to work is an adult; refilled below


def fill_case(case, ages_by_dx=None):
    """Fill missing age / occupation / allergies in place. Returns the list of fields filled."""
    tidy(case)
    rng = random.Random(case["case_id"])
    generated = case.setdefault("generated", {})
    filled = []
    p = case["patient"]
    if str(p.get("gender") or "").strip().lower() in _MISSING:
        p["gender"] = pick_gender(case, rng)
        generated["gender"] = True
        filled.append("gender")
    wrong_gender = str(p.get("name") or "") in NAMES["male" if str(p.get("gender", "")).lower().startswith("f") else "female"]
    if not generated.get("name") or wrong_gender:  # once picked, a name stays (idempotent) unless it can't fit
        new = pick_name(case, random.Random(f"name:{case['case_id']}"))
        if new:
            old_name = str(p.get("name") or "")
            if not NOT_A_NAME.match(old_name.strip()):
                _replace_name(case, old_name, new)
            p["name"] = new
            generated["name"] = True
            filled.append("name")
    if not p.get("age"):
        p["age"] = pick_age(case, rng, ages_by_dx or {})
        generated["age"] = True
        filled.append("age")
    if str(p.get("occupation") or "").strip().lower() in _MISSING:
        p["occupation"] = None
    job, age = str(p.get("occupation") or "").lower(), _age_number(p.get("age"))
    if generated.get("occupation") and age is not None and (
            ("pupil" in job and age >= 19) or ("retired" in job and age < 50)
            or (job and not re.search(r"pupil|student|retired", job) and age < 16)):
        p["occupation"] = None  # a job filled in earlier no longer fits the age: pick again
        generated.pop("occupation")
    if not p.get("occupation") and not WORK.search(_text(case)):
        job = pick_occupation(case, rng)
        if job:
            p["occupation"] = job
            generated["occupation"] = True
            filled.append("occupation")
    mentions_allergy = any(f["category"] == "allergies" for f in case["facts"]) or "allerg" in _text(case)
    if not mentions_allergy:
        case["facts"].append({
            "id": "no_known_allergies", "category": "allergies",
            "clinical": "No known drug allergies (default: not covered in the source).",
            "lay": "No, no allergies that I know of.", "generated": True,
        })
        generated["allergies"] = True
        filled.append("allergies")
    if not generated:
        case.pop("generated")
    return filled


def main():
    paths = sorted(p for d in CASE_DIRS for p in (ROOT / "cases" / d).glob("*.json"))
    cases = {p: json.loads(p.read_text()) for p in paths}
    ages_by_dx = known_ages_by_diagnosis(cases.values())
    counts = {"gender": 0, "name": 0, "age": 0, "occupation": 0, "allergies": 0}
    for path, case in cases.items():
        before = json.dumps(case, sort_keys=True)
        filled = fill_case(case, ages_by_dx)
        for f in filled:
            counts[f] += 1
        if json.dumps(case, sort_keys=True) != before:  # also clean-ups such as a "null" occupation
            path.write_text(json.dumps(case, indent=2, ensure_ascii=False) + "\n")
    print(f"{len(cases)} cases checked; filled: {counts}")


if __name__ == "__main__":
    main()
