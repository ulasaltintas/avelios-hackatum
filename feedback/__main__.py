"""Feedback from the command line. Run from the repo root:

    python -m feedback                                  # report for the newest logs/results/*.json
    python -m feedback logs/results/<file>.json         # report for one consultation
    python -m feedback <file> --regenerate              # re-run the communication checklist and save
    python -m feedback --simulate < feedback/samples/asthma_daniel_session.txt
    python -m feedback --simulate --fixed-feedback < ...  # no LLM calls at all

--simulate reads a scripted conversation, one turn per line: "S: ..." (student) or "P: ..." (patient);
"P(worried): ..." sets the patient's emotion (any of vip.prompts.EMOTIONS; default neutral). Blank lines
and # comments are ignored. Without a running patient, facts are found by code (vip.patient.facts_restated)
or, with an API key, checked against the transcript like the app does (feedback.assess_coverage).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from vip.cases import list_cases, list_dataset_cases, list_personas
from vip.config import ROOT, get_settings
from vip.openai_api import OpenAIClient, trace_context
from vip.patient import facts_restated
from vip.prompts import EMOTIONS

from . import (MIN_STUDENT_TURNS, ask_checklist, assess_coverage, assessment_from_revealed, coverage,
               evaluate_session, judge_diagnosis, score_checklist)
from .report import print_report

RESULTS_DIR = ROOT / "logs" / "results"  # the same folder vip/server.py saves every consultation to
WORDS_PER_S = 2.5  # rough speaking rate, used to make up timestamps for scripted conversations
PAUSE_S = 0.8
_LINE = re.compile(r"^(?P<who>[SP])\s*(?:\((?P<emotion>[a-z_]+)\))?\s*:\s*(?P<text>.+)$", re.IGNORECASE)


def parse_script(lines) -> list[dict]:
    """Scripted lines -> vip history entries with made-up but realistic timestamps."""
    history, t = [], 0.0
    for n, raw in enumerate(lines, 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = _LINE.match(line)
        if not m:
            print(f"[simulate] skipped line {n} (expected 'S: ...', 'P: ...' or 'P(emotion): ...'): {line}",
                  file=sys.stderr)
            continue
        text = m["text"].strip()
        if m["who"].upper() == "S":
            entry = {"role": "doctor", "text": text, "at": round(t, 2)}
        else:
            emotion = (m["emotion"] or "neutral").lower()
            if emotion not in EMOTIONS:
                print(f"[simulate] line {n}: unknown emotion {emotion!r}, using neutral "
                      f"(choose from {', '.join(EMOTIONS)})", file=sys.stderr)
                emotion = "neutral"
            entry = {"role": "patient", "text": text, "emotion": emotion, "revealed": [], "at": round(t, 2)}
        history.append(entry)
        t += max(1.0, len(text.split()) / WORDS_PER_S) + PAUSE_S
    return history


def _find_case(case_id: str) -> dict:
    cases = {**list_dataset_cases(), **list_cases()}
    if case_id not in cases:
        raise SystemExit(f"Unknown case_id {case_id!r}.")
    return cases[case_id]


def _client(settings, fixed: bool) -> OpenAIClient | None:
    if fixed:
        return None
    if settings.mock:
        print("No OPENAI_API_KEY: using --fixed-feedback (no LLM calls).", file=sys.stderr)
        return None
    return OpenAIClient(settings.api_key, settings.base_url)


def _save(record: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")


def simulate(args) -> dict:
    case = _find_case(args.case)
    if args.persona not in list_personas():
        raise SystemExit(f"Unknown persona {args.persona!r}.")
    if sys.stdin.isatty():
        print("Type the conversation: 'S: ...' (student), 'P: ...' or 'P(worried): ...' (patient). "
              "Ctrl-D to finish.", file=sys.stderr)
    history = parse_script(sys.stdin)
    if not history:
        raise SystemExit("No turns given.")
    asked = sum(e["role"] == "doctor" for e in history)
    if asked < MIN_STUDENT_TURNS:  # the same rule as the app: too little conversation, no feedback
        raise SystemExit(f"Too little conversation to give feedback: {asked} student turn(s), "
                         f"at least {MIN_STUDENT_TURNS} needed.")
    settings = get_settings()
    client = _client(settings, args.fixed_feedback)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    session_id = f"simulated-{stamp}"

    # The live patient tags the facts it reveals; a script has no patient, so code does it.
    for entry in history:
        if entry["role"] == "patient":
            entry["revealed"] = facts_restated(entry["text"], case["facts"])
    revealed = list(dict.fromkeys(i for e in history for i in e.get("revealed", [])))

    cost = 0.0
    tags = {"app": "feedback-cli", "case": case["case_id"], "persona": args.persona}

    def ask():  # the checklist call needs only the transcript, so it runs alongside the fact check
        with trace_context(session_id, **tags):  # tracing tags are per thread
            return ask_checklist(client, settings.judge_model, history, fixed=client is None)

    def check_diagnosis():
        with trace_context(session_id, **tags):
            return judge_diagnosis(client, settings.judge_model, case.get("diagnosis"), history, fixed=client is None)

    with ThreadPoolExecutor(max_workers=2) as pool, trace_context(session_id, **tags):
        checklist_call = pool.submit(ask)
        diagnosis_call = pool.submit(check_diagnosis)
        if client:
            checked, cost = assess_coverage(client, settings.judge_model, case, history, only_key=True)
            cov, method = coverage(case, {**assessment_from_revealed(case, revealed), **checked}), "evidence"
        else:
            cov, method = coverage(case, revealed), "live"
        raw, checklist_cost = checklist_call.result()
        diagnosis_check = diagnosis_call.result()
        comm = score_checklist(history, raw, checklist_cost, fixed=client is None,
                               diagnosis_names=[case.get("diagnosis"), (diagnosis_check or {}).get("stated")])
    path = RESULTS_DIR / f"{stamp}_simulated_{case['case_id']}.json"
    record = {
        "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"), "session_id": session_id, "case_id": case["case_id"],
        "patient": case["patient"], "persona": args.persona, "source": "simulate", "coverage": cov,
        "coverage_method": method, "diagnosis": case.get("diagnosis"),
        "turns": sum(e["role"] == "doctor" for e in history), "feedback": None, "communication": comm,
        "diagnosis_check": diagnosis_check, "too_short": False, "feedback_note": None,
        "session_cost_usd": cost + comm["cost_usd"] + (diagnosis_check or {}).get("cost_usd", 0.0),
        "saved_to": path.relative_to(ROOT).as_posix(), "conversation": history, "revealed_fact_ids": revealed,
    }
    _save(record, path)
    return record


def regenerate(path: Path, fixed: bool) -> dict:
    record = json.loads(path.read_text(encoding="utf-8"))
    settings = get_settings()
    client = _client(settings, fixed)
    # check the runtime of this evaluate session part
    start_time = time.time()
    with trace_context(record.get("session_id"), app="feedback-cli", case=record.get("case_id")):
        names = [record.get("diagnosis"), (record.get("diagnosis_check") or {}).get("stated")]
        record["communication"] = evaluate_session(client, settings.judge_model, record.get("conversation", []),
                                                   fixed=client is None, diagnosis_names=names)
    run_time = time.time() - start_time
    print(f"--------Runtime of evaluating session: {run_time}-------- ")
    _save(record, path)
    return record


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m feedback", description=__doc__.split("\n\n")[0])
    ap.add_argument("path", nargs="?", help="a logs/results/*.json file (default: the newest)")
    ap.add_argument("--regenerate", action="store_true", help="re-run the communication checklist and save it")
    ap.add_argument("--simulate", action="store_true", help="read a scripted conversation from stdin")
    ap.add_argument("--case", default="asthma_daniel", help="case_id for --simulate (default: asthma_daniel)")
    ap.add_argument("--persona", default="downplayer", help="persona_id for --simulate (default: downplayer)")
    ap.add_argument("--fixed-feedback", action="store_true", help="placeholder checklist, no LLM calls")
    args = ap.parse_args()

    if args.simulate:
        if args.path or args.regenerate:
            ap.error("--simulate reads from stdin; do not pass a file or --regenerate")
        print_report(simulate(args))
        return
    if args.path:
        path = Path(args.path)
    else:
        results = sorted(RESULTS_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime)
        if not results:
            raise SystemExit(f"No results in {RESULTS_DIR}. Finish a consultation or use --simulate.")
        path = results[-1]
    record = regenerate(path, args.fixed_feedback) if args.regenerate else json.loads(path.read_text(encoding="utf-8"))
    record.setdefault("saved_to", str(path))
    print_report(record)


if __name__ == "__main__":
    main()
