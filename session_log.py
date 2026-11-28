"""Conversation history + post-session feedback for the virtual patient.

    rec = SessionRecorder(case, persona, client, model, session_id)
    rec.add_turn("patient", opening, t_start=0, t_end=0)
    t0 = rec.now(); q = input(); rec.add_turn("student", q, t0, rec.now())
    ...
    summary = rec.finish()   # waits for labels, adds coverage + feedback, writes logs/sessions/<id>.json

Each patient turn is labelled in a background thread (facts revealed, emotion, emotional cue), so the
conversation is never slowed down. Times are seconds since the session started; a voice pipeline should
pass speech start/end from STT/TTS and set `interrupted_by_student` when the student barges in.

Print a report (latest session by default), or re-run the feedback on a saved session:

    python session_log.py [logs/sessions/<id>.json] [--regenerate]

Test the whole pipeline without the patient: feed a conversation of "S: ..." / "P: ..." lines
(type it and press Ctrl-D, or pipe a file). Add --fixed-feedback to skip the feedback LLM call
and get a predetermined feedback instead (turn labelling still calls the API).

    python session_log.py --simulate < samples/asthma_daniel_session.txt
    python session_log.py --simulate --fixed-feedback --case asthma_daniel --persona downplayer
"""
import argparse
import copy
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from tracing import new_session_id, traced_chat

ROOT = Path(__file__).parent
SESSIONS_DIR = ROOT / "logs" / "sessions"

EMOTIONS = [
    "neutral", "worried", "anxious", "sad", "angry", "frustrated", "defensive",
    "embarrassed", "confused", "relieved", "happy",
]
DIMENSIONS = ["questioning_technique", "empathy_rapport", "emotion_handling", "structure", "clear_language"]


def _json_schema(name, schema):
    return {"type": "json_schema", "json_schema": {"name": name, "strict": True, "schema": schema}}


def _facts_list(case):
    return "\n".join(f"- {f['id']} [{f['category']}]: {f['clinical']}" for f in case["facts"])


# ---------------------------------------------------------------- per-turn labelling

ANNOTATE_PROMPT = """You label one turn of a medical student's practice interview with a simulated patient.

The patient's case facts (id [category]: meaning):
{facts}

Given the doctor's last message and the patient's reply, return:
- facts_revealed: ids of the case facts that THIS reply conveys, even partially or in lay words.
  Include a fact again if the patient repeats it. Empty for greetings, small talk or "no idea" answers.
- patient_emotion: the dominant emotion of the reply. Downplaying or brushing things off is "defensive";
  reluctance or awkwardness is "embarrassed". Use "neutral" if nothing stands out.
- emotional_cue: the short phrases, copied exactly from the reply, that give the emotion away.
  Empty if the emotion is neutral."""


def _annotate_schema(case):
    ids = [f["id"] for f in case["facts"]]
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["facts_revealed", "patient_emotion", "emotional_cue"],
        "properties": {
            "facts_revealed": {"type": "array", "items": {"type": "string", "enum": ids} if ids else {"type": "string"}},
            "patient_emotion": {"type": "string", "enum": EMOTIONS},
            "emotional_cue": {"type": "array", "items": {"type": "string"}},
        },
    }


# ---------------------------------------------------------------- recorder

class SessionRecorder:
    def __init__(self, case, persona, client, model, session_id=None, feedback_model=None):
        self.case, self.persona, self.client, self.model = case, persona, client, model
        self.feedback_model = feedback_model or os.environ.get("FEEDBACK_MODEL") or model
        self.session_id = session_id or new_session_id()
        self.history = []
        self.started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self._t0 = time.perf_counter()
        self._pool = ThreadPoolExecutor(max_workers=4)
        self._pending = []
        self._annotate_system = ANNOTATE_PROMPT.format(facts=_facts_list(case))
        self._annotate_format = _json_schema("turn_labels", _annotate_schema(case))

    def now(self) -> float:
        """Seconds since the session started."""
        return round(time.perf_counter() - self._t0, 2)

    def add_turn(self, speaker, text, t_start, t_end, interrupted_by_student=False) -> dict:
        assert speaker in ("student", "patient"), speaker
        turn = {
            "turn": len(self.history) + 1,
            "speaker": speaker,
            "t_start": round(t_start, 2),
            "t_end": round(t_end, 2),
            "text": text,
            "facts_revealed": [],
            "emotional_cue": [],
            "patient_emotion": None,
            "interrupted_by_student": interrupted_by_student,
        }
        self.history.append(turn)
        if speaker == "patient":
            question = next((t["text"] for t in reversed(self.history[:-1]) if t["speaker"] == "student"), "")
            self._pending.append(self._pool.submit(self._annotate, turn, question))
        return turn

    def _annotate(self, turn, question):
        try:
            content = traced_chat(
                self.client, model=self.model, temperature=0,
                messages=[
                    {"role": "system", "content": self._annotate_system},
                    {"role": "user", "content": f"Doctor: {question or '(nothing yet)'}\nPatient: {turn['text']}"},
                ],
                response_format=self._annotate_format,
                session_id=self.session_id,
                tags={"app": "annotate-turn", "case": self.case["case_id"]},
            )
            labels = json.loads(content)
        except Exception as e:  # a missing label must never break the conversation
            print(f"\n[session_log] could not label turn {turn['turn']}: {e}", file=sys.stderr)
            return
        valid = {f["id"] for f in self.case["facts"]}
        turn["facts_revealed"] = list(dict.fromkeys(f for f in labels["facts_revealed"] if f in valid))
        turn["patient_emotion"] = labels["patient_emotion"]
        turn["emotional_cue"] = labels["emotional_cue"] if labels["patient_emotion"] != "neutral" else []

    def finish(self, feedback=True, fixed_feedback=False) -> dict:
        """Wait for pending labels, build the summary, optionally add feedback, and save it.

        fixed_feedback=True uses FIXED_FEEDBACK instead of calling the feedback LLM.
        """
        for future in self._pending:
            future.result()
        self._pool.shutdown()
        # Simulated sessions pass made-up timestamps, so trust the last turn's end time if it is later.
        last_end = self.history[-1]["t_end"] if self.history else 0
        summary = build_summary(self.case, self.persona, self.history, self.session_id,
                                self.started_at, duration_s=max(self.now(), last_end))
        if feedback and any(t["speaker"] == "student" for t in self.history):
            try:
                summary["performance_eval"] = evaluate(self.client, self.feedback_model, self.case, self.persona,
                                                       self.history, session_id=self.session_id,
                                                       fixed=fixed_feedback)
            except Exception as e:
                print(f"[session_log] feedback failed: {e}", file=sys.stderr)
                summary["performance_eval"] = {"coverage": coverage(self.case, self.history),
                                               "scores": {}, "feedback": ""}
        summary["path"] = str(save(summary).relative_to(ROOT))
        return summary


# ---------------------------------------------------------------- summary + feedback

def _volunteered_turns(history) -> set:
    """Turn numbers of patient turns before the student's first turn (in practice: the opening line)."""
    first_student = next((t["turn"] for t in history if t["speaker"] == "student"), float("inf"))
    return {t["turn"] for t in history if t["speaker"] == "patient" and t["turn"] < first_student}


def coverage(case, history) -> dict:
    """Which case facts the patient revealed during the talk, per category.

    Facts revealed before the student's first turn are "volunteered": listed, but left out of both the
    found count and the total, since finding out why the patient came isn't the skill being tested.
    Facts the patient overshares later still count as elicited. See docs/scoring.md, section 2.
    """
    early = _volunteered_turns(history)
    volunteered = {fid for t in history if t["turn"] in early for fid in t["facts_revealed"]}
    revealed = {fid for t in history if t["turn"] not in early for fid in t["facts_revealed"]} - volunteered
    by_category = {}
    for f in case["facts"]:
        bucket = by_category.setdefault(f["category"], {"elicited": [], "missed": [], "volunteered": []})
        key = "volunteered" if f["id"] in volunteered else "elicited" if f["id"] in revealed else "missed"
        bucket[key].append(f["id"])
    n = sum(len(b["elicited"]) for b in by_category.values())
    total = sum(len(b["elicited"]) + len(b["missed"]) for b in by_category.values())
    return {"elicited": n, "total": total, "percent": round(100 * n / total) if total else 0,
            "volunteered": [fid for b in by_category.values() for fid in b["volunteered"]],
            "by_category": by_category}


def build_summary(case, persona, history, session_id, started_at, duration_s) -> dict:
    revealed = {fid for t in history for fid in t["facts_revealed"]}
    symptoms = [f["clinical"] for f in case["facts"]
                if f["id"] in revealed and f["category"] == "presenting complaint"]
    return {
        "session": {
            "session_id": session_id,
            "case_id": case["case_id"],
            "persona": persona["persona_id"],
            "disease": [case["diagnosis"]],
            "symptoms": symptoms,  # symptoms mentioned in the talk, volunteered ones included
            "started_at": started_at,
            "duration_s": round(duration_s, 1),
            "audio_file_path": None,
        },
        "history": history,
        "performance_eval": None,
    }


FEEDBACK_PROMPT = """You are an experienced clinical examiner giving feedback on a medical student's
history-taking practice with a simulated patient. Judge only what is in the transcript. Be specific:
cite turn numbers and quote the student. Address the student as "you". Be encouraging but honest.

Score each dimension 1-5 (3 = adequate for a final-year student) with a one-sentence reason:
- questioning_technique: opens with open questions, then focused ones; one question at a time; no leading
  questions; follows up on what the patient hints at.
- empathy_rapport: introduces themselves, is warm and non-judgemental, makes the patient comfortable.
- emotion_handling: notices the patient's emotional cues (worry, embarrassment, downplaying) and responds to
  them by naming, exploring or reassuring, instead of moving on.
- structure: logical flow (presenting complaint, past history, medication, allergies, family, social,
  ideas/concerns/expectations), signposting, summarising back, closing the consultation.
- clear_language: avoids jargon or explains it; checks the patient understood.

emotion_moments: each patient turn with a non-neutral emotion that the student then had a chance to answer.
handled = the student's next turn acknowledged or explored that emotion.

strengths and improvements: 2-4 each, concrete. In improvements, name the clinically important facts the
student never elicited (from the MISSED list), prioritising red flags, triggers, medication and the patient's
concerns over trivia.

feedback: a 3-5 sentence overall summary."""


def _feedback_schema():
    score = {
        "type": "object", "additionalProperties": False, "required": ["score", "why"],
        "properties": {"score": {"type": "integer"}, "why": {"type": "string"}},
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["scores", "emotion_moments", "strengths", "improvements", "feedback"],
        "properties": {
            "scores": {"type": "object", "additionalProperties": False, "required": DIMENSIONS,
                       "properties": {d: score for d in DIMENSIONS}},
            "emotion_moments": {"type": "array", "items": {
                "type": "object", "additionalProperties": False,
                "required": ["turn", "patient_emotion", "handled", "comment"],
                "properties": {
                    "turn": {"type": "integer"},
                    "patient_emotion": {"type": "string", "enum": EMOTIONS},
                    "handled": {"type": "boolean"},
                    "comment": {"type": "string"},
                },
            }},
            "strengths": {"type": "array", "items": {"type": "string"}},
            "improvements": {"type": "array", "items": {"type": "string"}},
            "feedback": {"type": "string"},
        },
    }


def _transcript(history):
    lines = []
    for t in history:
        line = f"[{t['turn']}] {t['speaker'].upper()}: {t['text']}"
        if t["speaker"] == "patient" and t["patient_emotion"]:
            cues = f"; cues: {', '.join(t['emotional_cue'])}" if t["emotional_cue"] else ""
            line += f"\n     (emotion: {t['patient_emotion']}{cues}; facts: {', '.join(t['facts_revealed']) or '-'})"
        lines.append(line)
    return "\n".join(lines)


# Returned instead of calling the LLM when fixed=True (--fixed-feedback): handy for testing the
# pipeline or a frontend without spending tokens. Coverage is still computed from the real labels.
FIXED_FEEDBACK = {
    "scores": {
        "questioning_technique": {"score": 3, "why": "Fixed feedback: mix of open and closed questions."},
        "empathy_rapport": {"score": 4, "why": "Fixed feedback: friendly introduction and tone."},
        "emotion_handling": {"score": 2, "why": "Fixed feedback: the patient's worry was not explored."},
        "structure": {"score": 3, "why": "Fixed feedback: covered the main complaint, no summary at the end."},
        "clear_language": {"score": 4, "why": "Fixed feedback: mostly plain language."},
    },
    "emotion_moments": [],
    "strengths": ["Fixed feedback: you opened with an open question."],
    "improvements": ["Fixed feedback: ask about medication, allergies and the patient's concerns."],
    "feedback": "This is a fixed placeholder feedback (--fixed-feedback); no LLM was called to grade this session.",
}


def evaluate(client, model, case, persona, history, session_id=None, fixed=False) -> dict:
    cov = coverage(case, history)
    if fixed:
        return {"coverage": cov, "fixed": True, **copy.deepcopy(FIXED_FEEDBACK)}
    missed = [fid for b in cov["by_category"].values() for fid in b["missed"]]
    facts = {f["id"]: f for f in case["facts"]}
    user = f"""CASE: {case['patient'].get('name')}, diagnosis: {case['diagnosis']}
PATIENT PERSONALITY: {persona.get('description', persona['persona_id'])}

VOLUNTEERED by the patient before the student asked anything (neither credit nor criticism):
{chr(10).join(f"- {fid}: {facts[fid]['clinical']}" for fid in cov['volunteered']) or '- none'}

ELICITED {cov['elicited']}/{cov['total']} remaining case facts. MISSED:
{chr(10).join(f"- {fid} [{facts[fid]['category']}]: {facts[fid]['clinical']}" for fid in missed) or '- none'}

TRANSCRIPT
{_transcript(history)}"""
    content = traced_chat(
        client, model=model, temperature=0,
        messages=[{"role": "system", "content": FEEDBACK_PROMPT}, {"role": "user", "content": user}],
        response_format=_json_schema("feedback", _feedback_schema()),
        session_id=session_id,
        tags={"app": "feedback", "case": case["case_id"]},
    )
    out = json.loads(content)
    for s in out["scores"].values():
        s["score"] = max(1, min(5, s["score"]))
    return {"coverage": cov, **out}


def save(summary) -> Path:
    SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
    path = SESSIONS_DIR / f"{summary['session']['session_id']}.json"
    data = {k: v for k, v in summary.items() if k != "path"}
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


# ---------------------------------------------------------------- report

def print_report(summary):
    s, ev = summary["session"], summary.get("performance_eval") or {}
    mins, secs = divmod(int(s["duration_s"]), 60)
    print(f"\n=== Session {s['session_id']} · {s['case_id']} · {s['persona']} · {mins}m {secs:02d}s ===\n")

    early = _volunteered_turns(summary["history"])
    for t in summary["history"]:
        who = "Student" if t["speaker"] == "student" else "Patient"
        mood = f" ({t['patient_emotion']})" if t["patient_emotion"] and t["patient_emotion"] != "neutral" else ""
        print(f"[{t['turn']:>2}] {t['t_start']:>6.1f}s  {who}{mood}: {t['text']}")
        if t["facts_revealed"]:
            label = "volunteered" if t["turn"] in early else "facts"
            print(f"{'':12}+ {label}: {', '.join(t['facts_revealed'])}")
        if t["emotional_cue"]:
            print(f"{'':12}~ cues:  {' | '.join(t['emotional_cue'])}")

    if not ev:
        return
    cov = ev["coverage"]
    print(f"\nHistory coverage: {cov['elicited']}/{cov['total']} facts ({cov['percent']}%)")
    if cov.get("volunteered"):  # older session files have no "volunteered" key
        print(f"  volunteered in the opening, not scored: {', '.join(cov['volunteered'])}")
    for cat, b in cov["by_category"].items():
        n = len(b["elicited"]) + len(b["missed"])
        missed = f"   missed: {', '.join(b['missed'])}" if b["missed"] else ""
        print(f"  {cat:<32} {len(b['elicited'])}/{n}{missed}")

    if ev.get("scores"):
        print("\nScores")
        for name, sc in ev["scores"].items():
            print(f"  {name:<22} {sc['score']}/5  {sc['why']}")
    if ev.get("emotion_moments"):
        print("\nEmotional moments")
        for m in ev["emotion_moments"]:
            print(f"  turn {m['turn']:>2} {m['patient_emotion']:<12} {'handled' if m['handled'] else 'MISSED ':<8} {m['comment']}")
    for title, key in (("Strengths", "strengths"), ("To improve", "improvements")):
        if ev.get(key):
            print(f"\n{title}")
            for item in ev[key]:
                print(f"  - {item}")
    if ev.get("feedback"):
        print(f"\nFeedback\n  {ev['feedback']}")
    if summary.get("path"):
        print(f"\nSaved to {summary['path']}")


def _find(folder, item_id, key):
    for p in (ROOT / folder).rglob("*.json"):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        if data.get(key) == item_id:
            return data
    raise SystemExit(f"Could not find {folder} with {key}={item_id!r}")


# ---------------------------------------------------------------- simulated sessions

WORDS_PER_S = 2.5  # rough speaking rate, used to fake turn timestamps
PAUSE_S = 0.8      # gap between turns


def parse_script(lines):
    """'S: text' / 'P: text' lines -> [(speaker, text)]. Blank lines and # comments are skipped."""
    turns = []
    for n, raw in enumerate(lines, 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        prefix, sep, text = line.partition(":")
        speaker = {"S": "student", "P": "patient"}.get(prefix.strip().upper())
        if not sep or speaker is None or not text.strip():
            print(f"[simulate] skipped line {n} (expected 'S: ...' or 'P: ...'): {line}", file=sys.stderr)
            continue
        turns.append((speaker, text.strip()))
    return turns


def simulate(turns, case, persona, client, model, fixed_feedback=False) -> dict:
    """Run scripted turns through a SessionRecorder with made-up but realistic timestamps."""
    rec = SessionRecorder(case, persona, client, model)
    t = 0.0
    for speaker, text in turns:
        duration = max(1.0, len(text.split()) / WORDS_PER_S)
        rec.add_turn(speaker, text, t_start=t, t_end=t + duration)
        t += duration + PAUSE_S
    return rec.finish(fixed_feedback=fixed_feedback)


def _openai():
    from openai import OpenAI
    from patient import load_env
    load_env()
    return OpenAI(), os.environ.get("OPENAI_MODEL", "gpt-4o-mini")


def main():
    ap = argparse.ArgumentParser(description="Print a session report, re-run its feedback, or simulate a session.")
    ap.add_argument("path", nargs="?", help="session JSON (default: latest in logs/sessions)")
    ap.add_argument("--regenerate", action="store_true", help="re-run the feedback on a saved session and save")
    ap.add_argument("--simulate", action="store_true",
                    help="read a conversation ('S: ...' / 'P: ...' lines) from stdin and run the full pipeline")
    ap.add_argument("--case", default="asthma_daniel", help="case_id for --simulate (default: asthma_daniel)")
    ap.add_argument("--persona", default="downplayer", help="persona_id for --simulate (default: downplayer)")
    ap.add_argument("--fixed-feedback", action="store_true",
                    help="use a predetermined feedback instead of calling the feedback LLM")
    args = ap.parse_args()

    if args.simulate:
        if args.path or args.regenerate:
            ap.error("--simulate reads from stdin; do not pass a session file or --regenerate")
        case = _find("cases", args.case, "case_id")
        persona = _find("personas", args.persona, "persona_id")
        if sys.stdin.isatty():
            print("Type the conversation, one turn per line as 'S: ...' (student) or 'P: ...' (patient).\n"
                  "Press Ctrl-D on an empty line to finish.", file=sys.stderr)
        turns = parse_script(sys.stdin)
        if not turns:
            raise SystemExit("No turns given.")
        client, model = _openai()
        print_report(simulate(turns, case, persona, client, model, fixed_feedback=args.fixed_feedback))
        return

    if args.path:
        path = Path(args.path)
    else:
        sessions = sorted(SESSIONS_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime)
        if not sessions:
            raise SystemExit(f"No sessions in {SESSIONS_DIR}")
        path = sessions[-1]
    summary = json.loads(path.read_text(encoding="utf-8"))

    if args.regenerate:
        case = _find("cases", summary["session"]["case_id"], "case_id")
        persona = _find("personas", summary["session"]["persona"], "persona_id")
        client, model = (None, None) if args.fixed_feedback else _openai()  # fixed feedback needs no API key
        model = os.environ.get("FEEDBACK_MODEL") or model
        summary["performance_eval"] = evaluate(client, model, case, persona, summary["history"],
                                               session_id=summary["session"]["session_id"],
                                               fixed=args.fixed_feedback)
        path = save(summary)
    summary["path"] = str(path)
    print_report(summary)


if __name__ == "__main__":
    main()
