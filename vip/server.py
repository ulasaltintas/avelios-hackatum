"""Local web server: the voice UI plus a small JSON API.

Run:  python -m vip.server            (mock mode automatically if no API key)
      python -m vip.server --mock     (force mock mode, spends nothing)
"""
from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import queue
import random
import re
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .cases import (SPECIALTY_MAP, CaseError, age_years, case_summary, list_cases, list_dataset_cases,
                    list_personas, persona_summary)
from .config import ROOT, Settings, get_settings
from feedback import (MIN_STUDENT_TURNS, ask_checklist, assess_coverage, assessment_from_revealed, coverage,
                      judge_diagnosis, llm_feedback, score_checklist)
from .prompts import DIFFICULTY
from .generator import SPECIALTIES, generate_case, mock_case, mock_identity, pick_identity
from .openai_api import OpenAIClient, OpenAIError, trace_context
from .patient import DOCTOR_QUESTIONS, PatientSession, make_brain
from .prompts import EMOTIONS
from .hints import HINT_LIMIT, limit_message, next_hint
from . import teacher as constructor
from .cases import normalize_dataset_case
from .streaming import first_sentence, partial_field
from .voice import Voice

WEB_DIR = ROOT / "web"
LOG_PATH = ROOT / "logs" / "turns.jsonl"
PATIENT_DIR = ROOT / "logs" / "patients"  # every generated case is saved here for review
RESULTS_DIR = ROOT / "logs" / "results"   # every results screen, with the conversation
MAX_BODY = 25 * 1024 * 1024
SESSION_TTL = 3 * 3600
# The React onboarding's personality ids that differ from the persona files.
PERSONA_ALIASES = {"downplaying": "downplayer"}
TURN_TIMEOUT = 200  # seconds; longer than one voice/chat call including its retries


def _traced(session: PatientSession):
    """Calls for this consultation are logged to logs/traces.jsonl with its session, case and personality."""
    return trace_context(session.id, app="vip", case=session.case["case_id"], persona=session.persona["persona_id"],
                         difficulty=session.difficulty)


def complete_profile(case: dict) -> None:
    """Give a generated patient the same fields as the real-interview cases (height, weight, handedness, every
    history area...) with scripts/fill_missing.py's rules. Never fatal: the patient works without it."""
    try:
        scripts = str(ROOT / "scripts")
        if scripts not in sys.path:
            sys.path.insert(0, scripts)
        from fill_missing import fill_case  # noqa: PLC0415 - a script module, loaded on first use
        fill_case(case, {})
    except Exception as err:  # noqa: BLE001
        print(f"[generate] could not complete the profile: {_msg(err)}", file=sys.stderr)


def _msg(err: BaseException) -> str:
    return str(err) or type(err).__name__


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


class App:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.cases = list_cases()
        self.dataset_cases = list_dataset_cases()  # real-interview cases: instant, quote-checked
        self.personas = list_personas()
        self.brain = make_brain(settings)
        self.voice = None if settings.mock else Voice(settings)
        self.client = None if settings.mock else OpenAIClient(settings.api_key, settings.base_url)
        self.sessions: dict[str, PatientSession] = {}
        self.lock = threading.Lock()
        self.rng = random.Random()
        self.served: dict[str, int] = {}   # age groups and areas handed out so far (balanced picking)
        self.teacher_drafts: dict[str, dict] = {}  # Patient Constructor drafts awaiting approval
        self.seen: set[str] = set()        # patients already shown: every case comes once before any repeats
        self.turn_pool = ThreadPoolExecutor(max_workers=8)   # streamed turns: thinking + voice pieces

    # -- patient generation ----------------------------------------------
    # Nothing is generated in the background: the next patient's name, age and sex are picked in code
    # (free), and the LLM writes their story only when the student clicks Generate.
    def identity(self, specialty: str) -> dict:
        if self.client is None:
            return mock_identity(list(self.cases.values()), self.rng)
        return pick_identity(specialty, self.rng)

    def new_patient(self, specialty: str, identity: dict | None) -> dict:
        with trace_context(None, app="vip", step="generate_patient", specialty=specialty):
            return self._new_patient(specialty, identity)

    def _new_patient(self, specialty: str, identity: dict | None) -> dict:
        try:
            if self.client is None:
                case = mock_case(list(self.cases.values()), self.rng, identity)
            else:
                case, cost = generate_case(self.client, self.settings.gen_model, specialty, self.rng,
                                           review_model=self.settings.judge_model, identity=identity)
                case["_generation_cost"] = cost
        except OpenAIError:
            raise
        except Exception as err:  # noqa: BLE001
            raise OpenAIError(f"Could not create a patient: {_msg(err)}") from None
        complete_profile(case)
        PATIENT_DIR.mkdir(parents=True, exist_ok=True)
        (PATIENT_DIR / f"{case['case_id']}.json").write_text(
            json.dumps(case, indent=2, ensure_ascii=False), encoding="utf-8")
        return case

    @staticmethod
    def _clean_identity(raw) -> dict | None:
        """The identity the page showed, if it is well-formed; otherwise None (a new one is picked)."""
        if not isinstance(raw, dict):
            return None
        name, age, gender = raw.get("name"), raw.get("age"), raw.get("gender")
        if (isinstance(name, str) and 0 < len(name.strip()) <= 60 and isinstance(age, int)
                and not isinstance(age, bool) and 1 <= age <= 110 and gender in ("male", "female")):
            return {"name": name.strip(), "age": age, "gender": gender}
        return None

    # -- helpers ---------------------------------------------------------
    def _session(self, body: dict) -> PatientSession:
        session_id = body.get("session_id")
        with self.lock:
            session = self.sessions.get(session_id) if isinstance(session_id, str) else None
        if not session:
            raise ApiError("Unknown or expired session. Start a new conversation.", 404)
        return session

    def _speak(self, session: PatientSession, text: str, emotion: str, want: bool, delivery: str = "",
               sound: str = "") -> dict:
        if not (self.voice and want):
            return {}
        spoken = self.voice.speak(text, session.case, session.persona, emotion, delivery, sound)
        session.cost_usd += spoken["cost_usd"]
        return {"audio_b64": base64.b64encode(spoken["audio"]).decode(), "audio_mime": spoken["mime"],
                "tts_ms": spoken["ms"], "tts_cost": spoken["cost_usd"]}

    _log_lock = threading.Lock()

    @classmethod
    def _log(cls, entry: dict) -> None:
        with cls._log_lock:  # one line at a time, even with several turns finishing together
            LOG_PATH.parent.mkdir(exist_ok=True)
            with LOG_PATH.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")

    # -- endpoints -------------------------------------------------------
    def status(self) -> dict:
        s = self.settings
        eleven = s.voice_provider == "elevenlabs"
        stt = s.elevenlabs_stt_model if eleven else s.stt_model
        tts = s.elevenlabs_tts_model if eleven else s.tts_model
        return {"mode": "mock" if s.mock else "openai", "voice": "browser" if s.mock else s.voice_provider,
                "models": None if s.mock else {"chat": s.chat_model, "stt": stt, "tts": tts}}

    def list_cases(self) -> dict:
        real_counts = {}
        for c in self.dataset_cases.values():
            real_counts[c.get("specialty") or "other"] = real_counts.get(c.get("specialty") or "other", 0) + 1
        return {"cases": [case_summary(c) for c in self.cases.values()],
                "real_case_counts": {"any": len(self.dataset_cases), **real_counts},
                "personas": [persona_summary(p) for p in self.personas.values()],
                "specialties": [{"id": "any", "label": "Surprise me"}]
                + [{"id": k, "label": v} for k, v in SPECIALTIES.items()]}

    # Share of patients per age group: adults (16+) about 70%, children about 30%.
    AGE_SHARE = {"child": 0.30, "adult": 0.45, "older": 0.25}

    @staticmethod
    def age_group(case: dict) -> str:
        age = age_years(case["patient"].get("age_text") or case["patient"].get("age"))
        return "child" if age is not None and age < 16 else "older" if age is not None and age >= 65 else "adult"

    def pick_balanced(self, pool: list[dict]) -> dict:
        """Not plain random (the data is mostly respiratory): the age group furthest below its share in AGE_SHARE
        (children 30%, adults 16-64 45%, 65+ 25%), then the area served least within it, then a case not among
        the ones already shown (all cases in the chosen areas come once before any repeats). Chosen areas still
        decide what is in the pool; this only spreads the picks evenly across it."""
        with self.lock:
            fresh = [c for c in pool if c["case_id"] not in self.seen]
            if not fresh:  # every case in these areas has been shown: start the round again
                self.seen -= {c["case_id"] for c in pool}
                fresh = pool
            groups = {self.age_group(c) for c in fresh}
            total = sum(self.served.get(g, 0) for g in self.AGE_SHARE) + 1
            share = {g: self.AGE_SHARE[g] for g in groups}
            norm = sum(share.values())
            group = max(sorted(groups), key=lambda g: (share[g] / norm * total - self.served.get(g, 0), self.rng.random()))
            in_group = [c for c in fresh if self.age_group(c) == group]
            areas = {c.get("specialty") or "other" for c in in_group}
            area = min(sorted(areas), key=lambda a: (self.served.get("area:" + a, 0), self.rng.random()))
            case = self.rng.choice([c for c in in_group if (c.get("specialty") or "other") == area])
            self.served[group] = self.served.get(group, 0) + 1
            self.served["area:" + area] = self.served.get("area:" + area, 0) + 1
            self.seen.add(case["case_id"])
            return case

    def real_case(self, specialty: str) -> tuple[dict | None, str | None]:
        """A random real-interview case for this area (instant). Returns (case, note for the student)."""
        pool = [c for c in self.dataset_cases.values() if specialty == "any" or c.get("specialty") == specialty]
        if pool:
            return self.pick_balanced(pool), None
        if not self.dataset_cases:
            return None, None
        note = f"No real interviews for {SPECIALTIES.get(specialty, specialty)} yet, so here is one from another area."
        return self.rng.choice(list(self.dataset_cases.values())), note

    def real_case_for(self, wanted: list[str]) -> tuple[dict | None, str | None]:
        """A random real-interview case matching any of the onboarding's areas (none chosen = any).

        Areas are main's onboarding ids (cardiology, gastro, ...) or this server's; paediatrics means a child
        (a parent answers), geriatrics a patient of 65 or older."""
        areas = {SPECIALTY_MAP.get(w, w) for w in wanted}

        def fits(case: dict) -> bool:
            age = age_years(case["patient"].get("age_text") or case["patient"].get("age"))
            return (case.get("specialty") in areas
                    or ("paediatrics" in areas and age is not None and age < 16)
                    or ("geriatrics" in areas and age is not None and age >= 65))

        pool = [c for c in self.dataset_cases.values() if not areas or fits(c)]
        if pool:
            return self.pick_balanced(pool), None
        if not self.dataset_cases:
            return None, None
        return (self.rng.choice(list(self.dataset_cases.values())),
                "No real interviews for the areas you chose yet, so here is one from another area.")

    def create_session(self, body: dict) -> dict:
        persona_id = body.get("persona_id") or "random"
        difficulty = body.get("difficulty") or "realistic"
        if difficulty not in DIFFICULTY:
            raise ApiError("Unknown difficulty.")
        note = None
        if isinstance(body.get("personalities"), list):  # the React onboarding: pick one of those chosen
            chosen = [PERSONA_ALIASES.get(p, p) for p in body["personalities"]]
            persona_id = self.rng.choice([p for p in chosen if p in self.personas] or sorted(self.personas))
        if persona_id == "random":
            persona_id = self.rng.choice(sorted(self.personas))
        persona = self.personas.get(persona_id)
        previous = self.sessions.get(str(body.get("retry_of") or ""))
        saved = None if previous or not body.get("retry_of") else self._saved_result(str(body["retry_of"]))
        if previous:  # "Try again": the same patient, personality and difficulty (also a generated patient)
            case, persona, difficulty = previous.case, previous.persona, previous.difficulty
        elif saved:  # "Try again" from the history: that session has expired, so use its saved report
            case = self._case_by_id(str(saved.get("case_id") or ""))
            persona = self.personas.get(saved.get("persona")) or persona
            if not case:
                raise ApiError("That patient is no longer available.", 404)
        elif body.get("case_id"):  # a fixed case: bundled (tests, replay) or any dataset / teacher case (share links)
            case = self.cases.get(body["case_id"]) or self.dataset_cases.get(body["case_id"])
            if case and case.get("personality") in self.personas and not body.get("persona_id"):
                persona = self.personas[case["personality"]]  # the teacher's choice for this patient
            if case and case.get("difficulty") in DIFFICULTY and not body.get("difficulty"):
                difficulty = case["difficulty"]
        elif isinstance(body.get("specialties"), list) and body.get("source") == "generate":
            # the React app's "Generate patient": a brand-new patient in one of the chosen areas (10-30 s)
            areas = [SPECIALTY_MAP.get(str(x), str(x)) for x in body["specialties"]]
            areas = [a for a in areas if a in SPECIALTIES] or ["any"]
            case = self.new_patient(self.rng.choice(areas), None)
        elif isinstance(body.get("specialties"), list):  # the React onboarding: several areas, real interviews
            case, note = self.real_case_for([str(x) for x in body["specialties"]])
            if case is None:
                case = self.new_patient("any", None)
        else:
            specialty = body.get("specialty") or "any"
            if specialty != "any" and specialty not in SPECIALTIES:
                raise ApiError("Unknown specialty.")
            # source "real": a real-interview case (instant; the setup screen's default).
            # source "generate" (the API default, kept for older clients): a brand-new patient (10-30 s).
            case = None
            if body.get("source", "generate") == "real":
                case, note = self.real_case(specialty)
            if case is None:
                case = self.new_patient(specialty, self._clean_identity(body.get("identity")))
        if not case or not persona:
            raise ApiError("Pick a valid patient case and personality.")
        session = PatientSession(case, persona, self.brain, difficulty)
        session.cost_usd += case.get("_generation_cost", 0.0)
        session.turn_ms = []
        if self.client is not None:  # open connections now, so the first question doesn't wait for them
            self.turn_pool.submit(self.client.warm, 2)
        if hasattr(self.voice, "warm"):  # ElevenLabs: get this patient's voice ready
            self.turn_pool.submit(self.voice.warm, case)
        mood = session.start()  # the patient waits: the doctor speaks first
        with self.lock:
            now = time.time()
            for sid in [k for k, v in self.sessions.items() if now - v.created > SESSION_TTL]:
                del self.sessions[sid]
            self.sessions[session.id] = session
        p = case["patient"]
        return {"session_id": session.id, "case_id": case["case_id"], "note": note, "speaker": case.get("speaker", "patient"),
                "real": "_dataset" in case, "difficulty": difficulty,
                "patient": {"name": p["name"], "age": p["age"], "age_text": p.get("age_text"),
                            "gender": p["gender"], "occupation": p.get("occupation") or ""},
                "specialty": SPECIALTIES.get(case.get("specialty"), "General"),
                "persona": persona_summary(persona), "emotion": mood["emotion"]}

    def _hear(self, session: PatientSession, body: dict, timings: dict) -> tuple[str, float]:
        """The student's question as text (transcribing audio if sent). Returns (text, cost)."""
        if isinstance(body.get("interrupted_heard"), str):  # the student cut the last reply off
            session.mark_interrupted(body["interrupted_heard"])
        text, cost = (body.get("text") or "").strip(), 0.0
        if body.get("audio_b64"):
            if not self.voice:
                raise ApiError("Server voice is off in mock mode; the browser sends text instead.")
            heard = self.voice.transcribe(base64.b64decode(body["audio_b64"]), body.get("audio_name", "speech.webm"))
            text, timings["stt"], cost = heard["text"], heard["ms"], heard["cost_usd"]
            session.cost_usd += cost
        if not text:
            raise ApiError("I didn't catch any words. Try again, a little closer to the mic.")
        return text, cost

    def _finish(self, session: PatientSession, text: str, answer: dict, timings: dict, cost: float,
                started: float) -> dict:
        timings["total"] = round((time.perf_counter() - started) * 1000)
        session.turn_ms.append(timings.get("first_audio", timings["total"]))  # what the student waited
        self._save_draft(session)  # every answered question is kept, even if the student never asks for feedback
        self._log({"time": time.time(), "session": session.id, "case": session.case["case_id"],
                   "persona": session.persona["persona_id"], "question": text, "reply": answer["reply"],
                   "emotion": answer["emotion"], "delivery": answer["delivery"], "sound": answer.get("sound", ""),
                   "revealed": answer["revealed_fact_ids"], "jargon": answer["jargon"],
                   "timings_ms": timings, "cost_usd": round(cost, 6), "usage": answer["usage"]})
        return {"transcript": text, "reply": answer["reply"], "emotion": answer["emotion"], "sound": answer.get("sound", ""),
                "ending": answer["ending"], "facts_found": len(session.revealed),
                "newly_revealed": len(answer["newly_revealed"]), "jargon": answer["jargon"],
                "timings_ms": timings, "turn_cost_usd": cost, "session_cost_usd": session.cost_usd}

    @staticmethod
    def _open(session: PatientSession) -> PatientSession:
        """Refuse questions once the doctor has closed the consultation (before spending on speech-to-text)."""
        if session.ended:
            raise ApiError("This consultation has ended. Start a new patient.", 409)
        return session

    def turn(self, body: dict) -> dict:
        """One turn, answered in one piece (used by the tests and simple clients)."""
        session = self._open(self._session(body))
        with _traced(session):
            return self._turn(session, body)

    def _turn(self, session: PatientSession, body: dict) -> dict:
        started, timings = time.perf_counter(), {}
        text, cost = self._hear(session, body, timings)
        answer = session.ask(text)
        timings["llm"] = answer["llm_ms"]
        cost += answer["cost_usd"]
        spoken = self._speak(session, answer["reply"], answer["emotion"], body.get("speak", True), answer["delivery"],
                             answer.get("sound", ""))
        if spoken:
            timings["tts"], cost = spoken.pop("tts_ms"), cost + spoken.pop("tts_cost")
        return {**self._finish(session, text, answer, timings, cost, started), **spoken}

    def turn_stream(self, body: dict, start, write) -> None:
        """One turn, streamed as events: transcript, audio pieces in order, then done.

        The reply is read while the model writes it; its first sentence goes to the voice right away
        and the rest follows, so the patient starts talking about a second sooner. start() sends the
        response headers (errors before it still get a normal error reply); write(event) sends one event.
        """
        session = self._open(self._session(body))
        started, timings = time.perf_counter(), {}
        with _traced(session):
            text, cost = self._hear(session, body, timings)
        start()
        write({"type": "transcript", "text": text})
        want_voice = bool(self.voice and body.get("speak", True))
        want_text = not want_voice and bool(body.get("text_stream"))  # the reply's words as they are written
        events: queue.Queue = queue.Queue()
        first: dict = {}
        cancelled = threading.Event()  # set if the turn fails or the browser goes away
        gate = threading.Lock()        # makes "deliver the answer" vs "cancel the turn" one-or-the-other

        def speak(seq: int, words: str, emotion: str, delivery: str, sound: str = "") -> None:
            if cancelled.is_set():
                return  # nobody will hear it: don't spend on it
            try:
                with _traced(session):
                    spoken = self.voice.speak(words, session.case, session.persona, emotion, delivery, sound)
                events.put(("audio", seq, words, emotion, spoken))
            except Exception as err:  # noqa: BLE001 - reported to the browser below
                events.put(("error", err))

        def on_text(so_far: str) -> None:  # runs while the model is still writing
            if want_text:
                reply, _ = partial_field(so_far, "reply")
                if reply:
                    events.put(("text", reply))
                return
            if first:
                return
            emotion, emotion_done = partial_field(so_far, "emotion")
            delivery, delivery_done = partial_field(so_far, "delivery")
            sound, _ = partial_field(so_far, "sound")  # written before the reply, so it is complete by now
            reply, _ = partial_field(so_far, "reply")
            sentence = first_sentence(reply) if (reply and emotion_done and delivery_done) else None
            if sentence and not DOCTOR_QUESTIONS.search(sentence):  # never speak a doctor's question early
                sound = "" if session.closing else session.usable_sound(sound, text, sentence)  # same check as the final answer
                first.update(text=sentence, emotion=emotion if emotion in EMOTIONS else "neutral", delivery=delivery,
                             sound=sound)
                self.turn_pool.submit(speak, 0, sentence, first["emotion"], delivery, sound)

        def think() -> None:
            try:
                with _traced(session):
                    answer = session.ask(text, on_text if (want_voice or want_text) else None)
            except Exception as err:  # noqa: BLE001
                events.put(("error", err))
                return
            with gate:
                if cancelled.is_set():
                    session.undo(answer)  # the student will never hear it: take it back
                else:
                    events.put(("answer", answer))

        self.turn_pool.submit(think)
        answer, delivered = None, False
        try:
            expected, emitted, ready, sent_text = None, 0, {}, ""
            while expected is None or emitted < expected:
                try:
                    event = events.get(timeout=TURN_TIMEOUT)
                except queue.Empty:
                    raise OpenAIError("The patient took too long to answer (OpenAI did not respond in time). "
                                      "Please ask again.") from None
                if event[0] == "error":
                    err = event[1]
                    raise err if isinstance(err, (OpenAIError, ApiError)) else OpenAIError(_msg(err))
                if event[0] == "text":
                    if event[1] != sent_text:
                        sent_text = event[1]
                        write({"type": "text", "text": sent_text})
                    continue
                if event[0] == "answer":
                    answer = event[1]
                    timings["llm"] = answer["llm_ms"]
                    cost += answer["cost_usd"]
                    reply = answer["reply"]
                    if not want_voice:
                        expected = 0
                    elif first:  # sentence one is already being spoken; never speak it twice
                        at = reply.lower().find(first["text"].lower())  # the final text may add "Like I said, "
                        rest = reply[at + len(first["text"]):].strip() if at >= 0 else ""
                        expected = 2 if rest else 1
                        if rest:
                            self.turn_pool.submit(speak, 1, rest, answer["emotion"], answer["delivery"])
                    else:  # one-sentence reply: speak it all
                        expected = 1
                        self.turn_pool.submit(speak, 0, reply, answer["emotion"], answer["delivery"],
                                              answer.get("sound", ""))
                elif event[0] == "audio":
                    ready[event[1]] = event
                while emitted in ready:  # send audio strictly in order
                    _, seq, words, emotion, spoken = ready.pop(emitted)
                    emitted += 1
                    session.cost_usd += spoken["cost_usd"]
                    cost += spoken["cost_usd"]
                    timings["tts"] = timings.get("tts", 0) + spoken["ms"]
                    timings.setdefault("first_audio", round((time.perf_counter() - started) * 1000))
                    write({"type": "audio", "seq": seq, "text": words, "emotion": emotion, "mime": spoken["mime"],
                           "audio_b64": base64.b64encode(spoken["audio"]).decode()})
            write({"type": "done", **self._finish(session, text, answer, timings, cost, started)})
            delivered = True
        finally:
            if not delivered:  # failed, timed out or the browser left: stop spending, take the turn back
                with gate:
                    cancelled.set()
                    if answer is not None:
                        session.undo(answer)
                    while not events.empty():
                        leftover = events.get_nowait()
                        if leftover[0] == "answer":
                            session.undo(leftover[1])

    # The slow LLM steps of the results screen, in the order the UI lists them. The communication checklist
    # and the diagnosis check run in parallel with the fact check; the written feedback comes last because it
    # reads all three results (so it never contradicts them). The wait is about (facts + feedback).
    END_STEPS = [
        {"id": "facts", "label": "Checking which facts you uncovered"},
        {"id": "communication", "label": "Scoring your communication"},
        {"id": "diagnosis", "label": "Checking your diagnosis"},
        {"id": "feedback", "label": "Writing your teacher's feedback"},
    ]

    # -- Patient Constructor (teachers) ------------------------------------
    def teacher_draft(self, body: dict) -> dict:
        """A case from the teacher's description, or the last draft revised with the requested changes."""
        if self.client is None:
            raise ApiError("Creating patients needs an OpenAI API key (mock mode can't write cases).")
        prompt = str(body.get("prompt") or "").strip()
        if not 10 <= len(prompt) <= 4000:
            raise ApiError("Describe the patient in a few words (10 to 4000 characters).")
        form = {k: body.get(k) for k in ("name", "age", "gender", "personality", "difficulty")}
        if body.get("diagnosis_mode") not in (None, "", "hidden", "known"):
            raise ApiError("Unknown diagnosis mode.")
        form["diagnosis_mode"] = body.get("diagnosis_mode") or "hidden"
        if form.get("personality") and form["personality"] not in self.personas:
            raise ApiError("Unknown personality.")
        if form.get("difficulty") and form["difficulty"] not in DIFFICULTY:
            raise ApiError("Unknown difficulty.")
        with self.lock:
            drafts = self.teacher_drafts
            previous = drafts.get(body.get("draft_id")) if body.get("changes") else None
        with trace_context(None, app="vip", step="teacher_draft"):
            case, found, cost = constructor.draft(self.client, self.settings.gen_model, prompt, form, previous,
                                                  str(body.get("changes") or ""))
        draft_id = body.get("draft_id") if previous else uuid.uuid4().hex
        with self.lock:
            drafts[draft_id] = case
        return {"draft_id": draft_id, "case": case, "checks": found, "cost_usd": round(cost, 5)}

    def teacher_publish(self, body: dict) -> dict:
        """Publish an approved draft: saved to cases/teacher/ and available to students at once."""
        with self.lock:
            case = self.teacher_drafts.get(body.get("draft_id"))
        if not case:
            raise ApiError("Unknown draft. Create the patient again.", 404)
        case_id = constructor.publish(case)
        ready = normalize_dataset_case(json.loads(json.dumps(case)), "teacher")
        with self.lock:
            self.dataset_cases[case_id] = ready
        return {"case_id": case_id, "link": f"/?case={case_id}"}

    def teacher_cases(self) -> dict:
        found = [c for c in self.dataset_cases.values() if c.get("_dataset") == "teacher"]
        return {"cases": [{"case_id": c["case_id"], "name": c["patient"]["name"], "age": c["patient"]["age"],
                           "gender": c["patient"]["gender"], "diagnosis": c.get("diagnosis"),
                           "personality": c.get("personality"), "link": f"/?case={c['case_id']}"}
                          for c in sorted(found, key=lambda c: c["case_id"])]}

    def hint(self, body: dict) -> dict:
        """A nudge for a stuck student (vip/hints.py, free). After HINT_LIMIT, a warning with what they missed,
        how to approach the history, and the condition to study."""
        session = self._open(self._session(body))
        given = getattr(session, "hints", None)
        if given is None:
            given = session.hints = []
        _, revealed = session.snapshot()
        if len(given) >= HINT_LIMIT:
            return {"limit_reached": True, "used": len(given), "left": 0, **limit_message(session.case, revealed)}
        text = next_hint(session.case, revealed, given)
        if text is None:  # nothing left to point at: not counted
            return {"hint": "You've covered the whole history. Summarise it back to the patient and close the "
                            "consultation.", "used": len(given), "left": HINT_LIMIT - len(given)}
        given.append(text)
        return {"hint": text, "used": len(given), "left": HINT_LIMIT - len(given)}

    def end(self, body: dict) -> dict:
        session = self._session(body)
        with _traced(session):
            return self._end(session)

    def end_stream(self, body: dict, start, write) -> None:
        """The results screen, streamed: the steps that will run, one event as each finishes, then done.
        Lets the UI show real progress during the ~15-30 s of LLM calls."""
        session = self._session(body)
        history, _ = session.snapshot()
        will_score = (self.client is not None
                      and sum(t["role"] == "doctor" for t in history) >= MIN_STUDENT_TURNS)
        start()
        lock = threading.Lock()  # the checklist reports from its own thread

        def send(event: dict) -> None:
            with lock:
                write(event)

        send({"type": "steps", "steps": self.END_STEPS if will_score else []})
        with _traced(session):
            result = self._end(session, progress=lambda step: send({"type": "step_done", "step": step}))
        send({"type": "done", **result})

    def _end(self, session: PatientSession, progress=None) -> dict:
        progress = progress or (lambda step: None)
        case = session.case
        history, revealed = session.snapshot()
        result = {"coverage": coverage(case, revealed), "coverage_method": "live",
                  "diagnosis": case.get("diagnosis"), "turns": sum(t["role"] == "doctor" for t in history),
                  "avg_turn_ms": round(sum(session.turn_ms) / len(session.turn_ms)) if session.turn_ms else None,
                  "feedback": None, "communication": None, "diagnosis_check": None, "feedback_note": None,
                  "hints_used": len(getattr(session, "hints", None) or [])}
        result["too_short"] = result["turns"] < MIN_STUDENT_TURNS
        notes = []
        if self.client is None:
            notes.append("Written feedback and evidence-checked scoring need an API key (mock mode).")
        elif result["too_short"]:  # too little conversation to evaluate: no feedback, no LLM calls
            notes.append(f"Too little conversation to give feedback: ask at least {MIN_STUDENT_TURNS} questions.")
        else:
            judge, assessment = self.settings.judge_model, None

            def ask():  # communication checklist LLM call (feedback/checklist.py); needs only the conversation
                try:
                    with _traced(session):  # tracing tags are per thread
                        return ask_checklist(self.client, judge, history)
                finally:
                    progress("communication")

            def check_diagnosis():  # did the student tell the patient the right diagnosis (feedback/diagnosis.py)
                try:
                    with _traced(session):
                        return judge_diagnosis(self.client, judge, case.get("diagnosis"), history)
                finally:
                    progress("diagnosis")

            with ThreadPoolExecutor(max_workers=2) as pool:
                checklist_call = pool.submit(ask)
                diagnosis_call = pool.submit(check_diagnosis)
                try:  # the fact check (key facts only), while the checklist and the diagnosis check run alongside
                    checked, cost = assess_coverage(self.client, judge, case, history, only_key=True)
                    assessment = {**assessment_from_revealed(case, revealed), **checked}  # other facts: live estimate
                    result["coverage"], result["coverage_method"] = coverage(case, assessment), "evidence"
                    session.cost_usd += cost
                except Exception as err:  # noqa: BLE001 - fall back to the live estimate
                    notes.append(f"The evidence check failed, so the facts below are the live estimate ({_msg(err)}).")
                progress("facts")
                try:  # first the diagnosis check: naming a diagnosis is not counted as jargon
                    result["diagnosis_check"] = diagnosis_call.result()
                    session.cost_usd += (result["diagnosis_check"] or {}).get("cost_usd", 0.0)
                except Exception as err:  # noqa: BLE001
                    notes.append(f"The diagnosis check failed ({_msg(err)}).")
                try:
                    raw, cost = checklist_call.result()
                    names = [case.get("diagnosis"), (result["diagnosis_check"] or {}).get("stated")]
                    result["communication"] = score_checklist(history, raw, cost, diagnosis_names=names)
                    session.cost_usd += cost
                except Exception as err:  # noqa: BLE001
                    notes.append(f"Communication scoring failed ({_msg(err)}).")
            try:  # last: the written feedback sees the verified facts, checklist and diagnosis, so it agrees with them
                fb = llm_feedback(self.client, judge, case, history, assessment, checklist=result["communication"],
                                  diagnosis_check=result["diagnosis_check"])
                result["feedback"] = fb["feedback"]
                session.cost_usd += fb["cost_usd"]
            except Exception as err:  # noqa: BLE001
                notes.append(f"Written feedback failed ({_msg(err)}).")
            progress("feedback")
        result["feedback_note"] = " ".join(notes) or None
        result["session_cost_usd"] = session.cost_usd
        result["saved_to"] = self._save_result(session, result)
        result["conversation"] = history  # for the "Download transcript" button (also saved in the file)
        return result

    def _case_by_id(self, case_id: str) -> dict | None:
        """A bundled, dataset or teacher case, or a generated patient saved in logs/patients."""
        case = self.cases.get(case_id) or self.dataset_cases.get(case_id)
        if case or not re.fullmatch(r"gen_[0-9a-f]+", case_id):
            return case
        try:
            return json.loads((PATIENT_DIR / f"{case_id}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    @staticmethod
    def _saved_result(session_id: str) -> dict | None:
        """The report saved for this session (logs/results), or None. Ids are random, so only the browser
        that held the consultation knows them."""
        if not re.fullmatch(r"[0-9a-f]{32}", session_id):
            return None
        for path in RESULTS_DIR.glob(f"*_{session_id[:8]}.json"):
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if record.get("session_id") == session_id:
                return record
        return None

    def saved_result(self, session_id: str) -> dict:
        """A past report for the history page, with what the results screen needs to show the patient."""
        record = self._saved_result(session_id)
        if not record:
            raise ApiError("That report was not found.", 404)
        p = record.get("patient") or {}
        persona = self.personas.get(record.get("persona"))
        record["session"] = {
            "session_id": session_id, "case_id": record.get("case_id"), "note": None,
            "speaker": "patient", "real": not str(record.get("case_id") or "").startswith("gen_"), "difficulty": "realistic",
            "patient": {"name": p.get("name", "Patient"), "age": p.get("age", 0), "age_text": p.get("age_text"),
                        "gender": p.get("gender", ""), "occupation": p.get("occupation") or ""},
            "specialty": SPECIALTIES.get(record.get("specialty"), "General"),
            "persona": persona_summary(persona) if persona else {"persona_id": record.get("persona"),
                                                                 "label": str(record.get("persona") or "")},
        }
        return record

    @classmethod
    def _save_draft(cls, session: PatientSession) -> str | None:
        """The consultation so far, saved after every answer (no scoring, no diagnosis, no LLM calls).
        The finished report later overwrites the same file."""
        history, _ = session.snapshot()
        return cls._save_result(session, {
            "finished": False, "turns": sum(t["role"] == "doctor" for t in history),
            "hints_used": len(getattr(session, "hints", None) or [])})

    @staticmethod
    def _save_result(session: PatientSession, result: dict) -> str | None:
        """One JSON file per consultation: a draft while it runs, the report once it ends (same file)."""
        p = session.case["patient"]
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(session.created))
        name = "".join(ch if ch.isalnum() else "-" for ch in p["name"]).strip("-")
        path = RESULTS_DIR / f"{stamp}_{name}_{session.id[:8]}.json"
        record = {
            "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"), "session_id": session.id,
            "case_id": session.case["case_id"], "patient": p, "persona": session.persona["persona_id"],
            "specialty": session.case.get("specialty"), "source": session.case.get("source"),
            "finished": True, **result,
        }
        record["conversation"], record["revealed_fact_ids"] = session.snapshot()
        try:
            RESULTS_DIR.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
        except OSError:
            return None
        return path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else str(path)


class Handler(BaseHTTPRequestHandler):
    app: App = None  # set in serve()
    routes_post = {"/api/session": "create_session", "/api/turn": "turn", "/api/end": "end", "/api/hint": "hint",
                   "/api/teacher/draft": "teacher_draft", "/api/teacher/publish": "teacher_publish"}

    def log_message(self, fmt, *args):  # quieter console
        if "/api/" in (args[0] if args else ""):
            super().log_message(fmt, *args)

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, data: dict) -> None:
        self._send(status, json.dumps(data).encode("utf-8"), "application/json")

    def _foreign(self) -> bool:
        """True for a request started by another website: it must not be able to spend your API credit.

        Browsers mark such requests (Sec-Fetch-Site: cross-site) and send their Origin; scripts and
        tools like curl send neither and are allowed, as is this app's own page.
        """
        if self.headers.get("Sec-Fetch-Site", "").lower() == "cross-site":
            return True
        origin = self.headers.get("Origin")
        return bool(origin) and (origin == "null" or urlsplit(origin).netloc != self.headers.get("Host", ""))

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path.startswith("/api/") and self._foreign():
            return self._json(403, {"error": "Requests from other websites are not allowed."})
        if path == "/api/status":
            return self._json(200, self.app.status())
        if path == "/api/cases":
            return self._json(200, self.app.list_cases())
        if path == "/api/teacher/cases":
            return self._json(200, self.app.teacher_cases())
        if path.startswith("/api/results/"):  # a past report, reopened from the history page
            try:
                return self._json(200, self.app.saved_result(path.rsplit("/", 1)[1]))
            except ApiError as err:
                return self._json(err.status, {"error": str(err)})
        if path == "/api/identity":  # the next patient's name, age and sex: code only, costs nothing
            specialty = parse_qs(urlsplit(self.path).query).get("specialty", ["any"])[0]
            return self._json(200, self.app.identity(specialty if specialty in SPECIALTIES else "any"))
        try:
            file = (WEB_DIR / ("index.html" if path == "/" else path.lstrip("/"))).resolve()
        except (ValueError, OSError):  # e.g. a NUL byte in the path
            return self._json(404, {"error": "Not found"})
        if WEB_DIR.resolve() not in file.parents or not file.is_file():
            return self._json(404, {"error": "Not found"})
        content_type = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
        if content_type.startswith("text/") or file.suffix == ".js":
            content_type += "; charset=utf-8"
        self._send(200, file.read_bytes(), content_type)

    def do_POST(self):
        method = self.routes_post.get(self.path.split("?", 1)[0])
        if not method:
            return self._json(404, {"error": "Not found"})
        try:
            length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            length = -1
        if length < 0:
            return self._json(400, {"error": "Bad Content-Length."})
        if length > MAX_BODY:
            return self._json(413, {"error": "Request too large."})
        raw = self.rfile.read(length)  # read it before refusing, so the client gets a clean answer
        if self._foreign():
            return self._json(403, {"error": "Requests from other websites are not allowed."})
        # Requiring JSON also means a foreign page can't send a "simple" form/text request without the
        # browser first asking permission (which this server never grants).
        if self.headers.get("Content-Type", "").split(";")[0].strip().lower() != "application/json":
            return self._json(415, {"error": "Send the request as application/json."})
        try:
            body = json.loads(raw or b"{}")
            if not isinstance(body, dict):
                raise ApiError("The request body must be a JSON object.")
            if method in ("turn", "end") and body.get("stream"):
                return self._stream(getattr(self.app, f"{method}_stream"), body)
            self._json(200, getattr(self.app, method)(body))
        except ApiError as err:
            self._json(err.status, {"error": str(err)})
        except OpenAIError as err:
            self._json(HTTPStatus.BAD_GATEWAY, {"error": str(err)})
        except (ValueError, CaseError) as err:
            self._json(400, {"error": f"Bad request: {err}"})
        except Exception as err:  # noqa: BLE001 - always answer, never just drop the connection
            try:
                self._json(500, {"error": f"Server error: {_msg(err)}"})
            except OSError:
                pass

    def _stream(self, run, body: dict) -> None:
        """Newline-delimited JSON events from run(body, start, write) (turn_stream, end_stream); errors
        before the stream starts get a normal error reply."""
        started = False

        def start():
            nonlocal started
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            started = True

        def write(event: dict):
            self.wfile.write((json.dumps(event) + "\n").encode("utf-8"))
            self.wfile.flush()

        try:
            run(body, start, write)
        except Exception as err:  # noqa: BLE001
            if not started:
                raise
            message = _msg(err) if isinstance(err, (ApiError, OpenAIError)) else f"Server error: {_msg(err)}"
            try:
                write({"type": "error", "error": message})
            except OSError:
                pass


def make_server(settings: Settings, port: int | None = None) -> ThreadingHTTPServer:
    Handler.app = App(settings)
    return ThreadingHTTPServer((settings.host, settings.port if port is None else port), Handler)


def main() -> None:
    parser = argparse.ArgumentParser(description="Anamnesis virtual patient server")
    parser.add_argument("--port", type=int)
    parser.add_argument("--mock", action="store_true", help="ignore the API key and run offline")
    args = parser.parse_args()
    settings = get_settings()
    if args.mock:
        settings = replace(settings, api_key="")
    server = make_server(settings, args.port)
    host, port = server.server_address[:2]
    mode = "MOCK (offline, no API key used)" if settings.mock else f"OpenAI ({settings.chat_model})"
    print(f"Anamnesis virtual patient running at http://{host}:{port}  [{mode}]  Ctrl+C to stop")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
