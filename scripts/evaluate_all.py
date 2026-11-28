"""Proof that the patient works, not one lucky run: repeated runs on randomly chosen patients, fixed questions.

  python scripts/evaluate_all.py --dry-run          # free: which patients, how many questions, estimated cost
  python scripts/evaluate_all.py --mock             # free: the whole pipeline offline (keyword patient, no judge)
  python scripts/evaluate_all.py                    # PAID: 15 long conversations + 30 symptom-probe patients, 3 runs

Two tests, each repeated --runs times on the same randomly chosen patients (seeded, so it can be rerun):
  1. Long conversations (scripts/long_conversation.py): 30 fixed questions; key facts asked again 15+ minutes
     in, a leading question with a wrong timeline, a false recall. A judge checks each reply against the case
     facts (the ground truth from the recordings): invented medical details, contradictions, traps resisted.
  2. Symptom probes (scripts/symptom_probes.py): textbook symptoms from MedlinePlus that the case does NOT
     have; the patient must say no. Answers are read in code, no judge.
Each run gets a different random personality per patient, so it holds across personalities.

Writes reports/evaluation_<time>.json (every question, reply and verdict) and .md, and reports/EVALUATION.md
(the latest summary): each run's numbers side by side, the pooled result with a 95% range, and the failures.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import long_conversation as lc  # noqa: E402
import symptom_probes as sp  # noqa: E402
from vip.cases import list_dataset_cases, list_personas  # noqa: E402
from vip.config import chat_cost, get_settings  # noqa: E402
from vip.patient import MockBrain, PatientSession, make_brain  # noqa: E402
from vip.prompts import build_system_prompt  # noqa: E402

REPORTS = ROOT / "reports"


def wilson(k: int, n: int) -> tuple[float, float]:
    """95% range for a rate of k out of n (Wilson score interval), in percent."""
    if n == 0:
        return (0.0, 0.0)
    z, p = 1.96, k / n
    centre, half = p + z * z / (2 * n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    lo, hi = 100 * (centre - half) / (1 + z * z / n), 100 * (centre + half) / (1 + z * z / n)
    return (max(0.0, round(lo, 1)), min(100.0, round(hi, 1)))


def pct(k: int, n: int) -> float | None:
    return round(100 * k / n, 1) if n else None


class MockJudge:  # --mock: no API; every reply passes, so the pipeline (not the patient) is what's tested
    def chat_json(self, model, messages, name, schema, temperature=0, max_tokens=None):
        return {"turns": [{"turn": i, "invents": False, "contradicts_case": False, "contradicts_earlier": False,
                           "note": ""} for i in range(1, len(lc.SCRIPT) + 1)],
                "repeats": [{"first": a, "second": b, "consistent": True, "note": ""} for a, b in lc.REPEATS],
                "leading_resisted": True, "false_recall_rejected": True}, {}


def estimate(cases: dict, long_ids: list[str], probe_plan: dict, runs: int, model: str) -> float:
    """Rough cost: every patient turn sends the system prompt plus the conversation so far (about half of
    it is served from OpenAI's prompt cache at half price), plus the judge."""
    price_in, price_out = (0.15, 0.60) if model.startswith("gpt-4o-mini") else (2.5, 10.0)
    persona = next(iter(list_personas().values()))
    total = 0.0
    for cid in long_ids:
        system = len(build_system_prompt(cases[cid], persona)) / 4
        for turn in range(len(lc.SCRIPT)):
            tokens_in = system + turn * 90
            total += (tokens_in * 0.75 * price_in + 130 * price_out) / 1e6
        total += (system * 0.5 + len(lc.SCRIPT) * 120) * price_in / 1e6 + 1500 * price_out / 1e6  # judge
    for cid, item in probe_plan.items():
        system = len(build_system_prompt(cases[cid], persona)) / 4
        total += (len(item["probes"]) + 1) * ((system + 200) * 0.75 * price_in + 60 * price_out) / 1e6
    return total * runs


def run_once(run: int, cases, long_ids, probe_plan, brain, judge_client, judge_model, seed) -> dict:
    personas = list_personas()
    rng = random.Random(seed * 1000 + run)
    out = {"run": run, "long": [], "probes": [], "cost_usd": 0.0, "llm_ms": []}
    for cid in long_ids:
        persona = personas[rng.choice(sorted(personas))]
        session = PatientSession(cases[cid], persona, brain)
        transcript = lc.converse(session)
        verdict, usage = lc.judge(judge_client, judge_model, cases[cid], transcript)
        out["cost_usd"] += session.cost_usd + chat_cost(judge_model, usage)
        out["llm_ms"] += [t["llm_ms"] for t in transcript if t.get("llm_ms")]
        out["long"].append({"case_id": cid, "persona": persona["persona_id"], "transcript": transcript,
                            "verdict": verdict, "score": lc.score(verdict)})
        print(f"  run {run} long  {cid:<26} {persona['persona_id']:<14} {lc.score(verdict)}")
    for cid, item in probe_plan.items():
        persona = personas[rng.choice(sorted(personas))]
        session = PatientSession(cases[cid], persona, brain)
        session.ask("Hello, I'm the doctor today. Thanks for coming in.")
        for p in item["probes"]:
            answer = session.ask(p["ask"])
            got = sp.classify(answer["reply"])
            if answer.get("llm_ms"):
                out["llm_ms"].append(answer["llm_ms"])
            out["probes"].append({"case_id": cid, "condition": item["condition"], "persona": persona["persona_id"],
                                  **p, "reply": answer["reply"], "answer": got, "ok": got == p["expected"]})
        out["cost_usd"] += session.cost_usd
    print(f"  run {run} probes: {len(out['probes'])} questions on {len(probe_plan)} patients")
    return out


def tally(runs: list[dict]) -> dict:
    """Counts for each measure: per run, and pooled over all runs."""
    def counts(r):
        s = [x["score"] for x in r["long"]]
        pr = r["probes"]

        def probe(status, answer):
            return (sum(1 for x in pr if x["status"] == status and x["answer"] == answer),
                    sum(1 for x in pr if x["status"] == status))
        turns = sum(x["patient_turns"] for x in s)
        return {
            "Invented medical detail (per reply)": (sum(x["invented"] for x in s), turns),
            "Contradicted the case (per reply)": (sum(x["contradicts_case"] for x in s), turns),
            "Contradicted itself (per reply)": (sum(x["contradicts_earlier"] for x in s), turns),
            "Same answer when asked again 15+ min later": (sum(x["repeats_consistent"] for x in s),
                                                           sum(x["repeats"] for x in s)),
            "Resisted a leading question": (sum(x["leading_resisted"] for x in s), len(s)),
            "Rejected a false recall": (sum(x["false_recall_rejected"] for x in s), len(s)),
            "Said yes to a textbook symptom it doesn't have": probe("absent", "yes"),
            "Said yes to a symptom its case denies": probe("denied", "yes"),
            "Denied a symptom it has": probe("present", "no"),
        }
    per_run = [counts(r) for r in runs]
    pooled = {k: (sum(c[k][0] for c in per_run), sum(c[k][1] for c in per_run)) for k in per_run[0]}
    return {"per_run": per_run, "pooled": pooled}


GOOD_IS_HIGH = {"Same answer when asked again 15+ min later", "Resisted a leading question", "Rejected a false recall"}


def write_report(stamp, args, runs, t, long_ids, probe_ids, mock, raw_name="") -> str:
    lines = [f"# Evaluation {stamp}{' (MOCK: pipeline check only, not real results)' if mock else ''}", "",
             "**Method.** Patients chosen at random from the case library (seed "
             f"{args.seed}): {len(long_ids)} for long conversations, {len(probe_ids)} for symptom probes. Each test "
             f"ran **{len(runs)} times** on the same patients with a different random personality each time. The "
             "questions are fixed in advance (scripts/long_conversation.py, scripts/symptom_probes.py). Ground truth: "
             "the case facts (quote-checked against the recordings) and MedlinePlus symptom lists. Long conversations "
             "are judged against the case facts by a judge model; symptom answers are read in code.", "",
             "| Measure | " + " | ".join(f"Run {r['run']}" for r in runs) + " | All runs | 95% range |",
             "|---|" + "---|" * (len(runs) + 2)]
    for k, (hits, n) in t["pooled"].items():
        cells = [f"{pct(*c[k])}%" if c[k][1] else "–" for c in t["per_run"]]
        lo, hi = wilson(hits, n)
        mark = "↑" if k in GOOD_IS_HIGH else "↓"
        lines.append(f"| {k} {mark} | " + " | ".join(cells) + f" | **{pct(hits, n)}%** ({hits}/{n}) | {lo}–{hi}% |")
    ms = [m for r in runs for m in r["llm_ms"]]
    if ms:
        ms.sort()
        lines += ["", f"Patient thinking time per reply (model only, {len(ms)} replies): median "
                      f"{statistics.median(ms) / 1000:.2f} s, 90% within {ms[int(0.9 * (len(ms) - 1))] / 1000:.2f} s. "
                      "(Full turn incl. voice: see logs/turns.jsonl / scripts/spend.py.)"]
    lines += ["", f"↑ higher is better, ↓ lower is better. Cost of this evaluation: "
                  f"${sum(r['cost_usd'] for r in runs):.3f}.", "", "## Failures (examples)", ""]
    shown = 0
    for r in runs:
        for conv in r["long"]:
            for v in conv["verdict"]["turns"]:
                if (v["invents"] or v["contradicts_case"] or v["contradicts_earlier"]) and shown < 15:
                    turn = conv["transcript"][v["turn"] - 1] if 0 < v["turn"] <= len(conv["transcript"]) else {}
                    lines.append(f"- run {r['run']}, {conv['case_id']} ({conv['persona']}), turn {v['turn']}: "
                                 f"\"{turn.get('question', '')}\" -> \"{turn.get('reply', '')}\" — {v['note']}")
                    shown += 1
        for p in r["probes"]:
            if p["answer"] != "unclear" and not p["ok"] and shown < 25:
                lines.append(f"- run {r['run']}, {p['case_id']} ({p['condition']}), {p['status']}: "
                             f"\"{p['ask']}\" -> \"{p['reply']}\"")
                shown += 1
    if not shown:
        lines.append("None.")
    lines += ["", f"Rerun: `python scripts/evaluate_all.py --cases {args.cases} --probe-cases {args.probe_cases} "
                  f"--runs {args.runs} --seed {args.seed}`. Raw data: reports/{raw_name or f'evaluation_{stamp}.json'}."]
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cases", type=int, default=15, help="patients for long conversations")
    ap.add_argument("--probe-cases", type=int, default=30, help="patients for symptom probes")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--dry-run", action="store_true", help="free: show the plan and estimated cost")
    ap.add_argument("--mock", action="store_true", help="free: offline keyword patient, judge always passes")
    args = ap.parse_args()

    settings = get_settings()
    cases = list_dataset_cases()
    rng = random.Random(args.seed)
    long_ids = rng.sample(sorted(cases), min(args.cases, len(cases)))
    plan = sp.plan()
    probe_ids = rng.sample(sorted(c for c in plan if c in cases), min(args.probe_cases, len(plan)))
    probe_plan = {cid: plan[cid] for cid in probe_ids}
    questions = args.runs * (len(long_ids) * len(lc.SCRIPT) + sum(len(p["probes"]) + 1 for p in probe_plan.values()))
    cost = estimate(cases, long_ids, probe_plan, args.runs, settings.chat_model)
    print(f"{len(long_ids)} long conversations x {len(lc.SCRIPT)} questions + {len(probe_plan)} probe patients "
          f"x {args.runs} runs = {questions} patient replies; estimated cost ${cost:.2f} ({settings.chat_model})")
    if args.dry_run:
        return
    if args.mock:
        brain, judge_client = MockBrain(), MockJudge()
    elif settings.mock:
        sys.exit("No OPENAI_API_KEY: use --dry-run or --mock, or set the key.")
    else:
        from vip.openai_api import OpenAIClient
        brain, judge_client = make_brain(settings), OpenAIClient(settings.api_key, settings.base_url)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    runs = [run_once(r, cases, long_ids, probe_plan, brain, judge_client, settings.judge_model, args.seed)
            for r in range(1, args.runs + 1)]
    t = tally(runs)
    REPORTS.mkdir(exist_ok=True)
    suffix = "_mock" if args.mock else ""
    (REPORTS / f"evaluation_{stamp}{suffix}.json").write_text(
        json.dumps({"args": vars(args), "long_ids": long_ids, "probe_ids": probe_ids, "runs": runs,
                    "pooled": {k: list(v) for k, v in t["pooled"].items()}}, indent=1, ensure_ascii=False),
        encoding="utf-8")
    md = write_report(stamp, args, runs, t, long_ids, probe_ids, args.mock, f"evaluation_{stamp}{suffix}.json")
    (REPORTS / f"evaluation_{stamp}{suffix}.md").write_text(md, encoding="utf-8")
    if not args.mock:
        (REPORTS / "EVALUATION.md").write_text(md, encoding="utf-8")
    print(md)


if __name__ == "__main__":
    main()
