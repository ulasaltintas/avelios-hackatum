"""Web API for the virtual patient, used by the React frontend.

Run: python -m uvicorn server:app --port 8000   (or `npm run dev` in frontend/, which starts both)
Every LLM call goes through traced_chat -> logs/traces.jsonl.
"""
import json
import os
import queue
import random
import sys
import threading

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from openai import OpenAI
from pydantic import BaseModel

from patient import ROOT, build_system_prompt, load_env
from tracing import new_session_id, traced_chat

load_env()
client = OpenAI()
MODEL = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
app = FastAPI()

# Onboarding specialty id -> Fareez transcript prefix. Paediatrics = cases where a parent/carer speaks.
SPECIALTY_PREFIX = {"respiratory": "RES", "cardiology": "CAR", "gastro": "GAS", "msk": "MSK"}
# Onboarding personality id -> persona file.
PERSONA_FILE = {"anxious": "anxious", "downplaying": "downplayer", "chatty": "chatty",
                "reserved": "reserved", "frustrated": "frustrated", "sceptical": "sceptical"}

sessions: dict[str, dict] = {}


def load_cases():
    cases = [json.loads(p.read_text()) for p in sorted((ROOT / "cases" / "fareez").glob("*.json"))]
    if not cases:
        print("WARNING: no cases in cases/fareez/ (run `git pull`, or python extract_cases.py). "
              "Using the single demo patient, so every session will be the same.", file=sys.stderr)
    return cases or [json.loads((ROOT / "cases" / "asthma_daniel.json").read_text())]


def matches(case, specialties):
    prefixes = {SPECIALTY_PREFIX[s] for s in specialties if s in SPECIALTY_PREFIX}
    carer = case.get("speaker", "patient").lower() != "patient"
    return case["case_id"][:3] in prefixes or ("paediatrics" in specialties and carer)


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
    opening = case.get("opening_line") or "Hi, doctor."
    sessions[sid] = {
        "messages": [
            {"role": "system", "content": build_system_prompt(case, persona, prefs.difficulty)},
            {"role": "assistant", "content": opening},
        ],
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
        "opening_line": opening,
        "note": note,
    }


@app.post("/api/chat")
def chat(body: ChatIn):
    session = sessions.get(body.session_id)
    if session is None:
        raise HTTPException(404, "Unknown session; start a new patient.")
    messages = session["messages"]
    messages.append({"role": "user", "content": body.message})

    tokens: queue.Queue = queue.Queue()

    def run():
        try:
            reply = traced_chat(client, model=MODEL, messages=list(messages), temperature=0.9,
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

    return StreamingResponse(stream(), media_type="text/plain; charset=utf-8")
