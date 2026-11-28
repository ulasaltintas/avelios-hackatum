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
CASE_DIRS = ["fareez", "primock57", "agentclinic", "teacher"]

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
    m = re.search(r"(\d+)", "" if age is None else str(age))  # 0 is a real age (a baby)  # also "almost 75 years"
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
               "Susan", "Linda", "Patricia", "Joanne", "Nicole", "Kate", "Ruth", "Ayesha", "Chiara", "Freya",
               "Amelia", "Isla", "Ava", "Mia", "Poppy", "Ella", "Evie", "Ruby", "Daisy", "Lily", "Holly", "Abigail",
               "Bethany", "Caitlin", "Danielle", "Eleanor", "Fiona", "Georgia", "Harriet", "Imogen", "Jade", "Kirsty",
               "Lauren", "Molly", "Naomi", "Orla", "Phoebe", "Rosie", "Siobhan", "Tara", "Victoria", "Zoe",
               "Alicia", "Bianca", "Camila", "Dana", "Esra", "Hana", "Ingrid", "Jana", "Keisha", "Leila", "Maya",
               "Nadia", "Oksana", "Paula", "Rania", "Samira", "Teresa", "Ursula", "Valentina", "Wendy", "Yasmin",
               "Agnieszka", "Beatriz", "Carmen", "Deborah", "Eileen", "Gillian", "Janet", "Maureen", "Pauline",
               "Sandra", "Barbara", "Carol", "Dorothy", "Irene", "Jean", "Sheila", "Valerie"],
    "male": ["Oliver", "Thomas", "Daniel", "Michael", "James", "Ryan", "Adam", "Samuel", "Omar", "Arjun",
             "Mehmet", "Emre", "Lukas", "Mateo", "Ahmed", "Kwame", "David", "Robert", "Peter", "George",
             "Hassan", "Wei", "Kenji", "Marco", "Noah", "Ethan", "Ben", "Chris", "Paul", "Richard",
             "Steven", "Andrew", "Mark", "Gareth", "Patrick", "Ravi", "Tariq", "Ivan", "Nikos", "Callum",
             "Harry", "Jack", "Charlie", "Leo", "Alfie", "Freddie", "Archie", "Joshua", "Liam", "Mason", "Dylan",
             "Aaron", "Bradley", "Connor", "Declan", "Elliot", "Finn", "Grant", "Hugo", "Isaac", "Jamie", "Kieran",
             "Lewis", "Matthew", "Nathan", "Owen", "Rhys", "Sean", "Toby", "Victor", "William", "Zach",
             "Ali", "Bilal", "Carlos", "Dmitri", "Emeka", "Farid", "Giorgos", "Hamza", "Ibrahim", "Javier", "Karim",
             "Luca", "Mustafa", "Nikolai", "Pavel", "Rashid", "Sanjay", "Tomasz", "Yusuf", "Anthony", "Brian",
             "Colin", "Dennis", "Edward", "Frank", "Gordon", "Henry", "Keith", "Malcolm", "Neil", "Raymond",
             "Stuart", "Trevor", "Walter", "Arthur", "Derek", "Kenneth"],
}
SURNAMES = ["Smith", "Jones", "Taylor", "Brown", "Williams", "Wilson", "Johnson", "Davies", "Patel", "Robinson",
            "Wright", "Thompson", "Evans", "Walker", "White", "Roberts", "Green", "Hall", "Wood", "Jackson",
            "Clarke", "Hughes", "Edwards", "Turner", "Hill", "Moore", "Cooper", "Ward", "Morris", "King",
            "Watson", "Harrison", "Morgan", "Baker", "Young", "Allen", "Bennett", "Carter", "Mitchell", "Kelly",
            "Murphy", "O'Brien", "Walsh", "Byrne", "Campbell", "Stewart", "Macdonald", "Reid", "Fraser", "Grant",
            "Khan", "Ahmed", "Ali", "Hussain", "Shah", "Singh", "Kaur", "Gupta", "Sharma", "Begum",
            "Okafor", "Mensah", "Adeyemi", "Nwosu", "Boateng", "Chen", "Wang", "Li", "Nguyen", "Kim",
            "Tanaka", "Sato", "Fischer", "Schmidt", "Weber", "Becker", "Novak", "Kowalski", "Nowak", "Horvat",
            "Rossi", "Russo", "Bianchi", "Garcia", "Martinez", "Lopez", "Silva", "Santos", "Pereira", "Costa",
            "Yilmaz", "Kaya", "Demir", "Celik", "Papadopoulos", "Ivanova", "Petrov", "Haddad", "Mansour", "Cohen"]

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
    if real and name.split(" ")[0] not in other and re.search(rf"\b{re.escape(name)}\b", text, re.IGNORECASE):
        return None  # said in the source and fits: a real name (a name of the other gender is someone else's)
    return f"{rng.choice([n for n in NAMES[gender] if n != name])} {rng.choice(SURNAMES)}"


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
    if str(case.get("speaker", "patient")).strip().lower() == "patient":  # "my wife" / "my husband"
        own = " ".join(f["lay"] for f in case["facts"] if not f.get("generated"))
        wife, husband = re.search(r"\bmy wife\b", own, re.I), re.search(r"\bmy husband\b", own, re.I)
        if wife and not husband and p.get("gender") == "female" and not FEMALE_CLUES.search(own.lower()):
            p["gender"] = "male"
            p.pop("height_cm", None); p.pop("weight_kg", None)  # re-picked for the right gender
        elif husband and not wife and p.get("gender") == "male" and not MALE_CLUES.search(own.lower()):
            p["gender"] = "female"
            p.pop("height_cm", None); p.pop("weight_kg", None)
    if NEWBORN.match(str(p.get("age") or "")):
        p["age"] = "2 weeks"
    lay = " ".join(f["lay"] for f in case["facts"] if f["category"] != "family history")
    age = _age_number(p.get("age"))
    if str(case.get("speaker", "patient")).strip().lower() != "patient" and (age is None or age >= 16):
        if len(FIRST_PERSON.findall(lay)) >= 3 and not THIRD_PERSON.search(lay):
            case["speaker"] = "patient"
    if str(case.get("speaker", "patient")).strip().lower() == "patient" and age is not None and age < 16 \
            and (OWN_WORK.search(lay) or OWN_WORK.search(_patient_lines(case))):
        p["age"] = None  # e.g. an actor's made-up date of birth: someone who goes to work is an adult; refilled below


# Neutral history defaults for categories the source never covered. Only everyday answers that can't change
# the clinical picture, and only where nothing in the case (or its diagnosis) says otherwise.
CHRONIC_DX = re.compile(r"copd|chronic|asthma|heart failure|arthritis|diabet|hypertension|kidney|renal|epilep|"
                        r"cancer|carcinoma|lymphoma|leuk|sclerosis|parkinson|dementia|crohn|colitis|thyroid|"
                        r"fibrosis|sarcoid|bronchiectasis|lupus|psoria|myasthenia|gout|cirrhosis|hepatitis|hiv|"
                        r"schizo|bipolar|personality disorder|depress|anxiety", re.I)
NEEDS_MEDICINE = re.compile(r"asthma|copd|diabet|hypertension|blood pressure|epilep|thyroid|heart|angina|"
                            r"inhaler|insulin|warfarin|statin|cholesterol|depress|anxiety|arthritis|contracept", re.I)
MEDICINE_WORDS = re.compile(r"medic|tablet|pill|inhaler|drug|prescri|dose|mg\b|ibuprofen|paracetamol|"
                            r"acetaminophen|antibiotic|cream|spray|injection|vitamin", re.I)
SMOKING_DX = re.compile(r"copd|chronic obstructive|lung cancer|lung tumou?r|emphysema|bronchitis|myocardial|"
                        r"heart attack|cardiac|angina|stroke|\bcva\b|\btia\b|peripheral arter|stenosis|"
                        r"buerger|peptic|bladder cancer|pancrea", re.I)
ALCOHOL_DX = re.compile(r"liver|hepat|cirrhosis|pancrea|gout|gastritis|ulcer|alcohol|varice|atrial fib", re.I)
CONCERNS = ["Worried it might be something serious.", "Worried that it isn't getting better.",
            "Concerned about how it is affecting daily life.", "Worried it could get worse if left."]
CONCERN_LAY = {
    "Worried it might be something serious.": "I suppose I'm just worried it might be something serious.",
    "Worried that it isn't getting better.": "It's just not getting any better, and that's starting to worry me.",
    "Concerned about how it is affecting daily life.": "It's really getting in the way of everyday things, that's what bothers me.",
    "Worried it could get worse if left.": "I didn't want to leave it and have it get worse.",
}
EXPECTATIONS = {
    "Wants to know what is causing it.": "I'd just like to know what's causing it.",
    "Hoping for something to make it better.": "I'm hoping there's something you can give me to help.",
    "Wants reassurance that it is nothing serious.": "Mostly I'd like to hear it's nothing serious.",
    "Wants to know whether any tests are needed.": "I wanted to see if I need any tests or anything.",
}


def _has(case, category):
    return any(f["category"] == category for f in case["facts"])


def _add(case, fid, category, clinical, lay):
    ids = {f.get("id") for f in case["facts"]}
    if fid in ids:
        return
    case["facts"].append({"id": fid, "category": category, "clinical": f"{clinical} (default: not covered in the source).",
                          "lay": lay, "importance": "supporting", "generated": True})


def fill_history(case, rng):
    """Neutral defaults for history the source never covered. Returns the categories filled."""
    if str(case.get("speaker", "patient")).strip().lower() != "patient":
        return []  # a carer speaks about someone else: leave their history alone
    dx, text, filled = str(case.get("diagnosis") or ""), _text(case), []
    age = _age_number(case["patient"].get("age")) or 40
    if not _has(case, "family history"):
        _add(case, "fh_none_known", "family history", "No known family history of significant illness",
             rng.choice(["Not that I know of, no. Nothing really runs in the family.",
                         "No, nothing like that in the family as far as I know.",
                         "Not really, my family's been fairly healthy."]))
        filled.append("family_history")
    if not _has(case, "past medical history") and not CHRONIC_DX.search(dx):
        _add(case, "pmh_none_known", "past medical history", "No significant past medical history",
             rng.choice(["No, I've always been pretty healthy.", "Nothing really, I'm usually fine.",
                         "No, nothing major."]))
        filled.append("past_medical_history")
    if (not _has(case, "medication") and not MEDICINE_WORDS.search(text)
            and not NEEDS_MEDICINE.search(dx + " " + text)):
        _add(case, "medication_none", "medication", "No regular medication",
             rng.choice(["No, I don't take anything regularly.", "No regular medicines, no.",
                         "Nothing regularly, no."]))
        filled.append("medication")
    if not re.search(r"smok|cigar|tobacco|vap", text) and not SMOKING_DX.search(dx):
        _add(case, "non_smoker", "social history", "Non-smoker",
             rng.choice(["No, I don't smoke.", "No, never smoked.", "I don't, no."]))
        filled.append("smoking")
    if not re.search(r"alcohol|drink|beer|wine|pint|units", text) and not ALCOHOL_DX.search(dx):
        _add(case, "alcohol_occasional", "social history", "Drinks alcohol occasionally, within limits",
             rng.choice(["Just the odd drink at the weekend.", "Not much, maybe a glass of wine now and then.",
                         "Only socially, now and again."]))
        filled.append("alcohol")
    if not re.search(r"\blive|living|lives|flat|apartment|house|home", text):
        living = ("Lives with parents", "I still live with my parents.") if age < 23 else \
            ("Lives with spouse", "I live with my husband." if case["patient"].get("gender") == "female"
             else "I live with my wife.") if age >= 70 else \
            rng.choice([("Lives with partner", "I live with my partner."), ("Lives alone", "I live on my own."),
                        ("Lives with partner and children", "I live with my partner and the kids.")])
        _add(case, "living_situation", "social history", living[0], living[1])
        filled.append("living")
    if not _has(case, "ideas, concerns, expectations"):
        concern = rng.choice(CONCERNS)
        expectation = rng.choice(list(EXPECTATIONS))
        _add(case, "ice_concern", "ideas, concerns, expectations", concern, CONCERN_LAY[concern])
        _add(case, "ice_expectation", "ideas, concerns, expectations", expectation, EXPECTATIONS[expectation])
        filled.append("ice")
    return filled


# Condition-related background for a FEW cases (CLINICAL_SHARE of those it fits; the rest stay neutral).
# Standard textbook risk factors and treatments for the diagnosis, only where the source says nothing.
# diagnosis pattern -> [(kind, id, clinical, lay)]; kind: medication / smoking / alcohol / family / pmh
CLINICAL_SHARE = 0.25
CLINICAL = [
    (r"copd|chronic obstructive|chronic bronchitis|emphysema", [
        ("smoking", "ex_smoker", "Ex-smoker, about 30 pack-years; stopped two years ago",
         "I used to smoke, about a pack a day for thirty years. I stopped a couple of years ago."),
        ("medication", "copd_inhalers", "Salbutamol reliever inhaler as needed; tiotropium inhaler once daily",
         "I've got my blue inhaler for when I'm puffed, and another one I take every morning.")]),
    (r"asthma", [
        ("medication", "asthma_inhalers", "Salbutamol (blue) reliever as needed; beclometasone (brown) preventer twice daily",
         "I've got the blue one for when it's bad, and a brown one I'm meant to take morning and night... I forget that one a lot."),
        ("family", "fh_atopy", "Mother has hay fever and eczema", "My mum's got hay fever and eczema, if that matters.")]),
    (r"heart failure", [
        ("medication", "hf_meds", "Furosemide 40 mg each morning; ramipril; bisoprolol",
         "A water tablet in the morning, and a couple of heart tablets... ramipril and bisoprolol, I think.")]),
    (r"myocardial infarction|acute cardiac event|heart attack", [
        ("smoking", "smoker", "Smokes about 15 cigarettes a day", "Yeah, about fifteen a day. I know, I know."),
        ("family", "fh_mi", "Father had a heart attack in his fifties", "My dad had a heart attack, in his fifties I think."),
        ("medication", "bp_tablet", "Amlodipine 5 mg daily for high blood pressure", "Just a blood pressure tablet, amlodipine.")]),
    (r"\bcva\b|stroke|\btia\b", [
        ("pmh", "pmh_hypertension", "High blood pressure for several years", "I've had high blood pressure for a few years."),
        ("medication", "bp_tablet", "Amlodipine 5 mg daily", "I take amlodipine for my blood pressure.")]),
    (r"lung cancer|lung tumou?r", [
        ("smoking", "smoker", "Smoker, about 40 pack-years", "I've smoked since I was a teenager, about a pack a day.")]),
    (r"pulmonary embol|deep vein thrombosis", [
        ("medication", "ocp", "Combined oral contraceptive pill", "Just the pill.")]),
    (r"osteoarthritis", [
        ("medication", "oa_analgesia", "Paracetamol and ibuprofen gel as needed",
         "Paracetamol when it's bad, and some ibuprofen gel.")]),
    (r"\bgout", [
        ("alcohol", "alcohol_beer", "Drinks about 4 pints of beer most weekends", "A few pints at the weekend, maybe four.")]),
    (r"migraine", [
        ("family", "fh_migraine", "Mother also has migraines", "My mum gets migraines too.")]),
    (r"peptic ulcer|gastric ulcer", [
        ("medication", "nsaid", "Ibuprofen 400 mg most days for back pain", "I take ibuprofen most days for my back.")]),
]
# what each kind replaces (our own neutral default) and what in the SOURCE facts blocks it
KIND = {
    "medication": ("medication", "medication_none", r"medic|tablet|pill|inhaler|drug|prescri|mg\b|ibuprofen|paracetamol"),
    "smoking": ("social history", "non_smoker", r"smok|cigar|tobacco|vap"),
    "alcohol": ("social history", "alcohol_occasional", r"alcohol|drink|beer|wine|pint"),
    "family": ("family history", "fh_none_known", r"."),
    "pmh": ("past medical history", "pmh_none_known", r"."),
}


def fill_clinical(case, rng):
    """For about CLINICAL_SHARE of the cases a rule fits: condition-related background. Returns ids added."""
    if str(case.get("speaker", "patient")).strip().lower() != "patient" or is_child(case) \
            or rng.random() >= CLINICAL_SHARE:
        return []
    dx = str(case.get("diagnosis") or "")
    rule = next((items for pattern, items in CLINICAL if re.search(pattern, dx, re.I)), None)
    if not rule:
        return []
    p, added = case["patient"], []
    age = _age_number(p.get("age"))
    age = 40 if age is None else age
    source = [f for f in case["facts"] if not f.get("generated")]
    for kind, fid, clinical, lay in rule:
        category, neutral_id, blocker = KIND[kind]
        if fid == "ocp" and not (str(p.get("gender")) == "female" and 18 <= age <= 45):
            continue
        in_source = [f for f in source if f["category"] == category] if kind in ("family", "pmh", "medication") else []
        if in_source or any(re.search(blocker, f"{f['clinical']} {f['lay']}", re.I) for f in source
                            if kind in ("smoking", "alcohol", "medication")):
            continue  # the recording covers it: never override
        case["facts"] = [f for f in case["facts"] if f.get("id") != neutral_id]
        if fid not in {f.get("id") for f in case["facts"]}:
            case["facts"].append({"id": fid, "category": category, "clinical": f"{clinical} (added: not covered in the source).",
                                  "lay": lay, "importance": "supporting", "generated": True})
            added.append(fid)
    return added


# ---- body, occupation, medication: every patient gets the same fields, no empty values ----
UNDERWEIGHT_DX = re.compile(r"tubercul|cancer|carcinoma|lymphoma|leuk|anorex|malabsor|crohn|hiv|hyperthyroid|"
                            r"cachex|coeliac|celiac|myeloma", re.I)
OVERWEIGHT_DX = re.compile(r"gout|sleep apno|type 2 diabet|knee osteoarth|osteoarthritis|heart failure|"
                           r"hypertension|polycystic ovar|fatty liver|deep vein|gallstone|cholecyst|reflux", re.I)
DESK = re.compile(r"desk|computer|office|from home|laptop|admin|accounts?", re.I)
MANUAL = re.compile(r"lift|building|construction|warehouse|labour|labor|farm|lorry|truck|factory|carry", re.I)
DESK_JOBS = ["office administrator", "accountant", "software developer", "graphic designer", "sales manager", "receptionist"]
MANUAL_JOBS = ["construction worker", "warehouse worker", "electrician", "mechanic", "cleaner", "delivery driver"]
STATED_JOB = re.compile(r"\bI(?:'m| am) an? ([a-z]+(?: [a-z]+)?)\b(?= at| in|[.,]|$)|\bI work as an? ([a-z]+(?: [a-z]+)?)", re.I)
NOT_JOBS = {"bit", "little", "lot", "smoker", "non", "patient", "mother", "father", "mum", "dad", "student nurse"}


def pick_any_occupation(case, rng):
    """An occupation for every patient (fill_case's pick_occupation leaves out those whose facts talk about
    work): the job stated in the facts, else one fitting the clues (desk / manual / retired / student)."""
    age = _age_number(case["patient"].get("age"))
    if age is not None and age < 16:
        return "baby, at home" if age < 3 else "nursery" if age < 5 else "school pupil"
    lay = " ".join(f["lay"] for f in case["facts"] if not f.get("generated"))
    for m in STATED_JOB.finditer(lay):
        job = (m.group(1) or m.group(2)).lower()
        if job.split()[0] not in NOT_JOBS and not re.search(r"ing$|ed$", job.split()[-1]):
            return job
    if re.search(r"\bretired\b", lay, re.I) or (age and age >= 67):
        return "retired"
    if re.search(r"\b(university|college|student)\b", lay, re.I) and (age or 20) < 30:
        return "university student"
    if DESK.search(lay):
        return rng.choice(DESK_JOBS)
    if MANUAL.search(lay):
        return rng.choice(MANUAL_JOBS)
    return rng.choice(JOBS)


def _age_months(p):
    text = str(p.get("age_text") or p.get("age") or "")
    n = _age_number(text) if not re.search(r"month|week|day", text, re.I) else None
    m = re.search(r"(\d+(?:\.\d+)?)\s*(month|week|day)", text, re.I)
    if m:
        v = float(m.group(1))
        return v if m.group(2).lower().startswith("month") else v / 4.3 if m.group(2).lower().startswith("week") else v / 30
    return (n or 0) * 12


def body_from_text(text):
    """A weight or height the case states ("I weigh about 130 pounds", "5 foot 6"), in kg / cm."""
    out = {}
    m = re.search(r"\bweigh(?:s|ing)?\s+(?:about |around |approximately |roughly )?(\d+(?:\.\d+)?)\s*(kg|kilo\w*|pounds|lbs?|stone)", text, re.I) \
        or re.search(r"\bweight (?:is|of) (?:about |around |approximately )?(\d+(?:\.\d+)?)\s*(kg|kilo\w*|pounds|lbs?|stone)", text, re.I)
    if m:
        n, unit = float(m.group(1)), m.group(2).lower()
        kg = n if unit.startswith("k") else n * 0.4536 if unit.startswith(("p", "l")) else n * 6.35
        if 30 <= kg <= 250:
            out["weight_kg"] = round(kg)
    for sentence in re.split(r"[.!?]", text):
        if not re.search(r"\btall\b|\bheight\b", sentence, re.I):
            continue  # a height only counts when the sentence is about height ("my right foot" is not)
        ft = re.search(r"(\d)\s*(?:foot|feet|ft|')\s*(\d{1,2})?", sentence, re.I)
        cm = re.search(r"(\d{3})\s*(?:cm|centimet)", sentence, re.I)
        value = int(cm.group(1)) if cm else round(int(ft.group(1)) * 30.48 + int(ft.group(2) or 0) * 2.54) if ft else None
        if value and 140 <= value <= 210:
            out["height_cm"] = value
            break
    return out


def pick_body(case, rng):
    """Height (cm), weight (kg) and handedness that fit gender, age and the condition."""
    p = case["patient"]
    age = _age_number(p.get("age"))
    age = 40 if age is None else age
    female = str(p.get("gender", "")).startswith("f")
    if age < 16:  # children: rough growth-chart values (WHO / CDC medians, +-1 SD)
        months = _age_months(p)
        if months < 12:
            height = round(50 + 2.1 * months + rng.uniform(-2, 2))
            weight = round(3.4 + 0.6 * months + rng.uniform(-0.6, 0.6), 1)
            return {"height_cm": int(height), "weight_kg": weight, "handedness": "not yet clear"}
        height = round(76 + 6.2 * (age - 1) + rng.uniform(-4, 4))
        bmi = rng.uniform(15, 18.5)
    else:
        height = round(rng.gauss(163 if female else 176, 6.5 if female else 7))
        if age >= 70:
            height -= rng.randint(2, 4)
        height = max(145 if female else 155, min(185 if female else 200, height))
        dx = str(case.get("diagnosis") or "")
        own = " ".join(f"{f['clinical']} {f['lay']}" for f in case["facts"]  # what the case says about THIS person
                       if not f.get("generated") and f["category"] != "family history"
                       and not re.search(r"birth weight|born|at birth", f["clinical"], re.I))
        stated = body_from_text(own)
        if stated.get("height_cm"):
            height = stated["height_cm"]
        losing = re.search(r"weight loss|lost (about |around |some |a lot of |\d+ ?\w+ (of )?)?weight|losing weight|"
                           r"\blost \d", own, re.I) and not re.search(r"no (recent |unintentional )?weight loss|denies weight loss", own, re.I)
        gaining = re.search(r"weight gain|gained (about |some )?(weight|\d)|put on (some |probably )?weight", own, re.I) \
            and not re.search(r"no (recent )?weight gain", own, re.I)
        if stated.get("weight_kg"):
            bmi = stated["weight_kg"] / (height / 100) ** 2
        elif re.search(r"morbid(ly)? obes|class (3|iii) obes|severe obes", own, re.I):
            bmi = rng.uniform(40.0, 45.0)
        elif re.search(r"class (2|ii) obes", own, re.I):
            bmi = rng.uniform(35.0, 39.5)
        elif re.search(r"\bobes(e|ity)\b", own, re.I) and not re.search(r"\b(not|no) obes", own, re.I):
            bmi = rng.uniform(30.5, 36.0)
        elif re.search(r"overweight|high bmi|heavy\b|carrying (a bit of |some )?(extra )?weight", own, re.I):
            bmi = rng.uniform(26.5, 29.8)
        elif re.search(r"underweight|\bthin\b|skinny|malnourish|cachex", own, re.I):
            bmi = rng.uniform(16.5, 18.4)
        elif gaining:
            bmi = rng.uniform(25.0, 30.0)
        elif UNDERWEIGHT_DX.search(dx) or losing:
            bmi = rng.uniform(18.5, 21.5)
        elif OVERWEIGHT_DX.search(dx):
            bmi = rng.uniform(27.5, 34.0)
        else:
            bmi = rng.uniform(20.5, 29.0)
    weight = round(bmi * (height / 100) ** 2, 1 if age < 16 else None)
    weight = int(weight) if age >= 16 else weight
    hand = "not yet clear" if age < 4 else "left" if rng.random() < 0.1 else "right"
    if age >= 4 and re.search(r"left[- ]handed", " ".join(f["lay"] + " " + f["clinical"] for f in case["facts"]), re.I):
        hand = "left"
    elif age >= 4 and re.search(r"right[- ]handed", " ".join(f["lay"] + " " + f["clinical"] for f in case["facts"]), re.I):
        hand = "right"
    return {"height_cm": int(height), "weight_kg": weight, "handedness": hand}


# Standard regular medicines for an ESTABLISHED long-term condition (diagnosis or past history).
REGULAR_MEDS = [
    (r"asthma", "Salbutamol (blue) reliever inhaler as needed; beclometasone (brown) preventer inhaler twice daily",
     "I've got my blue inhaler, and a brown one I'm meant to take every day."),
    (r"copd|chronic obstructive|emphysema|chronic bronchitis", "Salbutamol inhaler as needed; tiotropium inhaler once daily",
     "A blue inhaler for when I'm short of breath, and another one every morning."),
    (r"heart failure", "Furosemide 40 mg each morning; ramipril; bisoprolol",
     "A water tablet in the morning and a couple of heart tablets, ramipril and bisoprolol."),
    (r"type 1 diabet", "Insulin (basal-bolus)", "Insulin injections for my type 1 diabetes."),
    (r"(?<!type 1 )diabet", "Metformin 500 mg twice daily", "Metformin, twice a day, for my diabetes."),
    (r"hypertension|high blood pressure", "Amlodipine 5 mg daily", "Amlodipine for my blood pressure."),
    (r"hypothyroid|underactive thyroid", "Levothyroxine 100 micrograms daily", "Levothyroxine for my thyroid."),
    (r"epilep", "Levetiracetam 500 mg twice daily", "Levetiracetam, twice a day, for my epilepsy."),
    (r"atrial fibrillation", "Apixaban 5 mg twice daily; bisoprolol", "A blood thinner, apixaban, and bisoprolol."),
    (r"rheumatoid", "Methotrexate weekly with folic acid", "Methotrexate once a week, and folic acid."),
    (r"gout", "Allopurinol 100 mg daily", "Allopurinol every day."),
]
ESTABLISHED = re.compile(r"exacerbation|flare|chronic|copd|heart failure|known|history of", re.I)


def pick_medication(case):
    """(clinical, lay) for a case with no medication information at all."""
    dx = str(case.get("diagnosis") or "")
    pmh = " ".join(f["clinical"] for f in case["facts"] if f["category"] == "past medical history"
                   and not f.get("generated") and not re.match(r"\s*(no|denies|nil|none)\b", f["clinical"], re.I))
    pmh = re.sub(r"diet-controlled[^.;,]*", "", pmh, flags=re.I)  # diet-controlled diabetes: no tablets
    found, seen = [], set()
    for pattern, clinical, lay in REGULAR_MEDS:
        if (re.search(pattern, pmh, re.I) or (re.search(pattern, dx, re.I) and ESTABLISHED.search(dx))) \
                and clinical not in seen and not (pattern.startswith("(?<!") and "type 1 diabet" in pmh.lower()):
            seen.add(clinical)
            found.append((clinical, lay))
    if not found:
        return "No regular medication", "No, I don't take anything regularly."
    return "; ".join(c for c, _ in found), " And ".join(l for _, l in found)


def fill_profile(case, rng):
    """Same fields for every patient: occupation, height, weight, handedness, and a medication fact."""
    p, done = case["patient"], []
    if not p.get("occupation"):
        p["occupation"] = pick_any_occupation(case, rng)
        done.append("occupation")
    if not all(p.get(k) for k in ("height_cm", "weight_kg", "handedness")):
        p.update({k: v for k, v in pick_body(case, rng).items() if not p.get(k)})
        done.append("body")
    source = [f for f in case["facts"] if not f.get("generated")]
    has_med = any(f["category"] == "medication" for f in case["facts"]) or any(
        re.search(r"medic|tablet|pill|inhaler|prescri|\bmg\b|ibuprofen|paracetamol|antibiotic|insulin|"
                  r"treated with|managed with|controlled with (?!diet)|\btak(es|ing)\b|\bon \w+(ine|ol|pril|sartan|statin|ide|one|in)\b",
                  f"{f['clinical']} {f['lay']}", re.I) for f in source)
    if not has_med and is_child(case):
        w = _pron(case)
        asthma = re.search(r"asthma", str(case.get("diagnosis") or "") + " " + _text(case), re.I) and \
            ESTABLISHED.search(str(case.get("diagnosis") or ""))
        clinical, lay = (("Salbutamol (blue) reliever inhaler as needed", "{He} has a blue inhaler for when it's bad.")
                         if asthma else ("No regular medication", "No, {he} doesn't take anything regularly."))
        case["facts"].append({"id": "regular_medication", "category": "medication",
                              "clinical": f"{clinical} (added: not covered in the source).", "lay": lay.format(**w),
                              "importance": "supporting", "generated": True})
        done.append("medication")
    elif not has_med:
        clinical, lay = pick_medication(case)
        case["facts"].append({"id": "regular_medication", "category": "medication",
                              "clinical": f"{clinical} (added: not covered in the source).", "lay": lay,
                              "importance": "supporting", "generated": True})
        done.append("medication")
    # Every history area gets its own fact. Where the case already talks about it elsewhere (a medicine in the
    # presenting complaint, "no allergies" among the negatives), the added fact says "other", so it can't contradict.
    others = {
        "medication": ("other_medication", "No other regular medication besides any mentioned",
                       "Nothing else regularly, apart from what I've said."),
        "allergies": ("other_allergies", "No other known allergies besides any mentioned",
                      "No other allergies that I know of."),
        "past medical history": ("other_pmh", "No other significant past medical history",
                                 "Nothing else major, no."),
        "social history": ("other_social", "Non-smoker; drinks occasionally", "I don't smoke, and I only drink now and then."),
    }
    if is_child(case):
        others["medication"] = (others["medication"][0], others["medication"][1], "Nothing else regularly, no.")
        others["social history"] = ("other_social", "No smokers at home", "No, nobody smokes at home.")
    for category, (fid, clinical, lay) in others.items():
        if not any(f["category"] == category for f in case["facts"]):
            if category == "social history" and re.search(r"smok|alcohol|drink", _text(case)):
                clinical, lay = "No further social history of note", "Nothing much else to say really."
            case["facts"].append({"id": fid, "category": category,
                                  "clinical": f"{clinical} (added: not covered in the source).", "lay": lay,
                                  "importance": "supporting", "generated": True})
            done.append(category.split()[0])
    return done


# ---- children (under 16): a parent answers for them ----
def is_child(case):
    age = _age_number(case["patient"].get("age"))
    return age is not None and age < 16


def _pron(case):
    female = str(case["patient"].get("gender", "")).startswith("f")
    return {"he": "she" if female else "he", "He": "She" if female else "He", "his": "her" if female else "his",
            "him": "her" if female else "him", "His": "Her" if female else "His"}


def make_parent(case, rng):
    """The parent who brings the child: speaker and a profile (name, gender, age, job). Returns True if added."""
    lay = " ".join(f["lay"] for f in case["facts"] if not f.get("generated"))
    says = "male" if re.search(r"\bmy wife\b", lay, re.I) else "female" if re.search(r"\bmy husband\b", lay, re.I) else None
    carer = case.get("carer")
    if carer and (not says or carer["gender"] == says):
        return False
    if carer:  # the parent's own words show the extraction picked the wrong parent: swap, keep the age and job
        case["speaker"] = f"{'father' if says == 'male' else 'mother'} of the patient"
        carer.update(relation="father" if says == "male" else "mother", gender=says,
                     name=rng.choice([n for n in NAMES[says] if n != case["patient"].get("name")]))
        return True
    speaker = str(case.get("speaker", "patient")).lower()
    if says:
        gender = says
    elif re.search(r"\b(father|dad)\b", speaker):
        gender = "male"
    elif re.search(r"\b(mother|mum|mom)\b", speaker):
        gender = "female"
    else:
        gender = "female" if rng.random() < 0.6 else "male"
    if speaker == "patient" or says or not re.search(r"mother|father|mum|mom|dad|parent|carer|guardian", speaker):
        case["speaker"] = f"{'mother' if gender == 'female' else 'father'} of the patient"
    child_age = _age_number(case["patient"].get("age")) or 0
    name = rng.choice([n for n in NAMES[gender] if n != case["patient"].get("name")])
    case["carer"] = {"name": name, "relation": "mother" if gender == "female" else "father", "gender": gender,
                     "age": max(20, min(56, child_age + rng.randint(22, 38))), "occupation": rng.choice(JOBS)}
    return True


CHILD_CHRONIC = re.compile(r"asthma|epilep|diabet|cystic fibrosis|eczema|sickle|congenital|cerebral palsy|"
                           r"down syndrome|autis|adhd", re.I)


def fill_child_history(case, rng):
    """Everyday background for a child, said by the parent in the third person. Returns areas filled."""
    w, text, filled = _pron(case), _text(case), []
    age = _age_number(case["patient"].get("age")) or 0
    dx = str(case.get("diagnosis") or "")

    def add(fid, category, clinical, lay):
        _add(case, fid, category, clinical, lay.format(**w))
        filled.append(fid)
    if not _has(case, "family history"):
        add("fh_none_known", "family history", "No known family history of significant illness",
            rng.choice(["Not that we know of, no. Nothing really runs in the family.",
                        "No, nothing like that in the family as far as I know."]))
    if not _has(case, "past medical history") and not CHILD_CHRONIC.search(dx):
        add("pmh_none_known", "past medical history", "Born at term without complications; otherwise healthy",
            "{He} was born on time, no problems, and {he}'s been healthy really.")
    if not re.search(r"immunis|immuniz|vaccin|jabs?\b", text):
        add("immunisations", "past medical history", "Immunisations up to date",
            "Yes, all {his} jabs are up to date.")
    if not re.search(r"smok", text):
        add("no_smoking_home", "social history", "No smokers at home", "No, nobody smokes at home.")
    if not re.search(r"\blive|living|lives|home", text):
        add("living_situation", "social history", "Lives at home with parents", "{He} lives at home with us.")
    if age >= 3 and not re.search(r"school|nursery|daycare|day care|kindergarten", text):
        add("school", "social history", "Attends nursery" if age < 5 else "Attends school",
            ("{He} goes to nursery a few days a week." if age < 5 else "{He}'s at school, doing fine there."))
    if not _has(case, "ideas, concerns, expectations"):
        add("ice_concern", "ideas, concerns, expectations", "Parent worried it might be something serious",
            rng.choice(["I'm just worried it might be something serious.", "It's not like {him}, and that's what worries me."]))
        add("ice_expectation", "ideas, concerns, expectations", "Parent wants to know what is causing it and how to help",
            rng.choice(["I'd just like to know what's causing it and how to help {him}.",
                        "I want to make sure {he}'s going to be okay."]))
    return filled


LONG_TERM = re.compile(r"\b(diabet\w*|hypertension|high blood pressure|high cholesterol|asthma|copd|epilep\w*|"
                       r"heart failure|angina|atrial fibrillation|hypothyroid\w*|arthritis|kidney disease|cancer)\b", re.I)


def soften_defaults(case):
    """'Always healthy' / 'no regular medication' added by us must not deny an illness the case mentions anywhere:
    then they say 'nothing else, apart from what I've mentioned'."""
    if is_child(case):
        return
    positive = " ".join(f["clinical"] for f in case["facts"] if not f.get("generated")
                        and f["category"] not in ("family history", "negatives")
                        and not re.match(r"\s*(no|not|never|denies|nil|none|without)\b", f["clinical"], re.I))
    if not LONG_TERM.search(positive):
        return
    for f in case["facts"]:
        if f.get("id") == "pmh_none_known":
            f["clinical"] = "No other significant past medical history (default: not covered in the source)."
            f["lay"] = "Nothing else major, apart from what I've mentioned."
        if f.get("id") == "regular_medication" and f["clinical"].startswith("No regular"):
            f["clinical"] = "No other regular medication besides any mentioned (added: not covered in the source)."
            f["lay"] = "Nothing else regularly, apart from what I've said."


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
    wrong_gender = str(p.get("name") or "").split(" ")[0] in NAMES["male" if str(p.get("gender", "")).lower().startswith("f") else "female"]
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
    if is_child(case) and make_parent(case, random.Random(f"parent:{case['case_id']}")):
        generated["carer"] = True
        filled.append("carer")
    if is_child(case) and not generated.get("history"):
        history = fill_child_history(case, random.Random(f"history:{case['case_id']}"))
        if history:
            generated["history"] = history
            filled.append("history")
    if not generated.get("history"):  # once filled, left alone (idempotent)
        history = fill_history(case, random.Random(f"history:{case['case_id']}"))
        if history:
            generated["history"] = history
            filled.append("history")
    if "clinical_background" not in generated:  # decided once per case (idempotent)
        generated["clinical_background"] = fill_clinical(case, random.Random(f"clinical:{case['case_id']}"))
        if generated["clinical_background"]:
            filled.append("clinical")
    soften_defaults(case)
    profile = fill_profile(case, random.Random(f"profile:{case['case_id']}"))
    soften_defaults(case)  # also covers a medication fact added just now
    if profile:
        generated["profile"] = sorted(set(generated.get("profile", []) + profile))
        filled.append("profile")
    if not generated:
        case.pop("generated")
    return filled


def main():
    paths = sorted(p for d in CASE_DIRS for p in (ROOT / "cases" / d).glob("*.json"))
    cases = {p: json.loads(p.read_text()) for p in paths}
    ages_by_dx = known_ages_by_diagnosis(cases.values())
    counts = {"gender": 0, "name": 0, "age": 0, "occupation": 0, "allergies": 0, "history": 0, "clinical": 0, "profile": 0, "carer": 0}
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
