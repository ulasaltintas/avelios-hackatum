"""Turn Fareez transcripts into case files that patient.py can load.

Run:
  python3 extract_cases.py RES0001 RES0002   # specific transcripts
  python3 extract_cases.py --limit 10        # first 10 not yet extracted
  python3 extract_cases.py                   # all
Already-extracted cases are skipped, so reruns cost nothing. Runs in parallel (--workers).
"""
import argparse
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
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
    "required": ["carer_speaking", "speaker", "patient", "diagnosis", "diagnosis_source", "opening_line", "facts"],
    "properties": {
        "carer_speaking": {"type": "boolean",
                           "description": "true if the P: speaker talks about SOMEONE ELSE as the ill person "
                                          "(e.g. 'my son has a cough', 'he's 2 months old'); false if they describe "
                                          "their own symptoms ('I have a cough')."},
        "speaker": {"type": "string",
                    "description": "Who answers the doctor (the P: lines): 'patient', or e.g. 'mother of the patient' "
                                   "when a parent/carer talks about someone else ('my son is...')."},
        "diagnosis": {"type": "string",
                      "description": "The medical condition itself, e.g. 'pulmonary embolism'. Never 'stated'/'inferred'."},
        "diagnosis_source": {"type": "string", "enum": ["stated", "inferred"],
                             "description": "'stated' if the doctor names the diagnosis in the transcript."},
        "patient": {
            "type": "object",
            "additionalProperties": False,
            "required": ["name", "age", "gender", "occupation"],
            "properties": {
                "name": {"type": "string", "description": "The ill person's name (not the parent's)."},
                "age": {"type": ["string", "null"], "description": "e.g. '52 years' or '2 and a half months'."},
                "gender": {"type": ["string", "null"], "description": "Of the ill person (a son is male)."},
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
- speaker: who answers the doctor. "patient" if the patient speaks for themselves, otherwise who it is,
  e.g. "mother of the patient". patient.* always describes the person who is ill; if a parent or carer speaks,
  write lay sentences from the speaker's point of view ("He's been coughing for two days").
- opening_line: a short greeting in the patient's voice hinting only at the main complaint.
- diagnosis: stated if the doctor names it in the transcript, otherwise your most likely diagnosis ("inferred").
"""


def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def extract(client, model, case_id, transcript):
    reply = traced_chat(
        client,
        model=model,
        temperature=0,
        messages=[{"role": "system", "content": PROMPT}, {"role": "user", "content": transcript}],
        response_format={"type": "json_schema", "json_schema": {"name": "case", "strict": True, "schema": SCHEMA}},
        tags={"app": "extract-cases", "case": case_id},
    )
    case = json.loads(reply)
    if not case.pop("carer_speaking"):
        case["speaker"] = "patient"
    elif case["speaker"].lower() == "patient":
        case["speaker"] = "parent or carer of the patient"
    # Keep only facts whose quote really appears in the transcript (accuracy over coverage).
    text = norm(transcript)
    dropped = [f["id"] for f in case["facts"] if norm(f["source_quote"]) not in text]
    case["facts"] = [f for f in case["facts"] if f["id"] not in dropped]
    return {"case_id": case_id, "source_transcript": f"data/fareez/transcripts/{case_id}.txt",
            "dropped_facts": dropped, **case}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ids", nargs="*", help="transcript ids, e.g. RES0001")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--workers", type=int, default=8)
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

    def run(p):
        case = extract(client, model, p.stem, p.read_text(encoding="utf-8", errors="replace"))
        (OUT / f"{p.stem}.json").write_text(json.dumps(case, indent=2, ensure_ascii=False) + "\n")
        return case

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(run, p): p for p in todo}
        for fut in as_completed(futures):
            try:
                case = fut.result()
            except Exception as e:
                print(f"{futures[fut].stem}: FAILED {type(e).__name__}: {e}")
                continue
            bad = case["dropped_facts"]
            flag = f"  (dropped {len(bad)} fact(s) with unverifiable quotes: {bad})" if bad else ""
            print(f"{case['case_id']}: {len(case['facts'])} facts, dx={case['diagnosis']} "
                  f"({case['diagnosis_source']}), speaker={case['speaker']}{flag}")
    if todo:
        print("\nSpend so far: python tracing.py")


if __name__ == "__main__":
    main()
