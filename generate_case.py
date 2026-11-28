"""Invent a NEW virtual patient (case + personality), using real cases as examples.

Run: python generate_case.py [--n 3]
patient.py calls this automatically when started without a case file.
"""
import argparse
import json
import os
import random
import re
import time
from pathlib import Path

from openai import OpenAI

from extract_cases import CATEGORIES
from patient import load_env
from tracing import traced_chat

ROOT = Path(__file__).parent
OUT = ROOT / "cases" / "generated"

SPECIALTIES = ["respiratory", "cardiac", "musculoskeletal", "gastrointestinal", "dermatological",
               "neurological", "endocrine", "urinary", "ear-nose-throat", "infectious"]
AGE_GROUPS = ["18-25", "26-40", "41-55", "56-70", "71-90"]
GENDERS = ["female", "male"]
TEMPERAMENTS = ["anxious and full of questions", "chatty, goes off on tangents", "downplays everything",
                "irritable and impatient", "quiet and shy, short answers", "friendly and cooperative",
                "embarrassed about the problem", "sceptical of doctors"]

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["diagnosis", "patient", "persona", "opening_line", "facts"],
    "properties": {
        "diagnosis": {"type": "string"},
        "patient": {
            "type": "object",
            "additionalProperties": False,
            "required": ["name", "age", "gender", "occupation"],
            "properties": {"name": {"type": "string"}, "age": {"type": "integer"},
                           "gender": {"type": "string"}, "occupation": {"type": "string"}},
        },
        "persona": {
            "type": "object",
            "additionalProperties": False,
            "required": ["persona_id", "description", "speaking_style"],
            "properties": {"persona_id": {"type": "string"}, "description": {"type": "string"},
                           "speaking_style": {"type": "string"}},
        },
        "opening_line": {"type": "string"},
        "facts": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["id", "category", "clinical", "lay"],
                "properties": {"id": {"type": "string"}, "category": {"type": "string", "enum": CATEGORIES},
                               "clinical": {"type": "string"}, "lay": {"type": "string"}},
            },
        },
    },
}

PROMPT = """You write realistic case files for a virtual patient that medical students interview (history taking).
You are given example case files based on real doctor-patient interviews. Learn their style, level of detail and
structure, then INVENT A COMPLETELY NEW PATIENT. Do not copy the examples' people, conditions or stories.

Requirements:
- A common, realistic condition a GP or emergency doctor would see, matching the requested specialty.
- Medically consistent: symptoms, history, medication and risk factors must fit the diagnosis and each other.
- 30-45 granular facts covering presenting complaint (onset, duration, character, severity, triggers, relieving
  factors), relevant negatives, past history, medication, allergies, family history, social history and the
  patient's ideas, concerns and expectations. Include a personal life detail or two that makes them feel real.
- clinical: concise medical description. lay: how THIS person would say it, in their own voice, no jargon.
- persona: a distinct personality matching the requested temperament, and how they speak.
- opening_line: a short, natural first sentence in their voice that hints only at the main complaint.
"""


def load_examples(k=2):
    pool = [p for p in [*ROOT.glob("cases/*.json"), *ROOT.glob("cases/fareez/*.json")]]
    examples = []
    for p in random.sample(pool, min(k, len(pool))):
        case = json.loads(p.read_text())
        for f in case.get("facts", []):
            f.pop("source_quote", None)
        examples.append({k: case[k] for k in ("diagnosis", "patient", "opening_line", "facts") if k in case})
    return examples


def previous_patients(limit=30):
    """Names and diagnoses already generated, so new ones differ."""
    seen = []
    for p in sorted(OUT.glob("*.json"))[-limit:]:
        c = json.loads(p.read_text())
        seen.append(f"{c['patient']['name']} ({c['diagnosis']})")
    return seen


def generate_case(client=None, model=None):
    client = client or OpenAI()
    model = model or os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
    brief = {
        "specialty": random.choice(SPECIALTIES),
        "age_group": random.choice(AGE_GROUPS),
        "gender": random.choice(GENDERS),
        "temperament": random.choice(TEMPERAMENTS),
    }
    seen = previous_patients()
    user = (
        f"EXAMPLE CASES:\n{json.dumps(load_examples(), ensure_ascii=False)}\n\n"
        f"NEW PATIENT BRIEF: {json.dumps(brief)}\n"
        + (f"Already used (pick a different name and condition): {'; '.join(seen)}\n" if seen else "")
    )
    reply = traced_chat(
        client, model=model, temperature=1.0,
        messages=[{"role": "system", "content": PROMPT}, {"role": "user", "content": user}],
        response_format={"type": "json_schema", "json_schema": {"name": "case", "strict": True, "schema": SCHEMA}},
        tags={"app": "case-generator", **brief},
    )
    case = json.loads(reply)
    slug = re.sub(r"[^a-z0-9]+", "_", case["patient"]["name"].lower()).strip("_")
    case = {"case_id": f"gen_{time.strftime('%Y%m%d_%H%M%S')}_{slug}", "generated_from": brief, **case}
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"{case['case_id']}.json"
    path.write_text(json.dumps(case, indent=2, ensure_ascii=False) + "\n")
    return case, path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=1)
    args = ap.parse_args()
    load_env()
    client = OpenAI()
    for _ in range(args.n):
        case, path = generate_case(client)
        p = case["patient"]
        print(f"{p['name']}, {p['age']}, {case['diagnosis']} [{case['persona']['persona_id']}] -> {path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
