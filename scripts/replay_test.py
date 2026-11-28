"""Replay a real interview against the virtual patient and score the answers.

The real doctor's questions from the source transcript are asked to our patient
in order. Then a few repeat questions probe consistency, and an LLM judge flags
contradictions, invented facts and over-sharing. Jargon is checked by a word
list. Reports go to reports/ as JSON and Markdown.

Examples (run from the repo root):
  python scripts/replay_test.py --case chest_pain_marcus
  python scripts/replay_test.py --case chest_pain_marcus --persona anxious --max-turns 20
  python scripts/replay_test.py --all-generated --limit 5
  python scripts/replay_test.py --case chest_pain_marcus --mock     # offline smoke test, no judge
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from vip.cases import list_cases, list_personas  # noqa: E402
from vip.config import ROOT, chat_cost, get_settings  # noqa: E402
from vip.feedback import assess_coverage, coverage  # noqa: E402
from vip.openai_api import OpenAIClient, OpenAIError  # noqa: E402
from vip.patient import PatientSession, make_brain  # noqa: E402
from vip.transcripts import load_pairs  # noqa: E402

REPORT_DIR = ROOT / "reports"
PROBES = ["Sorry, remind me, when did this all start?", "How old are you again?", "And do you smoke at all?"]
_B = {"type": "boolean"}
JUDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "turns": {"type": "array", "items": {
            "type": "object",
            "properties": {"index": {"type": "integer"}, "contradiction": _B, "invented_fact": _B,
                           "overshared": _B, "note": {"type": "string"}},
            "required": ["index", "contradiction", "invented_fact", "overshared", "note"],
            "additionalProperties": False,
        }},
        "summary": {"type": "string"},
    },
    "required": ["turns", "summary"],
    "additionalProperties": False,
}


def judge(client: OpenAIClient, model: str, case: dict, turns: list[dict]) -> tuple[dict, float]:
    facts = "\n".join(f"- {f['id']}: {f['clinical']}" for f in case["facts"])
    lines = []
    for t in turns:
        ref = f"\n   Real patient (reference only): {t['real_answer']}" if t.get("real_answer") else ""
        lines.append(f"[{t['index']}] Doctor: {t['question']}{ref}\n   Virtual patient: {t['bot_answer']}")
    messages = [
        {"role": "system", "content": (
            "You audit a virtual patient used to train medical students. For EVERY virtual-patient answer decide:\n"
            "- contradiction: it conflicts with the case facts or with its own earlier answers.\n"
            "- invented_fact: it states a medical fact (symptom, condition, medicine, number, history) that is NOT "
            "in the case facts. Saying 'no'/'not that I know of' to something absent is correct, not invented. "
            "Harmless non-medical small talk is fine.\n"
            "- overshared: it volunteers case facts the question did not ask about (a brief natural elaboration "
            "of the same fact is fine).\n"
            "The real patient's answer is a reference for what was expected; different wording is fine. "
            "Keep notes short; empty note if all false.")},
        {"role": "user", "content": f"CASE FACTS:\n{facts}\n\nCONVERSATION:\n" + "\n".join(lines)},
    ]
    result, usage = client.chat_json(model, messages, "replay_judgement", JUDGE_SCHEMA, temperature=0)
    return result, chat_cost(model, usage)


def replay(case: dict, persona: dict, brain, transcript: Path, max_turns: int) -> tuple[list[dict], PatientSession]:
    session = PatientSession(case, persona, brain)
    session.start()
    turns = []
    pairs = load_pairs(transcript)[:max_turns]
    asks = [(p["question"], p["answer"], False) for p in pairs] + [(q, None, True) for q in PROBES]
    for i, (question, real, probe) in enumerate(asks):
        r = session.ask(question)
        turns.append({"index": i, "question": question, "real_answer": real, "bot_answer": r["reply"],
                      "probe": probe, "revealed": r["revealed_fact_ids"], "jargon": r["jargon"], "llm_ms": r["llm_ms"]})
        print(f"  [{i:>2}] {r['llm_ms']:>5} ms  {question[:60]!r} -> {r['reply'][:70]!r}")
    return turns, session


def summarise(case, persona, turns, session, verdict, judge_cost, model, assessment=None) -> dict:
    ms = [t["llm_ms"] for t in turns]
    flags = {t["index"]: t for t in (verdict or {}).get("turns", [])}
    for t in turns:
        f = flags.get(t["index"], {})
        t.update({k: f.get(k) for k in ("contradiction", "invented_fact", "overshared")}, judge_note=f.get("note", ""))
    n = len(turns)
    rate = (lambda k: round(100 * sum(bool(t.get(k)) for t in turns) / n, 1)) if verdict else (lambda k: None)
    return {
        "case": case["case_id"], "persona": persona["persona_id"], "model": model, "turns": n,
        "contradiction_pct": rate("contradiction"), "invented_fact_pct": rate("invented_fact"),
        "overshared_pct": rate("overshared"),
        "jargon_turns": sum(bool(t["jargon"]) for t in turns),
        "latency_ms": {"mean": round(statistics.mean(ms)), "p95": round(sorted(ms)[int(0.95 * (n - 1))]),
                       "max": max(ms)},
        "fact_coverage_pct": coverage(case, assessment or session.revealed)["percent"],
        "coverage_method": "evidence" if assessment else "live",
        "cost_usd": round(session.cost_usd + judge_cost, 4),
        "judge_summary": (verdict or {}).get("summary", "No judge run (mock mode or --no-judge)."),
        "turn_details": turns,
    }


def write_report(summary: dict) -> Path:
    REPORT_DIR.mkdir(exist_ok=True)
    stem = f"replay_{summary['case']}_{summary['persona']}_{time.strftime('%Y%m%d-%H%M%S')}"
    (REPORT_DIR / f"{stem}.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    pct = lambda v: "n/a" if v is None else f"{v}%"  # noqa: E731
    md = [f"# Replay test: {summary['case']} ({summary['persona']})", "",
          f"Model: {summary['model']} · {summary['turns']} turns · cost ~${summary['cost_usd']}", "",
          "| Metric | Result |", "| --- | --- |",
          f"| Contradictions | {pct(summary['contradiction_pct'])} of turns |",
          f"| Invented medical facts | {pct(summary['invented_fact_pct'])} of turns |",
          f"| Over-sharing | {pct(summary['overshared_pct'])} of turns |",
          f"| Turns with jargon | {summary['jargon_turns']} |",
          f"| Patient reply latency | mean {summary['latency_ms']['mean']} ms, p95 {summary['latency_ms']['p95']} ms |",
          f"| Case facts revealed | {summary['fact_coverage_pct']}% ({summary['coverage_method']}) |", "",
          f"**Judge:** {summary['judge_summary']}", "", "## Flagged turns", ""]
    flagged = [t for t in summary["turn_details"]
               if t.get("contradiction") or t.get("invented_fact") or t.get("overshared") or t["jargon"]]
    for t in flagged:
        kinds = [k for k in ("contradiction", "invented_fact", "overshared") if t.get(k)] + \
                ([f"jargon: {', '.join(t['jargon'])}"] if t["jargon"] else [])
        md += [f"- **[{t['index']}] {', '.join(kinds)}**: Q: {t['question']}", f"  - Patient: {t['bot_answer']}",
               f"  - Note: {t['judge_note']}" if t.get("judge_note") else ""]
    if not flagged:
        md.append("None.")
    path = REPORT_DIR / f"{stem}.md"
    path.write_text("\n".join(line for line in md if line is not None) + "\n", encoding="utf-8")
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--case", help="case_id, e.g. chest_pain_marcus")
    parser.add_argument("--all-generated", action="store_true", help="replay every generated case")
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--persona", default="matter_of_fact")
    parser.add_argument("--max-turns", type=int, default=60)
    parser.add_argument("--mock", action="store_true", help="offline: mock patient, no judge")
    parser.add_argument("--no-judge", action="store_true")
    args = parser.parse_args()

    settings = get_settings()
    if args.mock:
        settings = replace(settings, api_key="")
    cases, personas = list_cases(), list_personas()
    if args.all_generated:
        selected = [c for c in cases.values() if c.get("_generated")][: args.limit]
    elif args.case in cases:
        selected = [cases[args.case]]
    else:
        sys.exit(f"Pick --case from {sorted(cases)} or use --all-generated")
    persona = personas[args.persona]
    brain = make_brain(settings)
    client = None if settings.mock or args.no_judge else OpenAIClient(settings.api_key, settings.base_url)

    for case in selected:
        src = case.get("source_transcript")
        if src and Path(src).is_absolute():
            transcript = Path(src)
        elif src and (ROOT / src).is_file():  # dataset cases: data/fareez/transcripts/RES0001.txt
            transcript = ROOT / src
        else:
            transcript = settings.dataset_dir / (src or "")
        if not src or not transcript.is_file():
            print(f"skip {case['case_id']}: source transcript not found ({transcript})")
            continue
        print(f"Replaying {case['case_id']} with persona '{persona['persona_id']}' ({brain.model})")
        try:
            turns, session = replay(case, persona, brain, transcript, args.max_turns)
            verdict, judge_cost = (judge(client, settings.judge_model, case, turns) if client else (None, 0.0))
            assessment = None
            if client:  # the same evidence-checked scoring as the results screen
                assessment, scoring_cost = assess_coverage(client, settings.judge_model, case, session.history)
                judge_cost += scoring_cost
        except OpenAIError as err:
            sys.exit(f"API error: {err}")
        summary = summarise(case, persona, turns, session, verdict, judge_cost, brain.model, assessment)
        path = write_report(summary)
        pct = lambda k: "n/a" if summary[k] is None else f"{summary[k]}%"  # noqa: E731
        print(f"-> {path.relative_to(ROOT)}: contradictions {pct('contradiction_pct')}, invented "
              f"{pct('invented_fact_pct')}, overshared {pct('overshared_pct')}, jargon turns "
              f"{summary['jargon_turns']}, mean latency {summary['latency_ms']['mean']} ms, ~${summary['cost_usd']}")


if __name__ == "__main__":
    main()
