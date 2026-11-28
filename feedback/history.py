"""The conversation, in the two shapes the feedback code needs.

vip keeps the conversation as PatientSession.history:
    {"role": "doctor"|"patient", "text", "emotion"?, "revealed"?, "interrupted"?, "at"?}

to_turns() turns it into numbered turns for the checklist and the report:
    {"turn", "speaker": "student"|"patient", "t_start", "t_end", "text", "facts_revealed",
     "emotional_cue", "patient_emotion", "interrupted_by_student"}

Times are approximate: vip records one timestamp per entry ("at", seconds into the consultation: when the
question arrived, when the reply was ready), so t_end is when the next entry arrived. Older saved
conversations have no "at"; their times are None.
"""
from __future__ import annotations


def transcript_text(history: list[dict]) -> str:
    return "\n".join(f"{'Student' if t['role'] == 'doctor' else 'Patient'}: {t['text']}" for t in history)


def to_turns(history: list[dict]) -> list[dict]:
    turns = []
    for i, entry in enumerate(history):
        start = entry.get("at")
        following = history[i + 1].get("at") if i + 1 < len(history) else None
        patient = entry["role"] == "patient"
        turns.append({
            "turn": i + 1,
            "speaker": "patient" if patient else "student",
            "t_start": start,
            "t_end": following if following is not None else start,
            "text": entry["text"],
            "facts_revealed": list(entry.get("revealed", [])) if patient else [],
            "emotional_cue": [],  # filled in by feedback.checklist from the end-of-session call
            "patient_emotion": entry.get("emotion") if patient else None,
            "interrupted_by_student": bool(entry.get("interrupted")) if patient else False,
        })
    return turns


def numbered_transcript(turns: list[dict]) -> str:
    """The transcript with turn numbers and the patient's own emotion tags, for the checklist prompt."""
    lines = []
    for t in turns:
        line = f"[{t['turn']}] {t['speaker'].upper()}: {t['text']}"
        if t["speaker"] == "patient" and t["patient_emotion"]:
            line += f"   (emotion: {t['patient_emotion']})"
        lines.append(line)
    return "\n".join(lines)
