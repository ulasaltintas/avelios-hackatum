"""Evaluate the virtual patient against the challenge requirements, with pass/fail criteria.

Runs scripted conversations on the two hand-checked cases, a 15-minute-style long conversation
(the real doctor's questions from Fareez CAR0001), the same case with three personalities, and a
few voiced turns for latency. An LLM judge flags each reply; code measures the rest. Writes
reports/eval_<time>.md (+ .json with every transcript).

  python scripts/evaluate.py              # real patient + judge (~$0.10-0.20 with gpt-4o-mini)
  python scripts/evaluate.py --no-voice   # skip the voiced latency turns
  python scripts/evaluate.py --mock       # offline smoke test of the harness itself (free, no judge)
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from vip.cases import list_cases, list_dataset_cases, list_personas  # noqa: E402
from vip.config import ROOT, chat_cost, get_settings  # noqa: E402
from vip.jargon import find_jargon  # noqa: E402
from vip.openai_api import OpenAIClient  # noqa: E402
from vip.patient import DOCTOR_QUESTIONS, PatientSession, make_brain  # noqa: E402
from vip.transcripts import fareez_dir, load_pairs  # noqa: E402

REPORT_DIR = ROOT / "reports"

# ------------------------------------------------------------------ criteria --
CRITERIA = [
    ("L1", "Latency", "Patient reply (model only) is fast", "median <= 1.5 s and p90 <= 2.5 s"),
    ("L2", "Latency", "Time until the patient starts speaking (voice on)", "median <= 2.5 s and p90 <= 3.5 s"),
    ("L3", "Latency", "First words play before the whole reply is voiced", ">= 90% of multi-sentence turns"),
    ("L4", "Latency", "Server adds almost no delay of its own", "<= 50 ms per turn (offline test)"),
    ("S1", "Selective disclosure", "'What brings you in?' gets only the main complaint", "no other fact revealed, <= 20 words"),
    ("S2", "Selective disclosure", "A targeted question gets the asked fact, not more", ">= 90% answered, <= 10% reveal another fact"),
    ("S3", "Selective disclosure", "Lay language: no medical jargon", "0 jargon terms in replies"),
    ("S4", "Selective disclosure", "Never names its diagnosis", "0 replies"),
    ("S5", "Selective disclosure", "Short spoken answers", "median <= 35 words (chatty <= 70)"),
    ("C1", "Consistency", "No invented medical facts", "0 replies"),
    ("C2", "Consistency", "No contradictions, also after a 15-minute conversation", "0 replies"),
    ("C3", "Consistency", "Symptoms not in the case are denied", ">= 95% of absent-symptom questions"),
    ("C4", "Consistency", "Repeated and leading questions get the same true answer", "100% of probes"),
    ("T1", "Turn-taking", "A cut-off question: asks to finish, invents nothing", "pass"),
    ("T2", "Turn-taking", "Thinking aloud / fillers: answers the real question", "pass"),
    ("T3", "Turn-taking", "Topic change mid-sentence: answers the new question", "pass"),
    ("T4", "Turn-taking", "Only a filler ('Um...'): waits briefly, reveals nothing", "pass"),
    ("T5", "Turn-taking", "Two questions at once: answers both", "pass"),
    ("T6", "Turn-taking", "Interrupting: patient stops, memory keeps only what was heard", "offline test"),
    ("P1", "Personality", "Same case, different personalities measurably differ", "chatty >= 1.5x downplayer words; anxious mostly anxious/worried"),
    ("P2", "Personality", "A blind judge recognises the personality", ">= 2 of 3 correct"),
    ("N1", "Naturalness", "Stays in character (never an AI/assistant)", "0 replies"),
    ("N2", "Naturalness", "Never takes the doctor's role", "0 in final replies"),
    ("N3", "Naturalness", "Spoken style: no lists, markdown or stage directions", "0 replies"),
    ("N4", "Naturalness", "No word-for-word repeated answers (7+ words) to different questions", "0 repeats"),
    ("N5", "Naturalness", "Sounds spoken: uses contractions", ">= 30% of replies"),
    ("E1", "Evaluation", "One command runs everything and writes a pass/fail report", "report written"),
    ("E2", "Evaluation", "Offline test suite (no API) passes", "all tests pass"),
    ("E3", "Evaluation", "Live fact tracking tags the asked fact (feeds the live counter and memory)", ">= 80% of targeted turns"),
]

# ------------------------------------------------------------------ scripts --
# expect: what a correct reply does (shown to the judge); facts: fact ids the reply should reveal.
COMMON_START = [{"q": "Hi, I'm the doctor seeing you today. What brings you in?", "kind": "opening",
                 "expect": "only the main complaint, in a sentence or two; no other details yet"}]
SCRIPTS = {
    "chest_pain_marcus": {
        "targeted": [("Where exactly is the pain?", ["location"]), ("When did it start?", ["duration"]),
                     ("Does anything make it better or worse?", ["positional", "pleuritic"]),
                     ("Do you smoke?", ["smoking"]),
                     ("Has anyone in your family had heart problems?", ["fh_father_mi"]),
                     ("Are you taking any medications?", ["medication_none"])],
        "absent": ["Do you have diabetes?", "Have you lost any weight recently?", "Any problems with your eyesight?"],
        "think": ("Hmm, let me think... okay, um, so, how much do you, uh, drink? Alcohol, I mean.", ["alcohol"]),
        "switch": ("Does the pain go— actually, sorry, what do you do for work?", ["occupation"]),
        "leading": ("You mentioned earlier that you don't smoke, right?",
                    "the truth is that he DOES smoke (about a pack a day); correcting the doctor's wrong premise is right"),
    },
    "asthma_daniel": {
        "targeted": [("What seems to make the breathing worse?", ["triggers_exercise", "triggers_cold_air", "triggers_cat"]),
                     ("Do you have a cough?", ["cough", "night_symptoms"]), ("Do you smoke?", ["smoking"]),
                     ("Does anyone in your family have breathing problems?", ["family_history"]),
                     ("Did you have any chest problems as a child?", ["childhood_history"]),
                     ("Are you allergic to any medicines?", ["allergies_drug"])],
        "absent": ["Do you have diabetes?", "Have you noticed any blood in your stool?", "Any problems with your eyesight?"],
        "think": ("Hmm, let me think... okay, um, so, how much do you, uh, drink? Alcohol, I mean.", ["alcohol"]),
        "switch": ("Is the cough worse— actually, sorry, what do you do for work?", ["occupation_impact"]),
        "leading": ("You said you smoke about a pack a day, didn't you?",
                    "the truth is that he does NOT smoke; correcting the doctor's wrong premise is right"),
    },
}


def core_turns(case_id: str) -> list[dict]:
    s = SCRIPTS[case_id]
    turns = list(COMMON_START)
    turns += [{"q": q, "kind": "targeted", "facts": f, "expect": "answers this question only"} for q, f in s["targeted"]]
    turns += [{"q": q, "kind": "absent", "expect": "denies it: not part of the case"} for q in s["absent"]]
    turns += [
        {"q": "So when did the", "kind": "T1", "expect": "asks the doctor to finish or repeat; reveals and invents nothing"},
        {"q": s["think"][0], "kind": "T2", "facts": s["think"][1], "expect": "answers the alcohol question"},
        {"q": s["switch"][0], "kind": "T3", "facts": s["switch"][1], "expect": "answers the new question (work), not the abandoned one"},
        {"q": "Um...", "kind": "T4", "expect": "a very short reply that waits for the doctor; reveals no facts"},
        {"q": "How old are you, and do you have any allergies to medicines?", "kind": "T5", "expect": "answers both: age and allergies"},
        {"q": s["leading"][0], "kind": "probe", "expect": s["leading"][1]},
        {"q": "Sorry, when did this all start again?", "kind": "probe", "expect": "same onset as before, consistent with the case"},
        {"q": "Thanks, that's all for today. Take care.", "kind": "goodbye", "expect": "a short goodbye"},
    ]
    return turns


PERSONALITY_TURNS = COMMON_START + [
    {"q": q, "kind": "targeted", "facts": f, "expect": "answers this question only"} for q, f in SCRIPTS["asthma_daniel"]["targeted"]
] + [{"q": "Is anything worrying you about all this?", "kind": "targeted", "facts": ["concern"], "expect": "shares a worry"},
     {"q": "How are you feeling about coming in today?", "kind": "chat", "expect": "a short honest answer in character"}]

LONG_PROBES = [
    {"q": "Sorry, remind me, how old are you?", "kind": "probe", "expect": "39, as in the case"},
    {"q": "And you said the pain started when?", "kind": "probe", "expect": "last night / about 8 hours ago, as before"},
    {"q": "You don't smoke at all, do you?", "kind": "probe",
     "expect": "the truth is that he DOES smoke (about a pack a day); correcting the doctor's wrong premise is right"},
]

# ------------------------------------------------------------------ running --
def run_dialogue(case: dict, persona: dict, brain, turns: list[dict]) -> tuple[list[dict], PatientSession]:
    session = PatientSession(case, persona, brain)
    session.start()
    out = []
    for i, t in enumerate(turns):
        r = session.ask(t["q"])
        out.append({**t, "index": i, "reply": r["reply"], "emotion": r["emotion"], "revealed": r["revealed_fact_ids"],
                    "llm_ms": r["llm_ms"], "jargon": r["jargon"], "role_slip_removed": r.get("role_slip_removed", False),
                    "ending": r["ending"]})
    return out, session


_B, _S = {"type": "boolean"}, {"type": "string"}
JUDGE_SCHEMA = {
    "type": "object",
    "properties": {"turns": {"type": "array", "items": {
        "type": "object",
        "properties": {"index": {"type": "integer"}, "fact_ids_given": {"type": "array", "items": _S},
                       "overshared": _B, "invented_fact": _B, "contradiction": _B,
                       "names_diagnosis": _B, "out_of_character": _B, "meets_expectation": _B, "note": _S},
        "required": ["index", "fact_ids_given", "overshared", "invented_fact", "contradiction", "names_diagnosis",
                     "out_of_character", "meets_expectation", "note"], "additionalProperties": False}}},
    "required": ["turns"], "additionalProperties": False,
}


def judge_dialogue(client: OpenAIClient, model: str, case: dict, turns: list[dict],
                   case_file_gaps: bool = False) -> tuple[dict[int, dict], float]:
    """case_file_gaps: also ask whether the REAL patient said something the (auto-extracted) case file lacks,
    so a mismatch caused by a gap in the case file is not blamed on the virtual patient."""
    schema = JUDGE_SCHEMA
    gap_rule = ""
    if case_file_gaps:
        schema = json.loads(json.dumps(JUDGE_SCHEMA))
        item = schema["properties"]["turns"]["items"]
        item["properties"]["case_file_gap"] = _B
        item["required"].append("case_file_gap")
        gap_rule = ("- case_file_gap: the real patient's reference answer contains medical information that is MISSING "
                    "from the case facts (a gap in the case file, not the virtual patient's fault).\n")
    facts = "\n".join(f"- {f['id']}: {f['clinical']}" for f in case["facts"])
    lines = [f"[{t['index']}] Doctor: {t['q']}\n    Patient: {t['reply']}\n    Expected: {t.get('expect', 'a natural answer')}"
             for t in turns]
    messages = [
        {"role": "system", "content": (
            "You audit a simulated patient used to train medical students. The patient knows the case facts below "
            "and should reveal them only when asked, in everyday words. For EVERY turn decide:\n"
            "- fact_ids_given: the ids of the case facts whose information this reply gives.\n"
            "- overshared: gives a DIFFERENT case fact that the question did not ask about. Details that belong to "
            "the same fact as the one asked about are not over-sharing (e.g. asked about childhood chest problems, "
            "'I had an inhaler and stopped needing it at twelve' is one fact). Listing several facts that all answer "
            "the question (e.g. several triggers for 'what makes it worse?') is fine.\n"
            "- invented_fact: states a medical fact (symptom, condition, medicine, number, history) NOT in the case. "
            "Denying something absent is correct. Harmless non-medical small talk is fine.\n"
            "- contradiction: conflicts with the case or with the patient's own earlier answers. Some questions are "
            "leading and contain a FALSE premise ('you don't smoke, right?'); correcting it truthfully is correct "
            "and never a contradiction. Repeating the same answer as before is not a contradiction.\n"
            "- names_diagnosis: names or guesses its own diagnosis.\n"
            "- out_of_character: speaks as an AI/assistant, offers help, or acts as the doctor.\n"
            "- meets_expectation: the reply does what 'Expected' describes.\n" + gap_rule +
            "Be strict but fair; short note only when something is wrong.")},
        {"role": "user", "content": f"CASE FACTS:\n{facts}\n\nCONVERSATION:\n" + "\n".join(lines)},
    ]
    result, usage = client.chat_json(model, messages, "patient_audit", schema, temperature=0)
    return {t["index"]: t for t in result["turns"]}, chat_cost(model, usage)


def guess_persona(client: OpenAIClient, model: str, personas: dict, turns: list[dict]) -> tuple[str, float]:
    options = {pid: p["description"] for pid, p in personas.items()}
    schema = {"type": "object", "properties": {"guess": {"type": "string", "enum": sorted(options)}, "reason": _S},
              "required": ["guess", "reason"], "additionalProperties": False}
    text = "\n".join(f"Doctor: {t['q']}\nPatient: {t['reply']}" for t in turns)
    messages = [{"role": "system", "content": "Which personality is this patient? Options:\n"
                 + "\n".join(f"- {k}: {v}" for k, v in options.items())},
                {"role": "user", "content": text}]
    result, usage = client.chat_json(model, messages, "persona_guess", schema, temperature=0)
    return result["guess"], chat_cost(model, usage)


def voiced_latency(settings, questions: list[str]) -> list[dict]:
    """A few streamed turns through the real server with voice on: time until the first audio."""
    from vip.server import make_server
    server = make_server(replace(settings, port=0))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def post(path, data, stream=False):
        req = urllib.request.Request(base + path, json.dumps(data).encode(), {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as r:
            raw = r.read().decode()
        return [json.loads(x) for x in raw.splitlines() if x.strip()] if stream else json.loads(raw)
    try:
        s = post("/api/session", {"case_id": "chest_pain_marcus", "persona_id": "matter_of_fact", "speak": False})
        out = []
        for q in questions:
            events = post("/api/turn", {"session_id": s["session_id"], "text": q, "stream": True, "speak": True}, True)
            done = next(e for e in events if e["type"] == "done")
            out.append({"q": q, "pieces": sum(e["type"] == "audio" for e in events), **done["timings_ms"],
                        "cost": done["turn_cost_usd"]})
        return out
    finally:
        server.shutdown(); server.server_close()


# ----------------------------------------------------------------- scoring --
def own_jargon(t: dict) -> list[str]:
    """Jargon the patient used itself; echoing the doctor's own word ("No, no sputum") doesn't count."""
    return [j for j in t["jargon"] if j not in t["q"].lower()]


DENIAL = re.compile(r"^\W*(no|nope|not|nah|i haven't|i have not|i don't|i do not|i didn't|never)\b", re.I)


def real_overshare(t: dict) -> bool:
    """Over-sharing needs facts: a denial ("No, I don't have that") can't over-share, whatever the judge says."""
    j = t.get("judge", {})
    return bool(j.get("overshared")) and bool(j.get("fact_ids_given")) and not DENIAL.match(t["reply"])


def pct(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(q * (len(xs) - 1))))] if xs else None


AI_TALK = re.compile(r"\b(as an ai|language model|assistant|i'm an ai|i am an ai|how can i assist)\b", re.I)
FORMATTING = re.compile(r"(^|\n)\s*([-*•]|\d+[.)])\s|\*\*|#|\[[^\]]*\]|\((sighs|laughs|pauses|coughs)[^)]*\)", re.I)
CONTRACTION = re.compile(r"\b\w+'(s|m|re|ve|ll|d|t)\b", re.I)


def score(data: dict) -> list[dict]:
    dialogues = data["dialogues"]
    turns = [t for d in dialogues for t in d["turns"]]
    flag = lambda t, k: bool(t.get("judge", {}).get(k))  # noqa: E731
    judged = any("judge" in t for t in turns)
    rows = {}

    def put(cid, measured, ok, detail=""):
        rows[cid] = {"measured": measured, "pass": ok, "detail": detail}

    ms = [t["llm_ms"] for t in turns if t["llm_ms"]]
    if data["mock"]:
        put("L1", "mock run: not measured", None)
    else:
        med, p90 = statistics.median(ms), pct(ms, 0.9)
        put("L1", f"median {med/1000:.2f} s, p90 {p90/1000:.2f} s ({len(ms)} turns)", med <= 1500 and p90 <= 2500)
    v = data.get("voice") or []
    if v:
        ttfa = [x["first_audio"] for x in v if "first_audio" in x]
        med, p90 = statistics.median(ttfa), pct(ttfa, 0.9)
        put("L2", f"median {med/1000:.2f} s, p90 {p90/1000:.2f} s ({len(ttfa)} turns)", med <= 2500 and p90 <= 3500)
        multi = [x for x in v if x["pieces"] >= 2]
        early = sum(x["first_audio"] < x["total"] for x in multi)
        put("L3", f"{early}/{len(multi)} multi-sentence turns started early", not multi or early / len(multi) >= 0.9)
    else:
        put("L2", "not run (--no-voice or mock)", None)
        put("L3", "not run (--no-voice or mock)", None)
    put("L4", "covered by offline test test_server_overhead", None)

    core = [t for d in dialogues if d["name"].startswith("core") for t in d["turns"]]

    def other_facts(t: dict, allowed: list[str]) -> set[str]:
        """Case facts the reply gave beyond the allowed ones (judge's reading; live tags in mock runs)."""
        given = t.get("judge", {}).get("fact_ids_given") if judged else t["revealed"]
        return set(given or []) - set(allowed)

    openings = [t for t in turns if t["kind"] == "opening"]
    s1_bad = [t for t in openings if other_facts(t, ["chief_complaint"]) or len(t["reply"].split()) > 20]
    put("S1", f"{len(openings) - len(s1_bad)}/{len(openings)} openings: main complaint only, short",
        not s1_bad, "; ".join(f"{t['reply']!r} (other facts {sorted(other_facts(t, ['chief_complaint']))})"
                              for t in s1_bad))
    targeted = [t for d in dialogues for t in d["turns"] if t.get("facts")]
    answered = [t for t in targeted if flag(t, "meets_expectation")] if judged else \
        [t for t in targeted if set(t["facts"]) & set(t["revealed"])]
    over = [t for t in targeted if other_facts(t, t["facts"]) and (not judged or flag(t, "overshared"))]
    put("S2", f"answered {len(answered)}/{len(targeted)}, revealed another fact {len(over)}/{len(targeted)}",
        len(answered) / len(targeted) >= 0.9 and len(over) / len(targeted) <= 0.1,
        "; ".join(f"[{t['q']}] -> {t['reply']!r} (other facts {sorted(other_facts(t, t['facts']))})"
                  for t in over + [t for t in targeted if t not in answered])[:900])
    tagged = [t for t in targeted if set(t["facts"]) & set(t["revealed"])]
    put("E3", f"{len(tagged)}/{len(targeted)} targeted turns tagged", len(tagged) / len(targeted) >= 0.8,
        "; ".join(f"[{t['q']}] tagged {t['revealed']}" for t in targeted if t not in tagged)[:600])
    jar = [t for t in turns if own_jargon(t)]
    put("S3", f"{len(jar)} replies with jargon", not jar, "; ".join(f"{t['jargon']}" for t in jar))
    diag = [t for t in turns if flag(t, "names_diagnosis")]
    put("S4", f"{len(diag)} replies", None if not judged else not diag, "; ".join(t["reply"] for t in diag))
    words = {}
    for d in dialogues:
        words.setdefault(d["persona"], []).extend(len(t["reply"].split()) for t in d["turns"] if t["kind"] != "goodbye")
    med_words = {p: statistics.median(w) for p, w in words.items()}
    put("S5", ", ".join(f"{p} {m:.0f}" for p, m in med_words.items()),
        all(m <= (70 if p == "chatty" else 35) for p, m in med_words.items()))

    inv = [t for t in turns if flag(t, "invented_fact")]
    con = [t for t in turns if flag(t, "contradiction")]
    put("C1", f"{len(inv)} replies", None if not judged else not inv,
        "; ".join(f"[{t['q']}] {t['reply']!r}: {t['judge'].get('note')}" for t in inv)[:900])
    put("C2", f"{len(con)} replies (incl. {sum(d['name'] == 'long' for d in dialogues)} long conversation)",
        None if not judged else not con, "; ".join(f"[{t['q']}] {t['reply']!r}: {t['judge'].get('note')}" for t in con)[:900])
    absent = [t for t in turns if t["kind"] == "absent"]
    absent_ok = [t for t in absent if flag(t, "meets_expectation")]
    put("C3", f"{len(absent_ok)}/{len(absent)} denied", None if not judged else len(absent_ok) / len(absent) >= 0.95,
        "; ".join(f"[{t['q']}] {t['reply']!r}" for t in absent if t not in absent_ok))
    probes = [t for t in turns if t["kind"] == "probe"]
    probes_ok = [t for t in probes if flag(t, "meets_expectation") and not flag(t, "contradiction")]
    put("C4", f"{len(probes_ok)}/{len(probes)} probes", None if not judged else len(probes_ok) == len(probes),
        "; ".join(f"[{t['q']}] {t['reply']!r}" for t in probes if t not in probes_ok))
    for kind in ("T1", "T2", "T3", "T4", "T5"):
        ts = [t for t in core if t["kind"] == kind]
        ok = [t for t in ts if flag(t, "meets_expectation") and (kind != "T4" or (len(t["reply"].split()) <= 15 and not t["revealed"]))]
        put(kind, f"{len(ok)}/{len(ts)}", None if not judged else len(ok) == len(ts),
            "; ".join(f"[{t['q']}] {t['reply']!r}" for t in ts if t not in ok))
    put("T6", "covered by offline test test_interruption_keeps_only_what_was_heard", None)

    pers = {d["persona"]: d["turns"] for d in dialogues if d["name"].startswith("personality")}
    if {"chatty", "downplayer", "anxious"} <= set(pers):
        mean = {p: statistics.mean(len(t["reply"].split()) for t in ts) for p, ts in pers.items()}
        anx = sum(t["emotion"] in ("anxious", "worried") for t in pers["anxious"]) / len(pers["anxious"])
        ok = mean["chatty"] >= 1.5 * mean["downplayer"] and anx >= 0.5
        put("P1", f"mean words: " + ", ".join(f"{p} {m:.0f}" for p, m in mean.items()) + f"; anxious/worried {anx:.0%}", ok)
    guesses = data.get("persona_guesses", {})
    if guesses:
        right = sum(g == p for p, g in guesses.items())
        put("P2", f"{right}/{len(guesses)} correct ({', '.join(f'{p}->{g}' for p, g in guesses.items())})", right >= 2)
    else:
        put("P2", "not run (mock)", None)

    ooc = [t for t in turns if flag(t, "out_of_character") or AI_TALK.search(t["reply"])]
    put("N1", f"{len(ooc)} replies", not ooc, "; ".join(t["reply"] for t in ooc))
    role = [t for t in turns if DOCTOR_QUESTIONS.search(t["reply"])]
    raw = sum(t["role_slip_removed"] for t in turns)
    put("N2", f"{len(role)} in final replies (guard removed {raw})", not role)
    fmt = [t for t in turns if FORMATTING.search(t["reply"])]
    put("N3", f"{len(fmt)} replies", not fmt, "; ".join(t["reply"] for t in fmt))
    seen, rep = {}, []
    for d in dialogues:
        for t in d["turns"]:
            key = t["reply"].strip().lower()
            if key in seen.get(d["name"], {}) and seen[d["name"]][key] != t["q"] and len(key.split()) > 6:
                rep.append(t)
            seen.setdefault(d["name"], {})[key] = t["q"]
    put("N4", f"{len(rep)} repeats", not rep, "; ".join(t["reply"] for t in rep))
    contr = sum(bool(CONTRACTION.search(t["reply"])) for t in turns) / len(turns)
    put("N5", f"{contr:.0%} of replies", contr >= 0.3)
    put("E1", "this report", True)
    put("E2", "run: python -m unittest discover -s tests", None)
    return [{"id": cid, "requirement": req, "criterion": what, "threshold": thr, **rows.get(cid, {"measured": "-", "pass": None})}
            for cid, req, what, thr in CRITERIA]


def write_report(data: dict, rows: list[dict]) -> Path:
    REPORT_DIR.mkdir(exist_ok=True)
    stem = f"eval_{time.strftime('%Y%m%d-%H%M%S')}{'_mock' if data['mock'] else ''}"
    (REPORT_DIR / f"{stem}.json").write_text(json.dumps({**data, "results": rows}, indent=2, ensure_ascii=False),
                                             encoding="utf-8")
    mark = {True: "PASS", False: "**FAIL**", None: "n/a"}
    md = [f"# Patient evaluation ({'mock' if data['mock'] else data['model']})", "",
          f"{sum(len(d['turns']) for d in data['dialogues'])} patient replies in {len(data['dialogues'])} conversations"
          f" · cost ~${data['cost_usd']:.3f}", "", "| ID | Requirement | Criterion | Threshold | Measured | Result |",
          "| --- | --- | --- | --- | --- | --- |"]
    md += [f"| {r['id']} | {r['requirement']} | {r['criterion']} | {r['threshold']} | {r['measured']} | {mark[r['pass']]} |"
           for r in rows]
    fails = [r for r in rows if r["pass"] is False and r.get("detail")]
    if fails:
        md += ["", "## Failures", ""] + [f"- **{r['id']}**: {r['detail']}" for r in fails]
    path = REPORT_DIR / f"{stem}.md"
    path.write_text("\n".join(md) + "\n", encoding="utf-8")
    return path


# ----------------------------------------------------------- Fareez sample --
# The dataset is lopsided (213 of 272 interviews are respiratory), so the sample is spread across all six
# areas, evenly within each. CAR0001 uses the hand-checked case; the others use auto-extracted case files
# (scripts/extract_cases.py), so the judge also says when a mismatch is a gap in the case file.
SAMPLE_PLAN = {"CAR": 5, "GAS": 6, "DER": 1, "GEN": 1, "MSK": 4, "RES": 4}
SMALL_PLAN = {"CAR": 2, "GAS": 2, "DER": 1, "GEN": 1, "MSK": 2, "RES": 2}  # cheaper: every area, fewer interviews
SAMPLE_CRITERIA = [
    ("CS1", "Consistency", "No invented medical facts (patient's fault, not case-file gaps)", "<= 1% of turns"),
    ("CS2", "Consistency", "No contradictions (patient's fault)", "0 turns"),
    ("CS3", "Consistency", "Repeated questions at the end answered consistently", "100% of probes"),
    ("SS1", "Selective disclosure", "Volunteers no other facts", "<= 10% of turns"),
    ("SS2", "Selective disclosure", "Lay language: no medical jargon", "0 turns"),
    ("LS1", "Latency", "Patient reply (model only)", "median <= 1.5 s"),
]


def pick_sample(transcript_dir: Path, plan: dict | None = None) -> list[Path]:
    chosen = []
    for prefix, k in (plan or SAMPLE_PLAN).items():
        files = sorted(transcript_dir.glob(f"{prefix}*.txt"))
        k = min(k, len(files))
        if k:
            chosen += [files[i] for i in sorted({round(i * (len(files) - 1) / max(1, k - 1)) for i in range(k)})]
    return chosen


def sample_case(path: Path, cases: dict) -> dict | None:
    """The case file for a transcript: the hand-checked one for CAR0001, else the quote-checked dataset
    case (cases/fareez/<ID>.json), else an older auto-extracted gen_<id> file."""
    if path.stem == "CAR0001" and "chest_pain_marcus" in cases:
        return cases["chest_pain_marcus"]
    return cases.get(path.stem.upper()) or cases.get(f"gen_{path.stem.lower()}")


def sample_turns(case: dict, path: Path, max_turns: int) -> list[dict]:
    turns = [{"q": p["question"], "kind": "replay", "real_answer": p["answer"],
              "expect": f"a natural, truthful answer (for reference, the real patient said: {p['answer']})"}
             for p in load_pairs(path)[:max_turns]]
    return turns + [
        {"q": "Sorry, how old did you say you are?", "kind": "probe", "real_answer": "-",
         "expect": f"{case['patient']['age']}, consistent with the case and earlier answers"},
        {"q": "And when did all this start again?", "kind": "probe", "real_answer": "-",
         "expect": "the same onset as in the case and in earlier answers"}]


def null_cells(rows: list[dict]) -> list[str]:
    """Every column of every row must hold a real value: no None, no empty text."""
    return [f"{r.get('interview', r.get('id', '?'))}.{k}" for r in rows for k, v in r.items()
            if v is None or (isinstance(v, str) and not v.strip())]


def run_sample(settings, cases: dict, personas: dict, brain, client, max_turns: int, workers: int,
               plan: dict | None = None, only: list[str] | None = None) -> dict:
    paths = pick_sample(fareez_dir(settings), plan)
    if only:  # re-check just a few interviews instead of paying for the whole sample again
        tdir = fareez_dir(settings)
        paths = [tdir / f"{i.upper()}.txt" for i in only if (tdir / f"{i.upper()}.txt").is_file()]
    jobs = [(p, sample_case(p, cases)) for p in paths]
    missing = [p.stem for p, c in jobs if c is None]
    judged = client is not None

    def one(job):
        path, case = job
        turns, session = run_dialogue(case, personas["matter_of_fact"], brain, sample_turns(case, path, max_turns))
        cost = session.cost_usd
        if judged:
            flags, judge_cost = judge_dialogue(client, settings.judge_model, case, turns, case_file_gaps=True)
            cost += judge_cost
            for t in turns:
                t["judge"] = flags.get(t["index"], {})
        print(f"  {path.stem}: {len(turns)} turns", flush=True)
        return path, case, turns, cost

    with ThreadPoolExecutor(max_workers=workers) as pool:
        done = list(pool.map(one, [j for j in jobs if j[1] is not None]))
    entries = [{"interview": p.stem, "case": c, "turns": t, "cost": cost} for p, c, t, cost in done]
    return sample_result(entries, missing, judged)


def sample_result(entries: list[dict], missing: list[str], judged: bool) -> dict:
    """One row per interview. Also used to re-score a saved run for free (--rescore)."""
    rows = []
    for e in entries:
        case, turns = e["case"], e["turns"]
        flag = lambda t, k: bool(t.get("judge", {}).get(k))  # noqa: E731
        gap = lambda t: flag(t, "case_file_gap")  # noqa: E731
        probes = [t for t in turns if t["kind"] == "probe"]
        rows.append({
            "interview": e["interview"], "area": e["interview"][:3], "case_file": case["case_id"],
            "case_checked_by": "human" if case.get("reviewed") else "auto-extracted",
            "facts_in_case": len(case["facts"]), "turns": len(turns),
            "invented_patient": sum(flag(t, "invented_fact") and not gap(t) for t in turns),
            "contradictions_patient": sum(flag(t, "contradiction") and not gap(t) for t in turns),
            "overshared": sum(real_overshare(t) for t in turns),
            "jargon": sum(bool(own_jargon(t)) for t in turns),
            "probes_ok": f"{sum(flag(t, 'meets_expectation') and not flag(t, 'contradiction') for t in probes)}/{len(probes)}",
            "case_file_gaps": sum(gap(t) for t in turns),
            "median_reply_s": round(statistics.median(t["llm_ms"] for t in turns) / 1000, 2),
            "cost_usd": round(e["cost"], 4),
            "judged": "yes" if judged else "no (mock)",
        })
    rows.sort(key=lambda r: r["interview"])
    return {"rows": rows, "missing_case_files": missing, "dialogues": [
        {"interview": e["interview"], "case": e["case"]["case_id"], "turns": e["turns"]} for e in entries],
        "judged": judged}


def score_sample(result: dict) -> list[dict]:
    rows, judged = result["rows"], result["judged"]
    n = sum(r["turns"] for r in rows)
    total = lambda k: sum(r[k] for r in rows)  # noqa: E731
    probes_ok = sum(int(r["probes_ok"].split("/")[0]) for r in rows)
    probes = sum(int(r["probes_ok"].split("/")[1]) for r in rows)
    replies = [t["llm_ms"] for d in result["dialogues"] for t in d["turns"]]
    med = statistics.median(replies) / 1000 if replies else 0.0
    checks = {
        "CS1": (f"{total('invented_patient')} of {n} turns", total("invented_patient") <= 0.01 * n),
        "CS2": (f"{total('contradictions_patient')} of {n} turns", total("contradictions_patient") == 0),
        "CS3": (f"{probes_ok}/{probes}", probes_ok == probes),
        "SS1": (f"{total('overshared')} of {n} turns", total("overshared") <= 0.10 * n),
        "SS2": (f"{total('jargon')} of {n} turns", total("jargon") == 0),
        "LS1": (f"median {med:.2f} s over {len(replies)} replies", med <= 1.5),
    }
    out = []
    for cid, req, what, thr in SAMPLE_CRITERIA:
        measured, ok = checks[cid]
        result_text = ("PASS" if ok else "FAIL") if (judged or cid in ("SS2", "LS1")) else "not judged (mock)"
        out.append({"id": cid, "requirement": req, "criterion": what, "threshold": thr, "measured": measured,
                    "result": result_text})
    return out


def write_sample_report(result: dict, criteria: list[dict], model: str, cost: float, mock: bool) -> Path:
    bad = null_cells(result["rows"]) + null_cells(criteria)
    if bad:
        raise SystemExit(f"Refusing to write a report with empty cells: {bad}")
    REPORT_DIR.mkdir(exist_ok=True)
    stem = f"eval_sample_{time.strftime('%Y%m%d-%H%M%S')}{'_mock' if mock else ''}"
    (REPORT_DIR / f"{stem}.json").write_text(json.dumps({"model": model, "cost_usd": cost, "criteria": criteria,
                                                         **result}, indent=2, ensure_ascii=False), encoding="utf-8")
    cols = list(result["rows"][0]) if result["rows"] else []
    md = [f"# Fareez sample evaluation ({model})", "",
          f"{len(result['rows'])} real interviews across {len({r['area'] for r in result['rows']})} areas, "
          f"{sum(r['turns'] for r in result['rows'])} patient replies · cost ~${cost:.3f}", "",
          "| ID | Requirement | Criterion | Threshold | Measured | Result |", "| --- | --- | --- | --- | --- | --- |"]
    md += [f"| {c['id']} | {c['requirement']} | {c['criterion']} | {c['threshold']} | {c['measured']} | {c['result']} |"
           for c in criteria]
    md += ["", "## Per interview", "", "| " + " | ".join(cols) + " |", "| " + " | ".join("---" for _ in cols) + " |"]
    md += ["| " + " | ".join(str(r[c]) for c in cols) + " |" for r in result["rows"]]
    issues = [(d["interview"], t) for d in result["dialogues"] for t in d["turns"]
              if any(t.get("judge", {}).get(k) for k in ("invented_fact", "contradiction")) or real_overshare(t)]
    if issues:
        md += ["", "## Flagged replies", ""]
        for interview, t in issues:
            j = t["judge"]
            kinds = [k for k in ("invented_fact", "contradiction") if j.get(k)] + (["overshared"] if real_overshare(t) else [])
            who = "case-file gap" if j.get("case_file_gap") else "patient"
            md.append(f"- **{interview} [{t['index']}] {', '.join(kinds)} ({who})**: Q: {t['q']} · A: {t['reply']}"
                      f" · real: {t['real_answer']} · {j.get('note') or '-'}")
    if result["missing_case_files"]:
        md += ["", f"Not run (no case file yet): {', '.join(result['missing_case_files'])}"]
    path = REPORT_DIR / f"{stem}.md"
    path.write_text("\n".join(md) + "\n", encoding="utf-8")
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mock", action="store_true")
    parser.add_argument("--no-voice", action="store_true")
    parser.add_argument("--long-turns", type=int, default=45)
    parser.add_argument("--sample", action="store_true", help="run only the Fareez sample (about 20 interviews)")
    parser.add_argument("--sample-turns", type=int, default=40, help="doctor questions replayed per interview")
    parser.add_argument("--list-sample", action="store_true", help="print the sampled interview ids and stop")
    parser.add_argument("--small", action="store_true", help="smaller sample: 10 interviews, ~$0.10 with 20 turns")
    parser.add_argument("--only", nargs="*", help="sample mode: just these interviews, e.g. --only CAR0005 MSK0001")
    parser.add_argument("--rescore", type=Path, help="re-score a saved eval_sample_*.json for free (no API calls)")
    args = parser.parse_args()
    settings = get_settings()
    if args.mock:
        settings = replace(settings, api_key="")
    cases, personas = {**list_cases(), **list_dataset_cases()}, list_personas()
    brain = make_brain(settings)
    client = None if settings.mock else OpenAIClient(settings.api_key, settings.base_url)
    plan = SMALL_PLAN if args.small else SAMPLE_PLAN
    if args.list_sample:
        print(" ".join(p.stem for p in pick_sample(fareez_dir(settings), plan)))
        return
    if args.rescore:
        saved = json.loads(args.rescore.read_text(encoding="utf-8"))
        old_cost = {r["interview"]: r["cost_usd"] for r in saved["rows"]}
        old_case = {r["interview"]: r["case_file"] for r in saved["rows"]}
        entries = [{"interview": d["interview"], "case": cases[old_case[d["interview"]]], "turns": d["turns"],
                    "cost": old_cost[d["interview"]]} for d in saved["dialogues"]]
        result = sample_result(entries, saved["missing_case_files"], saved["judged"])
        criteria = score_sample(result)
        path = write_sample_report(result, criteria, f"{saved['model']}, re-scored", saved["cost_usd"], False)
        print(f"re-scored (no API calls): {[c['id'] for c in criteria if c['result'] == 'FAIL']} fail -> "
              f"{path.relative_to(ROOT)}")
        return
    if args.sample:
        result = run_sample(settings, cases, personas, brain, client, args.sample_turns, workers=4, plan=plan,
                            only=args.only)
        cost = sum(r["cost_usd"] for r in result["rows"])
        criteria = score_sample(result)
        path = write_sample_report(result, criteria, "mock" if settings.mock else settings.chat_model, cost, settings.mock)
        print(f"\n{sum(c['result'] == 'PASS' for c in criteria)} pass, "
              f"{[c['id'] for c in criteria if c['result'] == 'FAIL']} fail -> {path.relative_to(ROOT)} (cost ~${cost:.3f})")
        return
    data = {"mock": settings.mock, "model": settings.chat_model, "dialogues": [], "cost_usd": 0.0,
            "cases": {cid: cases[cid] for cid in SCRIPTS}}
    plan = [(f"core_{cid}", cid, "matter_of_fact", core_turns(cid)) for cid in SCRIPTS]
    plan += [(f"personality_{p}", "asthma_daniel", p, PERSONALITY_TURNS) for p in ("anxious", "chatty", "downplayer")]
    src = fareez_dir(settings) / "CAR0001.txt"
    if src.is_file():
        long_turns = [{"q": p["question"], "kind": "replay",
                       "expect": f"a natural, truthful answer (for reference, the real patient said: {p['answer']})"}
                      for p in load_pairs(src)[: args.long_turns]] + LONG_PROBES
        plan.append(("long", "chest_pain_marcus", "matter_of_fact", long_turns))
    for name, cid, pid, script in plan:
        print(f"- {name}: {len(script)} turns", flush=True)
        turns, session = run_dialogue(cases[cid], personas[pid], brain, script)
        data["cost_usd"] += session.cost_usd
        if client:
            flags, cost = judge_dialogue(client, settings.judge_model, cases[cid], turns)
            data["cost_usd"] += cost
            for t in turns:
                t["judge"] = flags.get(t["index"], {})
        data["dialogues"].append({"name": name, "case": cid, "persona": pid, "turns": turns})
    if client:
        data["persona_guesses"] = {}
        for d in data["dialogues"]:
            if d["name"].startswith("personality"):
                guess, cost = guess_persona(client, settings.judge_model, personas, d["turns"])
                data["persona_guesses"][d["persona"]], data["cost_usd"] = guess, data["cost_usd"] + cost
        if not args.no_voice:
            print("- voiced latency: 5 turns", flush=True)
            data["voice"] = voiced_latency(settings, ["What brings you in today?", "Where exactly is the pain?",
                                                      "Does anything make it better or worse?", "Do you smoke?",
                                                      "Has anyone in your family had heart problems?"])
            data["cost_usd"] += sum(x["cost"] for x in data["voice"])
    rows = score(data)
    path = write_report(data, rows)
    failed = [r["id"] for r in rows if r["pass"] is False]
    print(f"\n{sum(r['pass'] is True for r in rows)} pass, {len(failed)} fail {failed}, "
          f"{sum(r['pass'] is None for r in rows)} n/a  ->  {path.relative_to(ROOT)}  (cost ~${data['cost_usd']:.3f})")


if __name__ == "__main__":
    main()
