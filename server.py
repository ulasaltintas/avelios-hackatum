"""Web API for the virtual patient, used by the React frontend.

Run: python -m uvicorn server:app --port 8000   (or `npm run dev` in frontend/, which starts both)
Every LLM call goes through traced_chat -> logs/traces.jsonl.
"""
import json
import os
import queue
import random
import re
import sys
import threading

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from openai import OpenAI
from pydantic import BaseModel

from patient import (MAX_REPLY_TOKENS, ROOT, build_system_prompt, case_paths, is_goodbye, load_env,
                     with_goodbye_note)
from tracing import new_session_id, traced_chat

load_env()
client = OpenAI()
MODEL = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
app = FastAPI()

# Fareez cases have no "specialty" field: derive it from the case id prefix (RES0001 -> respiratory).
PREFIX_SPECIALTY = {"RES": "respiratory", "CAR": "cardiology", "GAS": "gastro", "MSK": "msk"}
# Onboarding personality id -> persona file.
PERSONA_FILE = {"anxious": "anxious", "downplaying": "downplayer", "chatty": "chatty",
                "reserved": "reserved", "frustrated": "frustrated", "sceptical": "sceptical"}

sessions: dict[str, dict] = {}


def load_cases():
    cases = [json.loads(p.read_text()) for p in case_paths()]
    if not cases:
        print("WARNING: no cases in cases/ (run `git pull`, or python extract_cases.py). "
              "Using the single demo patient, so every session will be the same.", file=sys.stderr)
    return cases or [json.loads((ROOT / "cases" / "asthma_daniel.json").read_text())]


def age_years(case):
    """'52 years' -> 52, '2 and a half months' -> 0, unknown -> None."""
    age = str(case["patient"].get("age") or "")
    m = re.search(r"(\d+)", age)  # also "almost 75 years"
    if not m:
        return None
    return 0 if re.search(r"month|week|day", age, re.IGNORECASE) else int(m.group(1))


def matches(case, specialties):
    specialty = case.get("specialty") or PREFIX_SPECIALTY.get(case["case_id"][:3])
    carer = case.get("speaker", "patient").lower() != "patient"
    age = age_years(case)
    return (specialty in specialties
            or ("paediatrics" in specialties and (carer or (age is not None and age < 16)))
            or ("geriatrics" in specialties and age is not None and age >= 65))


class Preferences(BaseModel):
    specialties: list[str] = []
    skills: list[str] = []
    personalities: list[str] = []
    difficulty: str = "realistic"


class ChatIn(BaseModel):
    session_id: str
    message: str


@app.post("/api/session")
def create_session(prefs: Preferences):
    cases = load_cases()
    picked = [c for c in cases if matches(c, prefs.specialties)]
    note = None
    if prefs.specialties and not picked:
        note = "No transcript cases for your chosen specialties yet, so here is a random case."
    case = random.choice(picked or cases)

    persona_ids = [PERSONA_FILE[p] for p in prefs.personalities if p in PERSONA_FILE] or list(PERSONA_FILE.values())
    persona = json.loads((ROOT / "personas" / f"{random.choice(persona_ids)}.json").read_text())

    sid = new_session_id()
    # The doctor (student) speaks first, so the conversation starts with only the system prompt.
    sessions[sid] = {
        "messages": [{"role": "system", "content": build_system_prompt(case, persona, prefs.difficulty)}],
        "tags": {"app": "patient-web", "case": case["case_id"], "persona": persona["persona_id"],
                 "difficulty": prefs.difficulty},
    }
    p = case["patient"]
    # Never send the diagnosis or facts to the browser: the student must find them out.
    return {
        "session_id": sid,
        "patient": {"name": p.get("name"), "age": p.get("age"), "gender": p.get("gender")},
        "speaker": case.get("speaker", "patient"),
        "persona": persona["persona_id"],
        "note": note,
    }


@app.post("/api/chat")
def chat(body: ChatIn):
    session = sessions.get(body.session_id)
    if session is None:
        raise HTTPException(404, "Unknown session; start a new patient.")
    if session.get("ended"):
        raise HTTPException(409, "This consultation has ended; start a new patient.")
    # A goodbye from the doctor ends the session in code (not left to the model): the patient gets one
    # last turn to say goodbye, and every later message is refused.
    ending = is_goodbye(body.message)
    if ending:
        session["ended"] = True
    messages = session["messages"]
    messages.append({"role": "user", "content": body.message})

    tokens: queue.Queue = queue.Queue()

    def run():
        try:
            send = with_goodbye_note(messages) if ending else list(messages)
            reply = traced_chat(client, model=MODEL, messages=send, temperature=0.9,
                                max_completion_tokens=MAX_REPLY_TOKENS,
                                session_id=body.session_id, tags=session["tags"], on_token=tokens.put)
            messages.append({"role": "assistant", "content": reply})
        except Exception as e:  # traced_chat already logged it
            messages.pop()  # forget the unanswered question
            tokens.put(f"\n[error: {type(e).__name__}]")
        finally:
            tokens.put(None)

    threading.Thread(target=run, daemon=True).start()

    def stream():
        while (piece := tokens.get()) is not None:
            yield piece

    return StreamingResponse(stream(), media_type="text/plain; charset=utf-8",
                             headers={"X-Consultation-Ended": "true" if ending else "false"})
