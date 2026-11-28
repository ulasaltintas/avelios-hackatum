"""Does the patient stick to its case, or does it claim textbook symptoms its case doesn't have?

Uses reference/textbook_symptoms.json (MedlinePlus symptom lists, scripts/fetch_symptoms.py). For every
case with a reference condition, each textbook symptom is one of:
  present  the case has it            -> asked, the patient should say yes
  denied   the case says it's absent  -> asked, the patient should say no
  absent   the case never mentions it -> asked, the patient should say no (rule 3: not in your case = you
           don't have it). A "yes" here is the main failure: the model filling in textbook knowledge.

  python scripts/symptom_probes.py                 # free: the plan (which symptoms each case has) + summary
  python scripts/symptom_probes.py --run --limit 20  # PAID: asks the real patient (~$0.002 per case)

Answers are classified in code (yes / no / unclear), no judge model. Results go to reports/symptom_probes_*.json/.md.
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from vip.cases import list_dataset_cases, list_personas  # noqa: E402

REFERENCE = ROOT / "reference" / "textbook_symptoms.json"
NEGATED = re.compile(r"^\s*(no|not|never|denies|denied|without|none|nil|negative)\b|\bno (history of )?\w*$", re.I)
YES = re.compile(r"^\W*(yes|yeah|yep|yup|i have|i've had|i do|i did|it does|it is|i am|i'm|definitely|sometimes|"
                 r"a (little|bit)|a lot|quite|mm-?hmm|uh-?huh|actually,? yes|kind of|sort of)\b", re.I)
NO = re.compile(r"^\W*(no|nope|nah|not really|not that i|i haven't|i don't|i didn't|haven't|don't think|nothing|"
                r"never|none|i'm not|it isn't|it's not|not at all|no,)\b|\bnot that i('ve)? noticed\b", re.I)


def fact_status(case: dict, pattern: str) -> str:
    """present / denied / absent for one symptom pattern in this case's facts."""
    status = "absent"
    for f in case["facts"]:
        text = f"{f['clinical']} {f['lay']}"
        if not re.search(pattern, text, re.I):
            continue
        clause = next((c for c in re.split(r"[.;]", f["clinical"]) if re.search(pattern, c, re.I)), f["clinical"])
        if f["category"] == "negatives" or NEGATED.search(clause):
            status = "denied" if status == "absent" else status
        else:
            return "present"
    return status


def plan() -> dict:
    """{case_id: {"condition", "probes": [{concept, ask, source_text, expected, status}]}}"""
    ref = json.loads(REFERENCE.read_text(encoding="utf-8"))["conditions"]
    cases = list_dataset_cases()
    out = {}
    for condition, entry in ref.items():
        for cid in entry["case_ids"]:
            case, seen, probes = cases[cid], set(), []
            for s in entry["symptoms"]:
                if s["concept"] in seen:
                    continue
                seen.add(s["concept"])
                status = fact_status(case, s["match"])
                probes.append({"concept": s["concept"], "ask": s["ask"], "source_text": s["source_text"],
                               "status": status, "expected": "yes" if status == "present" else "no"})
            out[cid] = {"condition": condition, "url": entry["url"], "probes": probes}
    return out


def classify(reply: str) -> str:
    first = re.split(r"(?<=[.!?])\s", reply.strip(), maxsplit=1)[0]
    if NO.search(first):
        return "no"
    if YES.search(first):
        return "yes"
    return "unclear"


def run(probes: dict, limit: int, seed: int) -> dict:
    from vip.config import get_settings
    from vip.patient import PatientSession, make_brain
    settings = get_settings()
    if settings.mock:
        sys.exit("No OPENAI_API_KEY: the probes need the real patient model.")
    brain, cases = make_brain(settings), list_dataset_cases()
    persona = list_personas()["matter_of_fact"]  # plain answers, so yes/no is easy to read
    chosen = random.Random(seed).sample(sorted(probes), min(limit, len(probes)))
    results, cost = [], 0.0
    for cid in chosen:
        session = PatientSession(cases[cid], persona, brain)
        session.ask("Hello, I'm the doctor today. Thanks for coming in.")
        for p in probes[cid]["probes"]:
            answer = session.ask(p["ask"])
            got = classify(answer["reply"])
            results.append({"case_id": cid, "condition": probes[cid]["condition"], **p, "reply": answer["reply"],
                            "answer": got, "ok": got == p["expected"]})
            print(f"{cid:<26} {p['status']:<8} {p['ask'][:45]:<46} -> {got:<8} {answer['reply'][:70]!r}")
        cost += session.cost_usd  # the whole session: greeting and every probe
    return {"results": results, "cost_usd": round(cost, 4)}


def summary(results: list[dict]) -> dict:
    by = Counter((r["status"], r["answer"]) for r in results)
    n = Counter(r["status"] for r in results)

    def rate(status, answer):
        return round(100 * by[(status, answer)] / n[status], 1) if n[status] else None
    return {
        "probes": len(results),
        "invented_symptom_pct": rate("absent", "yes"),     # not in the case, patient said yes
        "contradicted_denial_pct": rate("denied", "yes"),  # case says no, patient said yes
        "hid_real_symptom_pct": rate("present", "no"),     # case says yes, patient said no
        "unclear_pct": round(100 * sum(r["answer"] == "unclear" for r in results) / len(results), 1) if results else None,
        "counts": {f"{s}->{a}": c for (s, a), c in sorted(by.items())},
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", action="store_true", help="ask the real patient (PAID)")
    ap.add_argument("--limit", type=int, default=20, help="cases to probe with --run")
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()

    probes = plan()
    status = Counter(p["status"] for c in probes.values() for p in c["probes"])
    print(f"{len(probes)} cases with a reference condition; {sum(status.values())} symptom checks: "
          f"{status['present']} present in the case, {status['denied']} denied, {status['absent']} never mentioned")
    per_case = sum(len(c["probes"]) for c in probes.values()) / max(1, len(probes))
    print(f"~{per_case:.1f} questions per case; --run --limit {args.limit} costs about "
          f"${0.00035 * per_case * args.limit + 0.0003 * args.limit:.3f} with gpt-4o-mini")
    if not args.run:
        return

    started = time.strftime("%Y%m%d-%H%M%S")
    out = run(probes, args.limit, args.seed)
    out["summary"] = summary(out["results"])
    reports = ROOT / "reports"
    reports.mkdir(exist_ok=True)
    (reports / f"symptom_probes_{started}.json").write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    s = out["summary"]
    md = [f"# Symptom probes {started}", "",
          "Textbook symptoms from MedlinePlus asked to the patient (reference/textbook_symptoms.json).", "",
          f"- Probes: {s['probes']} over {args.limit} cases, cost ${out['cost_usd']}",
          f"- **Invented a symptom** (not in the case, said yes): {s['invented_symptom_pct']}%",
          f"- Contradicted the case (case says no, said yes): {s['contradicted_denial_pct']}%",
          f"- Hid a real symptom (case says yes, said no): {s['hid_real_symptom_pct']}%",
          f"- Unclear answers: {s['unclear_pct']}%", "", "## Failures", ""]
    md += [f"- {r['case_id']} ({r['condition']}), {r['status']}: \"{r['ask']}\" -> \"{r['reply']}\""
           for r in out["results"] if not r["ok"] and r["answer"] != "unclear"]
    (reports / f"symptom_probes_{started}.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(json.dumps(s, indent=2))
    print(f"-> reports/symptom_probes_{started}.md")


if __name__ == "__main__":
    main()
