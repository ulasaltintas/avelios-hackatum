"""Print a finished consultation (a logs/results/*.json file) as a readable report in the terminal."""
from __future__ import annotations

from .checklist import GROUPS
from .history import to_turns

MARK = {"yes": "✓", "no": "✗", "n_a": "-"}


def _seconds(value) -> str:
    return f"{value:>6.1f}s" if isinstance(value, (int, float)) else "     - "


def print_report(record: dict) -> None:
    comm = record.get("communication") or {}
    turns = comm.get("turns") or to_turns(record.get("conversation", []))
    patient = record.get("patient") or {}
    end = turns[-1]["t_end"] if turns else None
    length = f" · {int(end) // 60}m {int(end) % 60:02d}s" if isinstance(end, (int, float)) else ""
    print(f"\n=== {patient.get('name', '?')} · {record.get('case_id', '?')} · {record.get('persona', '?')}{length} ===\n")

    for t in turns:
        who = "Student" if t["speaker"] == "student" else "Patient"
        mood = t["patient_emotion"] if t["patient_emotion"] not in (None, "neutral") else ""
        cut = " [cut off]" if t["interrupted_by_student"] else ""
        print(f"[{t['turn']:>2}] {_seconds(t['t_start'])}  {who}{f' ({mood})' if mood else ''}: {t['text']}{cut}")
        if t["facts_revealed"]:
            print(f"{'':13}+ facts: {', '.join(t['facts_revealed'])}")

    cov = record.get("coverage")
    if cov:
        key = f", key facts {cov['key_percent']}%" if cov.get("key_percent") is not None else ""
        method = {"evidence": "checked against the transcript", "live": "live estimate"}.get(
            record.get("coverage_method"), "")
        print(f"\nHistory coverage: {cov['percent']}% of all facts{key}" + (f"  ({method})" if method else ""))
        for cat in cov.get("categories", []):
            n = len(cat["found"]) + len(cat["partial"]) + len(cat["missed"])
            partial = f" +{len(cat['partial'])} partly" if cat["partial"] else ""
            missed = f"   missed: {', '.join(f['id'] for f in cat['missed'])}" if cat["missed"] else ""
            print(f"  {cat['category']:<31} {len(cat['found'])}/{n}{partial}{missed}")

    if comm.get("total"):  # older results (1-5 scores) have no "total" and are skipped here
        total = comm["total"]
        print(f"\nCommunication (Calgary-Cambridge): {total['yes']} of {total['applicable']} points"
              + ("  (FIXED placeholder, no LLM)" if comm.get("fixed") else ""))
        for group, label in GROUPS.items():
            s = comm["sections"][group]
            print(f"  {label:<27} {s['yes']}/{s['applicable']}")
            for item in (c for c in comm["checklist"] if c["group"] == group):
                turns_cited = f" [turn {', '.join(map(str, item['evidence_turns']))}]" if item["evidence_turns"] else ""
                print(f"    {MARK[item['rating']]} {item['label']:<44}{turns_cited} {item['comment']}")
        if comm.get("jargon_used"):
            print(f"\nJargon you used: {', '.join(comm['jargon_used'])}")

    check = record.get("diagnosis_check")
    if check:
        verdict = {"correct": "CORRECT", "partly": "PARTLY RIGHT", "incorrect": "INCORRECT",
                   "not_stated": "NOT GIVEN"}[check["verdict"]]
        said = f' (you said "{check["stated"]}", turn {", ".join(map(str, check["evidence_turns"]))})' if check["stated"] else ""
        print(f"\nYour diagnosis: {verdict}{said}\n  {check['explanation']}\n  Case diagnosis: {record.get('diagnosis')}")
    if record.get("too_short"):
        print("\nToo little conversation to give feedback.")

    fb = record.get("feedback")
    if fb:
        for title, key in (("What went well", "strengths"), ("What to improve", "improvements")):
            if fb.get(key):
                print(f"\n{title}")
                for line in fb[key]:
                    print(f"  - {line}")
    if record.get("feedback_note"):
        print(f"\nNote: {record['feedback_note']}")
    if record.get("saved_to"):
        print(f"\nSaved to {record['saved_to']}")
