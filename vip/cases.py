"""Loading and validating case files and personalities.

Case format (same as the text-prototype branch, plus optional fields):
  case_id, diagnosis, patient{name, age, gender, occupation}, opening_line,
  facts[{id, category, clinical, lay, importance?, keywords?}],
  source?, source_transcript?, reviewed?
"""
from __future__ import annotations

import json
from pathlib import Path

from .config import ROOT

CASE_DIRS = [ROOT / "cases", ROOT / "cases" / "generated"]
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
    for key in ("name", "gender", "occupation"):
        if not isinstance(patient.get(key), str) or not patient.get(key, "").strip():
            errors.append(f"patient missing '{key}'")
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


def list_personas(directory: Path = PERSONA_DIR) -> dict[str, dict]:
    return {p["persona_id"]: p for p in (load_persona(path) for path in sorted(Path(directory).glob("*.json")))}


def case_summary(case: dict) -> dict:
    """What the UI may show before the talk: no diagnosis, no facts."""
    p = case["patient"]
    return {
        "case_id": case["case_id"],
        "label": f"{p['name']}, {p['age']}, {p['gender']}",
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
