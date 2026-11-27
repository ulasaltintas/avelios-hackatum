"""Turn Fareez transcripts into case files that patient.py can load.

Run:
  python3 extract_cases.py RES0001 RES0002   # specific transcripts
  python3 extract_cases.py --limit 10        # first 10 not yet extracted
  python3 extract_cases.py                   # all
Already-extracted cases are skipped, so reruns cost nothing.
"""
import argparse
import json
import os
import re
from pathlib import Path

from openai import OpenAI

from patient import load_env
from tracing import traced_chat

ROOT = Path(__file__).parent
TRANSCRIPTS = ROOT / "data" / "fareez" / "transcripts"
OUT = ROOT / "cases" / "fareez"

CATEGORIES = [
    "presenting complaint", "negatives", "past medical history", "medication", "allergies",
    "family history", "social history", "ideas, concerns, expectations",
]

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["diagnosis", "diagnosis_source", "patient", "opening_line", "facts"],
    "properties": {
        "diagnosis": {"type": "string"},
        "diagnosis_source": {"type": "string", "enum": ["stated", "inferred"]},
        "patient": {
            "type": "object",
            "additionalProperties": False,
            "required": ["name", "age", "gender", "occupation"],
            "properties": {
                "name": {"type": "string"},
                "age": {"type": ["integer", "null"]},
                "gender": {"type": ["string", "null"]},
                "occupation": {"type": ["string", "null"]},
            },
        },
        "opening_line": {"type": "string"},
        "facts": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["id", "category", "clinical", "lay", "source_quote"],
                "properties": {
                    "id": {"type": "string"},
                    "category": {"type": "string", "enum": CATEGORIES},
                    "clinical": {"type": "string"},
                    "lay": {"type": "string"},
                    "source_quote": {"type": "string"},
                },
            },
        },
    },
}

PROMPT = """You convert a transcript of a simulated doctor-patient interview (D: doctor, P: patient)
into a structured case file for a virtual patient. Rules:

- Extract ONLY facts the patient states or confirms in the transcript. Never add anything.
- When the doctor asks about something and the patient denies it, record it in category "negatives".
- One fact per item, granular (e.g. onset, duration, character, severity, triggers as separate facts).
- id: short snake_case, unique (e.g. "chest_pain_onset", "no_hemoptysis", "smoking").
- clinical: concise medical description (this is hidden from the patient).
- lay: a clean, natural first-person sentence the patient could say about THIS fact only. Remove fillers
  ("um", "uh"), stutters and repeated words; never copy unrelated parts of the answer. Keep lay vocabulary.
- source_quote: the patient's words copied EXACTLY from the transcript (one P: line or a contiguous part of it)
  that actually support this fact. If the patient's answer only makes sense with the doctor's question
  (e.g. "No."), the fact is still valid; quote that answer.
- patient.name: from the transcript; if never mentioned, pick a common first name fitting the gender.
  age / gender / occupation: from the transcript, or null if not mentioned.
- opening_line: a short greeting in the patient's voice hinting only at the main complaint.
- diagnosis: stated if the doctor names it in the transcript, otherwise your most likely diagnosis ("inferred").
"""


def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def extract(client, model, case_id, transcript):
    content = traced_chat(
        client,
        model=model,
        temperature=0,
        messages=[{"role": "system", "content": PROMPT}, {"role": "user", "content": transcript}],
        response_format={"type": "json_schema", "json_schema": {"name": "case", "strict": True, "schema": SCHEMA}},
        tags={"app": "extract-cases", "case": case_id},
    )
    case = json.loads(content)
    case = {"case_id": case_id, "source_transcript": f"data/fareez/transcripts/{case_id}.txt", **case}
    # Flag quotes that do not appear in the transcript, for the hand spot-check.
    text = norm(transcript)
    unverified = [f["id"] for f in case["facts"] if norm(f["source_quote"]) not in text]
    return case, unverified


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ids", nargs="*", help="transcript ids, e.g. RES0001")
    ap.add_argument("--limit", type=int)
    args = ap.parse_args()

    load_env()
    client = OpenAI()
    model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
    OUT.mkdir(parents=True, exist_ok=True)

    paths = [TRANSCRIPTS / f"{i}.txt" for i in args.ids] if args.ids else sorted(TRANSCRIPTS.glob("*.txt"))
    todo = [p for p in paths if not (OUT / f"{p.stem}.json").exists()]
    if args.limit:
        todo = todo[: args.limit]
    print(f"Extracting {len(todo)} case(s) with {model}")

    for p in todo:
        case, unverified = extract(client, model, p.stem, p.read_text(errors="replace"))
        (OUT / f"{p.stem}.json").write_text(json.dumps(case, indent=2, ensure_ascii=False) + "\n")
        flag = f"  !! {len(unverified)} quote(s) not found verbatim: {unverified}" if unverified else ""
        print(f"{p.stem}: {len(case['facts'])} facts, dx={case['diagnosis']} ({case['diagnosis_source']}){flag}")
    if todo:
        print("\nSpend so far: python tracing.py")


if __name__ == "__main__":
    main()
