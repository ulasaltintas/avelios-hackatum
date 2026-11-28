"""Turn dataset records into case files for the virtual patient.

Sources (download first with: python scripts/fetch_transcripts.py, free):
  fareez       272 OSCE interview transcripts      -> cases/fareez/
  primock57    57 primary-care consultations       -> cases/primock57/
  agentclinic  215 AgentClinic-MedQA OSCE cases    -> cases/agentclinic/

  python scripts/extract_cases.py --source primock57 --dry-run   # count + cost estimate, no API calls
  python scripts/extract_cases.py --source primock57             # all not yet extracted (~$0.0015 each)
  python scripts/extract_cases.py --source agentclinic --limit 10
  python scripts/extract_cases.py RES0001 RES0002                # specific ids (default source: fareez)
  python scripts/extract_cases.py --source fareez --overwrite    # redo existing files (e.g. new fields)

Every fact must quote its source exactly; facts whose quote is not found are dropped. Missing
non-medical details (age, occupation, an allergy default) are then filled by fill_missing.py and
marked as generated. Each call's cost is appended to logs/extract.jsonl (see scripts/spend.py).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fill_missing import fill_case, known_ages_by_diagnosis  # noqa: E402  (same folder)
from vip.config import CHAT_PRICES_PER_1M, ROOT, chat_cost, get_settings  # noqa: E402
from vip.openai_api import trace_context  # noqa: E402
from vip.generator import sanitize_fact_ids  # noqa: E402
from vip.openai_api import OpenAIClient  # noqa: E402

DATA = ROOT / "data"
LOG = ROOT / "logs" / "extract.jsonl"

CATEGORIES = [
    "presenting complaint", "negatives", "past medical history", "medication", "allergies",
    "family history", "social history", "ideas, concerns, expectations",
]
# Stored in the case; vip/cases.py maps these onto the setup screen's areas of medicine.
SPECIALTIES = ["cardiology", "respiratory", "gastro", "neurology", "psychiatry", "endocrine", "infectious",
               "msk", "womens-health", "emergency", "other"]

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["carer_speaking", "speaker", "patient", "diagnosis", "diagnosis_source", "specialty",
                 "opening_line", "facts"],
    "properties": {
        "carer_speaking": {"type": "boolean",
                           "description": "true if the person answering talks about SOMEONE ELSE as the ill person "
                                          "(e.g. 'my son has a cough', or the patient is an infant/young child); "
                                          "false if they describe their own symptoms ('I have a cough')."},
        "speaker": {"type": "string",
                    "description": "Who answers the doctor: 'patient', or e.g. 'mother of the patient' "
                                   "when a parent/carer talks about someone else ('my son is...')."},
        "diagnosis": {"type": "string",
                      "description": "The medical condition itself, e.g. 'pulmonary embolism'. Never 'stated'/'inferred'."},
        "diagnosis_source": {"type": "string", "enum": ["stated", "inferred"],
                             "description": "'stated' if the source names the diagnosis (doctor, clinician note or "
                                            "case answer key)."},
        "specialty": {"type": "string", "enum": SPECIALTIES,
                      "description": "Area of medicine that best matches the main problem."},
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
                "required": ["id", "category", "clinical", "lay", "source_quote", "importance", "keywords"],
                "properties": {
                    "id": {"type": "string"},
                    "category": {"type": "string", "enum": CATEGORIES},
                    "clinical": {"type": "string"},
                    "lay": {"type": "string"},
                    "source_quote": {"type": "string"},
                    "importance": {"type": "string", "enum": ["key", "supporting"]},
                    "keywords": {"type": "array", "items": {"type": "string"}},
                },
            },
        },
    },
}

RULES = """Rules:
- Extract ONLY facts about the patient that the source states. Never add anything.
- Things the patient denies go in category "negatives".
- One fact per item, granular (e.g. onset, duration, character, severity, triggers as separate facts).
- id: short snake_case, unique (e.g. "chest_pain_onset", "no_hemoptysis", "smoking").
- clinical: concise medical description (this is hidden from the patient).
- lay: a clean, natural first-person sentence the patient could say about THIS fact only. Remove fillers
  ("um", "uh"), stutters and repeated words; never copy unrelated parts of the text. Keep lay vocabulary.
- source_quote: words copied EXACTLY from the source text (a contiguous part of it) that support this fact.
  Never rephrase or add words like "no"/"denies". If one sentence lists several items ("denies chest pain,
  palpitations, or recent infections"), make one fact per item and quote just that item exactly
  (e.g. "palpitations").
- importance: "key" for the 5-10 facts most important for the diagnosis; otherwise "supporting".
- keywords: 3-8 words a doctor might use when asking about this fact.
- patient.name: from the source; if never mentioned, pick a common first name fitting the gender.
  age / gender / occupation: from the source, or null if not mentioned.
- speaker: who answers the doctor. "patient" if the patient speaks for themselves, otherwise who it is,
  e.g. "mother of the patient". patient.* always describes the person who is ill; if a parent or carer speaks,
  write lay sentences from the speaker's point of view ("He's been coughing for two days").
- opening_line: a short greeting in the patient's voice hinting only at the main complaint.
"""

INTRO = {
    "transcript": "You convert a transcript of a doctor-patient interview (D: doctor, P: patient) into a "
                  "structured case file for a virtual patient. Facts come from what the patient (P:) says or "
                  "confirms; source_quote must be the patient's words from a P: line. If the patient's answer only "
                  "makes sense with the doctor's question (e.g. \"No.\"), quote that answer.\n"
                  "diagnosis: stated if the doctor or the clinician note names it, otherwise your most likely "
                  "diagnosis (\"inferred\"). A clinician note, if given after the transcript, is ONLY for the "
                  "diagnosis and for patient.age / patient.gender / patient.occupation when the transcript does "
                  "not state them (notes write age and sex like \"45M\", \"32 y/o F\", job under SH/social "
                  "history). Never take facts or quotes from the note.\n",
    "osce": "You convert a structured OSCE patient case (JSON written in the third person by examiners) into a "
            "case file for a virtual patient. Use ONLY the Patient_Actor information (what the patient knows). "
            "source_quote must be copied exactly from a value in the Patient_Actor JSON. lay sentences are "
            "first person (\"I've been seeing double for a month\"). diagnosis: the Correct_Diagnosis given "
            "(\"stated\").\n",
}


# ---------------------------------------------------------------- sources --
def _flatten(value):
    """All string values of a nested JSON value, as one text (used for the quote check)."""
    if isinstance(value, dict):
        return " ".join(_flatten(v) for v in value.values())
    if isinstance(value, list):
        return " ".join(_flatten(v) for v in value)
    return str(value)


def fareez_items(folder=None):
    for p in sorted(Path(folder or DATA / "fareez" / "transcripts").glob("*.txt")):
        text = p.read_text(encoding="utf-8", errors="replace")
        yield {"case_id": p.stem, "kind": "transcript", "input": text, "verify": text,
               "source": f"data/fareez/transcripts/{p.name}"}


def primock57_items():
    base = DATA / "primock57"
    for p in sorted((base / "transcripts").glob("*.txt")):
        text = p.read_text(encoding="utf-8", errors="replace")
        note_path = base / "notes" / f"{p.stem}.json"
        note = json.loads(note_path.read_text())["note"] if note_path.exists() else ""
        yield {"case_id": f"PM57_{p.stem}", "kind": "transcript", "verify": text,
               "input": text + (f"\n\nCLINICIAN NOTE (for the diagnosis only):\n{note}" if note else ""),
               "source": f"data/primock57/transcripts/{p.name}"}


def agentclinic_items():
    path = DATA / "agentclinic" / "agentclinic_medqa_extended.jsonl"
    if not path.exists():
        return
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    for i, row in enumerate(rows, start=1):
        osce = row["OSCE_Examination"]
        actor = osce.get("Patient_Actor", {})
        payload = {"Patient_Actor": actor, "Correct_Diagnosis": osce.get("Correct_Diagnosis")}
        yield {"case_id": f"ACMQ{i:03d}", "kind": "osce", "verify": _flatten(actor),
               "input": json.dumps(payload, ensure_ascii=False, indent=1),
               "source": f"data/agentclinic/agentclinic_medqa_extended.jsonl#{i}"}


SOURCES = {"fareez": fareez_items, "primock57": primock57_items, "agentclinic": agentclinic_items}
# Rough output size per case, only for the --dry-run cost estimate.
EST_OUTPUT_TOKENS = {"transcript": 2500, "osce": 1200}


# -------------------------------------------------------------- extraction --
def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


_LEADING_NEGATION = re.compile(r"^((no|not|denies|denied|deny|without|any|nor|none|experiencing)\s+)+")


def quote_found(quote, source_text, kind):
    """Is the fact's quote really in the source? OSCE cases list negatives in one sentence
    ("denies chest pain, palpitations ..."), so a leading "no"/"denies" is ignored there; a quote that is
    nothing but negation words never matches."""
    q = norm(quote)
    if kind == "osce":
        q = _LEADING_NEGATION.sub("", q + " ").strip()
    return bool(q) and q in source_text


def system_prompt(kind):
    return INTRO[kind] + RULES


def dedupe_facts(case):
    """Drop exact duplicate facts, then make every fact id unique (the server rejects duplicates)."""
    seen, unique = set(), []
    for f in case["facts"]:
        key = (f["id"], f["clinical"], f["lay"])
        if key not in seen:
            seen.add(key)
            unique.append(f)
    case["facts"] = unique
    sanitize_fact_ids(case)


def extract(client, model, item):
    """One API call -> a checked case file (dict) and its cost in USD."""
    messages = [{"role": "system", "content": system_prompt(item["kind"])},
                {"role": "user", "content": item["input"]}]
    with trace_context(None, app="extract_cases", case=item["case_id"]):  # logs/traces.jsonl
        case, usage = client.chat_json(model, messages, "case", SCHEMA, temperature=0)
    cost = chat_cost(model, usage)
    if not case.pop("carer_speaking"):
        case["speaker"] = "patient"
    elif case["speaker"].lower() == "patient":
        case["speaker"] = "parent or carer of the patient"
    # Keep only facts whose quote really appears in the source (accuracy over coverage).
    text = norm(item["verify"])
    dropped = [f["id"] for f in case["facts"] if not quote_found(f["source_quote"], text, item["kind"])]
    case["facts"] = [f for f in case["facts"] if f["id"] not in dropped]
    dedupe_facts(case)
    case = {"case_id": item["case_id"], "source_transcript": item["source"], "reviewed": False,
            "source": f"{item['case_id']} (auto-extracted with {model})", "dropped_facts": dropped, **case}
    return case, cost, usage


def _log(record):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")


def main():
    settings = get_settings()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("ids", nargs="*", help="case ids, e.g. RES0001, PM57_day1_consultation01, ACMQ001")
    ap.add_argument("--ids", dest="more_ids", nargs="*", default=[], help="the same, as an option")
    ap.add_argument("--source", choices=list(SOURCES), default="fareez")
    ap.add_argument("--input", type=Path, help="a folder of 'D: / P:' transcripts to use instead (source: fareez)")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--model", default=settings.chat_model)
    ap.add_argument("--overwrite", action="store_true", help="redo cases that already have a file")
    ap.add_argument("--dry-run", action="store_true", help="count and estimate cost only; no API calls")
    args = ap.parse_args()

    out = ROOT / "cases" / args.source
    items = list(fareez_items(args.input) if args.input else SOURCES[args.source]())
    args.ids = list(args.ids) + list(args.more_ids)
    if args.ids:
        wanted = {i.upper() for i in args.ids}
        items = [i for i in items if i["case_id"].upper() in wanted
                 or i["case_id"].removeprefix("PM57_").upper() in wanted]
    todo = [i for i in items if args.overwrite or not (out / f"{i['case_id']}.json").exists()]
    if args.limit:
        todo = todo[: args.limit]

    if args.dry_run:
        tokens_in = sum((len(system_prompt(i["kind"])) + len(i["input"])) // 4 for i in todo)
        tokens_out = sum(EST_OUTPUT_TOKENS[i["kind"]] for i in todo)
        price_in, price_out = CHAT_PRICES_PER_1M.get(args.model, (0, 0))
        cost = (tokens_in * price_in + tokens_out * price_out) / 1e6
        kinds = {k: sum(1 for i in todo if i["kind"] == k) for k in ("transcript", "osce")}
        what = ", ".join(f"{n} {'transcripts' if k == 'transcript' else 'OSCE cases'}" for k, n in kinds.items() if n)
        print(f"{args.source}: {len(items)} records, {len(todo)} to extract ({what or 'nothing'}) -> {out}")
        print(f"Estimated with {args.model}: ~{tokens_in:,} input + ~{tokens_out:,} output tokens "
              f"= ~${cost:.2f} (rough; no API calls made)")
        return
    if not items:
        sys.exit(f"No {args.source} data found. Run: python scripts/fetch_transcripts.py {args.source}")
    if settings.mock:
        sys.exit("No OPENAI_API_KEY set: extraction needs the API (try --dry-run for a free estimate).")

    client = OpenAIClient(settings.api_key, settings.base_url)
    out.mkdir(parents=True, exist_ok=True)
    ages_by_dx = known_ages_by_diagnosis(
        json.loads(p.read_text()) for d in SOURCES for p in (ROOT / "cases" / d).glob("*.json"))
    print(f"Extracting {len(todo)} {args.source} case(s) with {args.model}")

    def run(item):
        case, cost, usage = extract(client, args.model, item)
        fill_case(case, ages_by_dx)  # plausible age / occupation / allergy default, marked as generated
        (out / f"{item['case_id']}.json").write_text(json.dumps(case, indent=2, ensure_ascii=False) + "\n")
        _log({"time": time.time(), "case": item["case_id"], "model": args.model, "usage": usage, "cost_usd": cost})
        return case, cost

    total = 0.0
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(run, i): i for i in todo}
        for fut in as_completed(futures):
            try:
                case, cost = fut.result()
            except Exception as e:
                print(f"{futures[fut]['case_id']}: FAILED {type(e).__name__}: {e}")
                continue
            total += cost
            bad = case["dropped_facts"]
            flag = f"  (dropped {len(bad)} unverifiable: {bad})" if bad else ""
            keys = sum(1 for f in case["facts"] if f.get("importance") == "key")
            print(f"{case['case_id']}: {len(case['facts'])} facts ({keys} key), dx={case['diagnosis']} "
                  f"({case['diagnosis_source']}), {case['specialty']}, speaker={case['speaker']}{flag}")
    print(f"Done. Cost: ${total:.3f} (all spend: python scripts/spend.py)")


if __name__ == "__main__":
    main()
