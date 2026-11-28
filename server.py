"""Web API for the virtual patient, used by the React frontend.

Run: python -m uvicorn server:app --port 8000   (or `npm run dev` in frontend/, which starts both and
     restarts the API on .py changes via dev_api.py)
Every LLM call goes through traced_chat -> logs/traces.jsonl.
"""
import json
import os
import queue
import random
import re
import sys
import threading

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from openai import OpenAI
from pydantic import BaseModel

from patient import MAX_REPLY_TOKENS, ROOT, build_system_prompt, case_paths, load_env
import voice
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
    case_id: str | None = None  # testing: force a specific case, e.g. RES0017 (frontend: ?case=RES0017)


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
    if prefs.case_id:
        forced = [c for c in cases if c["case_id"].lower() == prefs.case_id.lower()]
        if not forced:
            raise HTTPException(404, f"No case with id {prefs.case_id}")
        case, note = forced[0], None

    persona_ids = [PERSONA_FILE[p] for p in prefs.personalities if p in PERSONA_FILE] or list(PERSONA_FILE.values())
    persona = json.loads((ROOT / "personas" / f"{random.choice(persona_ids)}.json").read_text())

    sid = new_session_id()
    # The doctor (student) speaks first, so the conversation starts with only the system prompt.
    years = age_years(case)
    system_prompt = build_system_prompt(case, persona, prefs.difficulty) + voice.wording_rule(case, years)
    sessions[sid] = {
        "messages": [{"role": "system", "content": system_prompt}],
        "voice_id": voice.pick_voice(case, years),  # used only if the student talks (ElevenLabs)
        "tags": {"app": "patient-web", "case": case["case_id"], "persona": persona["persona_id"],
                 "difficulty": prefs.difficulty},
    }
    p = case["patient"]
    # Never send the diagnosis or facts to the browser: the student must find them out.
    return {
        "session_id": sid,
        "patient": {"name": p.get("name"), "age": p.get("age"), "gender": voice.clean_gender(p.get("gender"))},
        "speaker": case.get("speaker", "patient"),
        "persona": persona["persona_id"],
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

    return StreamingResponse(stream(), media_type="text/plain; charset=utf-8")


class SessionRef(BaseModel):
    session_id: str


def get_session(sid):
    session = sessions.get(sid)
    if session is None:
        raise HTTPException(404, "Unknown session; start a new patient.")
    return session


def voice_error(e):
    detail = str(e) if isinstance(e, RuntimeError) else f"Voice service error: {type(e).__name__}"
    return HTTPException(503, detail)


@app.post("/api/voice/warmup")
def voice_warmup(body: SessionRef):
    """Called when the student presses Talk: gets the patient's voice ready while they are still speaking."""
    voice.warm_up(get_session(body.session_id)["voice_id"])
    return {"ok": True}


@app.post("/api/voice/transcribe")
async def voice_transcribe(session_id: str, request: Request):
    """Body: the doctor's recording (raw audio). Returns the text; the browser then sends it to /api/chat."""
    session = get_session(session_id)
    audio = await request.body()
    if not audio:
        raise HTTPException(400, "Empty recording")
    try:
        text = voice.transcribe(audio, request.headers.get("content-type", "audio/webm"),
                                session_id=session_id, tags=session["tags"])
    except Exception as e:
        raise voice_error(e)
    return {"text": text}


@app.get("/api/voice/speech")
def voice_speech(session_id: str):
    """The patient's latest reply, spoken (streamed MP3, so playback starts before it is fully generated)."""
    session = get_session(session_id)
    reply = next((m["content"] for m in reversed(session["messages"]) if m["role"] == "assistant"), None)
    if not reply:
        raise HTTPException(404, "The patient has not said anything yet")
    audio = voice.speak(reply, session["voice_id"], session_id=session_id, tags=session["tags"])
    try:
        first = next(audio)  # fail here (as an HTTP error) rather than halfway through the stream
    except StopIteration:
        first = b""
    except Exception as e:
        raise voice_error(e)

    def stream():
        yield first
        yield from audio

    return StreamingResponse(stream(), media_type="audio/mpeg")
