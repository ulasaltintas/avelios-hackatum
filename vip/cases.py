"""Loading and validating case files and personalities.

Case format (same as the text-prototype branch, plus optional fields):
  case_id, diagnosis, patient{name, age, gender, occupation?}, opening_line,
  facts[{id, category, clinical, lay, importance?, keywords?, source_quote?, generated?}],
  source?, source_transcript?, reviewed?, speaker?, specialty?, generated?

Dataset cases (cases/fareez|primock57|agentclinic, from scripts/extract_cases.py) store age as text
("52 years", "3 months") and may name a carer as the speaker ("mother of the patient");
normalize_dataset_case() turns them into the format above when they are loaded.
"""
from __future__ import annotations

import json
from pathlib import Path

import re

from .config import ROOT

CASE_DIRS = [ROOT / "cases", ROOT / "cases" / "generated"]
# Real-interview cases, one folder per dataset (see scripts/extract_cases.py).
DATASETS = ["fareez", "primock57", "agentclinic", "teacher"]  # teacher: the Patient Constructor
DATASET_DIRS = [ROOT / "cases" / d for d in DATASETS]
PERSONA_DIR = ROOT / "personas"

CATEGORIES = [
    "presenting complaint",
    "negatives",
    "past medical history",
    "medication",
    "allergies",
    "family history",
    "social history",
    "ideas, concerns, expectations",
]


class CaseError(ValueError):
    pass


def validate_case(case: dict) -> list[str]:
    errors = []
    for key in ("case_id", "patient", "opening_line", "facts"):
        if key not in case:
            errors.append(f"missing '{key}'")
    patient = case.get("patient", {})
    if not isinstance(patient, dict):
        errors.append("patient must be an object")
        patient = {}
    for key in ("name", "gender"):
        if not isinstance(patient.get(key), str) or not patient.get(key, "").strip():
            errors.append(f"patient missing '{key}'")
    if patient.get("occupation") is not None and not isinstance(patient.get("occupation"), str):
        errors.append("patient.occupation must be text")  # may be empty: babies, unknown jobs
    if not isinstance(patient.get("age"), int) or isinstance(patient.get("age"), bool):
        errors.append("patient.age must be a whole number")
    if "opening_line" in case and (not isinstance(case["opening_line"], str) or not case["opening_line"].strip()):
        errors.append("opening_line must not be empty")
    facts = case.get("facts", [])
    if not isinstance(facts, list) or not facts:
        errors.append("facts must be a non-empty list")
        facts = []
    seen = set()
    for i, fact in enumerate(facts):
        if not isinstance(fact, dict):
            errors.append(f"fact {i} must be an object")
            continue
        for key in ("id", "category", "clinical", "lay"):
            if not isinstance(fact.get(key), str) or not fact.get(key).strip():
                errors.append(f"fact {i} missing '{key}'")
        if fact.get("id") in seen:
            errors.append(f"duplicate fact id '{fact.get('id')}'")
        seen.add(fact.get("id"))
        if fact.get("category") and fact["category"] not in CATEGORIES:
            errors.append(f"fact '{fact.get('id')}' has unknown category '{fact['category']}'")
        if fact.get("importance", "supporting") not in ("key", "supporting"):
            errors.append(f"fact '{fact.get('id')}' importance must be 'key' or 'supporting'")
    return errors


def validate_persona(persona: dict) -> list[str]:
    return [f"missing '{k}'" for k in ("persona_id", "description", "speaking_style") if not persona.get(k)]


def _load(path: Path, validator) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    errors = validator(data)
    if errors:
        raise CaseError(f"{path.name}: " + "; ".join(errors))
    return data


def load_case(path: Path) -> dict:
    return _load(Path(path), validate_case)


def load_persona(path: Path) -> dict:
    return _load(Path(path), validate_persona)


def list_cases(dirs: list[Path] = CASE_DIRS) -> dict[str, dict]:
    cases = {}
    for directory in dirs:
        for path in sorted(Path(directory).glob("*.json")):
            try:
                case = load_case(path)
            except (CaseError, ValueError, OSError) as err:  # one broken file must not stop the server
                print(f"Skipping case file {path.name}: {err}")
                continue
            case["_generated"] = directory.name == "generated"
            cases[case["case_id"]] = case
    return cases


# Dataset "specialty" ids (as tagged by extract_cases.py) -> areas of medicine on the setup screen
# (vip/generator.py SPECIALTIES). Fareez cases have no tag: their id prefix says it (RES0001).
SPECIALTY_MAP = {"respiratory": "respiratory", "cardiology": "cardiovascular", "gastro": "gastrointestinal",
                 "msk": "musculoskeletal", "neurology": "neurological", "psychiatry": "mental_health",
                 "endocrine": "endocrine", "infectious": "infection_ent"}
PREFIX_SPECIALTY = {"RES": "respiratory", "CAR": "cardiovascular", "GAS": "gastrointestinal",
                    "MSK": "musculoskeletal"}


_DX_GENERIC = set("""acute chronic syndrome disease disorder infection infections viral bacterial exacerbation type
primary secondary mild moderate severe upper lower tract with without and the due possible suspected probable left
right early late recurrent common simple benign stable unstable new onset related induced history
pain ache aches headache chest knee back hip neck shoulder wrist ankle sore throat breath breathing shortness
difficulty cough fever rash abdominal abdomen nausea vomiting""".split())  # symptom words: a symptom is no secret


def diagnosis_terms(diagnosis: str) -> list[str]:
    """The words that name a diagnosis ("type 2 diabetes" -> ["diabetes"], "acute coronary syndrome" ->
    ["coronary"]), for checking whether a case mentions it."""
    words = re.findall(r"[a-z]+", str(diagnosis or "").lower())
    return [w for w in dict.fromkeys(words) if len(w) >= 4 and w not in _DX_GENERIC]


def mentions_diagnosis(text: str, diagnosis: str) -> bool:
    terms = diagnosis_terms(diagnosis)
    return bool(terms) and all(re.search(rf"\b{re.escape(t[:6])}", text, re.I) for t in terms[:2])


def diagnosis_known(case: dict) -> bool:
    """Has the patient already been told their diagnosis? (a teacher's "diagnosed with ...", or a past-illness
    fact naming it, e.g. "asthma" in an asthma exacerbation)"""
    if case.get("diagnosis_known"):
        return True
    dx = case.get("diagnosis") or ""
    return any(f["category"] == "past medical history" and not re.match(r"\s*(no|not|never|denies|nil|none)\b",
               f["clinical"], re.I) and mentions_diagnosis(f"{f['clinical']} {f['lay']}", dx) for f in case["facts"])


def names_in_history(case: dict) -> bool:
    """Does a past-illness fact name the diagnosis (so the patient knows they have it)?"""
    dx = case.get("diagnosis") or ""
    return any(f["category"] == "past medical history" and not re.match(r"\s*(no|not|never|denies|nil|none)\b",
               f["clinical"], re.I) and mentions_diagnosis(f"{f['clinical']} {f['lay']}", dx) for f in case["facts"])


def claims_diagnosis(text: str, diagnosis: str) -> bool:
    """The patient speaks as if they HAVE the diagnosis ("my diabetes", "I have diabetes", "diagnosed with...")."""
    terms = diagnosis_terms(diagnosis)
    claim = r"\b(my|i have|i've got|i've had|i was diagnosed with|i've been diagnosed with|i suffer from)\s+(\w+\s+){0,2}"
    return bool(terms) and mentions_diagnosis(text, diagnosis) and any(
        re.search(claim + re.escape(t[:6]), text, re.I) for t in terms)


def age_years(age) -> int | None:
    """52 -> 52, "52 years" / "almost 75 years" -> 52 / 75, "3 months" -> 0, unknown -> None."""
    if isinstance(age, int) and not isinstance(age, bool):
        return age
    m = re.search(r"(\d+)", str(age or ""))
    if not m:
        return None
    return 0 if re.search(r"month|week|day", str(age), re.IGNORECASE) else int(m.group(1))


def is_carer(case: dict) -> bool:
    """Does a parent or carer answer for the patient (e.g. a baby's mother)?"""
    return str(case.get("speaker", "patient")).strip().lower() != "patient"


def age_label(patient: dict) -> str:
    """'52-year-old' or, for text ages, '3 months old'."""
    text = patient.get("age_text")
    return f"{text} old" if text else f"{patient['age']}-year-old"


def normalize_dataset_case(case: dict, dataset: str) -> dict:
    """Make an extracted dataset case match the format above (whole-number age, area of medicine)."""
    p = case.setdefault("patient", {})
    if not isinstance(p.get("age"), int) or isinstance(p.get("age"), bool):
        text = str(p.get("age") or "").strip()
        p["age"] = age_years(text)
        # Keep the words only where a plain number would lose meaning ("3 months", "almost 75 years").
        if text and not re.fullmatch(r"\d+(\s*(years?|yrs?)(\s*old)?)?", text, re.IGNORECASE):
            p["age_text"] = text
    p["occupation"] = p.get("occupation") or ""
    tag = case.get("specialty")
    case["specialty"] = (SPECIALTY_MAP.get(tag) or (tag if tag in set(SPECIALTY_MAP.values()) | {"genitourinary"} else None)
                         or PREFIX_SPECIALTY.get(case.get("case_id", "")[:3]))
    case.setdefault("opening_line", "Hi, doctor.")  # unused (the doctor speaks first) but required
    case["_dataset"] = dataset
    return case


# Under this age a parent answers for the patient (case["carer"], scripts/fill_missing.py); generated
# patients start here.
MIN_PATIENT_AGE = 16
MIN_CHILD_MONTHS = 18  # babies and toddlers under 1.5 years are left out


def age_months(patient: dict) -> float | None:
    """Age in months, from the age text when there is one ("4 months", "2 weeks", "1 and a half years")."""
    text = str(patient.get("age_text") or patient.get("age") or "")
    m = re.search(r"(\d+(?:\.\d+)?)\s*(day|week|month)", text, re.I)
    if m:
        n = float(m.group(1))
        return n / 30 if m.group(2).lower() == "day" else n / 4.3 if m.group(2).lower() == "week" else n
    years = age_years(patient.get("age_text") or patient.get("age"))
    if years is None:
        return None
    return years * 12 + (6 if re.search(r"and a half|\.5", text) else 0)


def list_dataset_cases(dirs: list[Path] = DATASET_DIRS, min_age: int = 0) -> dict[str, dict]:
    """The real-interview cases, ready to use: adults who speak for themselves, and children (from 1.5 years,
    MIN_CHILD_MONTHS, to MIN_PATIENT_AGE) whose parent answers for them. Adults with someone else answering
    are left out.
    A broken file is skipped, never fatal."""
    cases = {}
    for directory in dirs:
        for path in sorted(Path(directory).glob("*.json")):
            try:
                case = normalize_dataset_case(json.loads(path.read_text(encoding="utf-8")), Path(directory).name)
                errors = validate_case(case)
                if errors:
                    raise CaseError("; ".join(errors))
            except (CaseError, ValueError, OSError) as err:
                print(f"Skipping case file {path.name}: {err}")
                continue
            child = case["patient"]["age"] < MIN_PATIENT_AGE
            months = age_months(case["patient"])
            if case["patient"]["age"] < min_age or child != is_carer(case) or (months is not None and months < MIN_CHILD_MONTHS):
                continue
            cases[case["case_id"]] = case
    return cases


def list_personas(directory: Path = PERSONA_DIR) -> dict[str, dict]:
    return {p["persona_id"]: p for p in (load_persona(path) for path in sorted(Path(directory).glob("*.json")))}


def case_summary(case: dict) -> dict:
    """What the UI may show before the talk: no diagnosis, no facts."""
    p = case["patient"]
    return {
        "case_id": case["case_id"],
        "label": f"{p['name']}, {p.get('age_text') or p['age']}, {p['gender']}",
        "occupation": p["occupation"],
        "generated": case.get("_generated", False),
        "reviewed": case.get("reviewed", not case.get("_generated", False)),
    }


def persona_summary(persona: dict) -> dict:
    return {
        "persona_id": persona["persona_id"],
        "label": persona.get("label", persona["persona_id"].replace("_", " ").title()),
        "description": persona["description"],
    }
