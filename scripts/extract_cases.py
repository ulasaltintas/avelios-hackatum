"""Turn doctor-patient transcripts into VIP case files with an LLM.

Examples (run from the repo root):
  python scripts/extract_cases.py --dry-run                 # cost estimate only, no API calls
  python scripts/extract_cases.py --ids CAR0002 RES0005     # specific transcripts
  python scripts/extract_cases.py --limit 10                # first 10 transcripts

Output goes to cases/generated/ with "reviewed": false. Spot-check a few by
hand before using them in a demo: the LLM may misread a transcript.
"""
from __future__ import annotations

import argparse
import json

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from vip.cases import CATEGORIES, validate_case  # noqa: E402
from vip.config import CHAT_PRICES_PER_1M, ROOT, get_settings  # noqa: E402
from vip.generator import CASE_SCHEMA, sanitize_fact_ids  # noqa: E402
from vip.openai_api import OpenAIClient, OpenAIError  # noqa: E402

OUT_DIR = ROOT / "cases" / "generated"

INSTRUCTIONS = f"""You convert a transcript of a simulated medical interview (D = doctor, P = patient) into a case
file for a virtual patient. Rules:
- Facts must come ONLY from what the patient says in the transcript. Never add symptoms, history or numbers.
- Be COMPLETE: capture EVERY piece of information the patient gives, so the virtual patient can answer every
  question the doctor asked the same way. Go through the transcript answer by answer. Include every number
  (pain score, distances, durations, doses, test results), what each pain feels like in each place, what makes
  it better or worse, every current and past condition, every medicine, every concern, and every "yes" to a
  symptom question. Typically 20-40 facts.
- One fact per distinct piece of information. Group pertinent negatives (e.g. "no fever, chills or night sweats").
- "clinical": short clinical wording. "lay": how this patient would say it, close to their own words, first person.
- "category": one of {CATEGORIES}.
- "importance": "key" for the 5-10 facts most important for the diagnosis; otherwise "supporting".
- "id": short snake_case, unique. "keywords": 3-8 words a doctor might use when asking about this fact.
- "diagnosis": the most likely diagnosis plus 2-3 differentials, and say it is inferred from the transcript.
- patient.name: invent a plausible name. age/gender/occupation from the transcript; if age is not stated,
  pick a plausible one. If a parent speaks for a child, the patient is the child and the facts are as the
  parent reports them.
- "opening_line": a short greeting that does NOT reveal the complaint (e.g. "Hi, doctor.")."""


def extract(client: OpenAIClient, model: str, transcript: str) -> tuple[dict, dict]:
    messages = [{"role": "system", "content": INSTRUCTIONS}, {"role": "user", "content": transcript}]
    return client.chat_json(model, messages, "case_file", CASE_SCHEMA, temperature=0.2)


def main() -> None:
    settings = get_settings()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--input", type=Path, default=settings.dataset_dir / "Fareez OSCE" / "Clean Transcripts")
    parser.add_argument("--ids", nargs="*", help="transcript names without .txt, e.g. CAR0002")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--model", default=settings.chat_model)
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--dry-run", action="store_true", help="estimate tokens and cost, call nothing")
    args = parser.parse_args()

    files = sorted(args.input.glob("*.txt"))
    if args.ids:
        wanted = {i.upper() for i in args.ids}
        files = [f for f in files if f.stem.upper() in wanted]
    files = files[: args.limit] if args.limit else files
    if not files:
        sys.exit(f"No transcripts found in {args.input}")

    if args.dry_run:
        chars = sum(len(f.read_text(encoding="utf-8", errors="replace")) for f in files)
        tokens_in = chars / 4 + 600 * len(files)
        tokens_out = 1800 * len(files)
        price_in, price_out = CHAT_PRICES_PER_1M.get(args.model, (0, 0))
        cost = (tokens_in * price_in + tokens_out * price_out) / 1e6
        print(f"{len(files)} transcripts, ~{tokens_in:,.0f} input + ~{tokens_out:,.0f} output tokens "
              f"-> roughly ${cost:.2f} with {args.model} (approximate)")
        return

    client = OpenAIClient(settings.api_key, settings.base_url)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    total_cost = 0.0
    for path in files:
        case_id = f"gen_{path.stem.lower()}"
        out = OUT_DIR / f"{case_id}.json"
        if out.exists() and not args.overwrite:
            print(f"skip {path.stem} (exists)")
            continue
        try:
            data, usage = extract(client, args.model, path.read_text(encoding="utf-8", errors="replace"))
        except OpenAIError as err:
            print(f"FAIL {path.stem}: {err}")
            continue
        price_in, price_out = CHAT_PRICES_PER_1M.get(args.model, (0, 0))
        total_cost += (usage.get("prompt_tokens", 0) * price_in + usage.get("completion_tokens", 0) * price_out) / 1e6
        case = {"case_id": case_id, **data, "source": f"Fareez OSCE {path.stem} (auto-extracted with {args.model})",
                "source_transcript": str(path), "reviewed": False}
        sanitize_fact_ids(case)
        errors = validate_case(case)
        if errors:
            print(f"FAIL {path.stem}: invalid case: {'; '.join(errors)}")
            continue
        out.write_text(json.dumps(case, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"ok   {path.stem} -> {out.relative_to(ROOT)} ({len(case['facts'])} facts)")
    print(f"Done. Approximate cost: ${total_cost:.3f}")


if __name__ == "__main__":
    main()
