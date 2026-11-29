"""Offline tests. Run from the repo root:  python -m unittest discover -s tests -v

No API key needed: a fake OpenAI server stands in for the real API, so the
full OpenAI code path (speech-to-text, patient, voice, feedback) is tested.
"""
from __future__ import annotations

import base64
import importlib.util
import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import os  # noqa: E402
# Traces from tests go to a throwaway file, never into logs/traces.jsonl (set before any call is made).
os.environ["VIP_TRACE_PATH"] = str(Path(tempfile.gettempdir()) / "vip-test-traces.jsonl")

from vip.cases import list_cases, list_personas, validate_case
from vip.config import ROOT, get_settings
from feedback import coverage
from feedback.checklist import ITEMS as CHECKLIST_ITEMS
from vip.jargon import find_jargon
from vip.patient import MockBrain, PatientSession
from vip import server as vip_server
from vip.prompts import build_system_prompt
from vip.server import make_server
from vip.transcripts import parse_transcript, question_answer_pairs

CASES, PERSONAS = list_cases(), list_personas()
_LOG_DIR = tempfile.TemporaryDirectory()
vip_server.LOG_PATH = Path(_LOG_DIR.name) / "turns.jsonl"  # keep test output out of the real logs/
vip_server.PATIENT_DIR = Path(_LOG_DIR.name) / "patients"
vip_server.RESULTS_DIR = Path(_LOG_DIR.name) / "results"
TWO_SENTENCES = "It's, um... on the left side of my chest. It hurts more when I lie down."


def fake_case(n_facts: int = 22, n_key: int = 6, extra: list | None = None) -> dict:
    """A generated case that passes every code check (one fact per category, then fillers)."""
    from vip.cases import CATEGORIES
    facts = [{"id": "Main Complaint!", "category": "presenting complaint", "clinical": "Throbbing headache",
              "lay": "My head is pounding.", "importance": "key", "keywords": ["head"]}]
    for i in range(1, n_facts):
        facts.append({"id": f"fact_{i}", "category": CATEGORIES[i % len(CATEGORIES)], "clinical": f"Finding {i}",
                      "lay": f"Something I noticed, number {i}.", "importance": "key" if i < n_key else "supporting",
                      "keywords": ["word"]})
    return {"diagnosis": "Test condition; differentials: A, B",
            "patient": {"name": "ignored", "age": 1, "gender": "ignored", "occupation": "Teacher"},
            "opening_line": "Hello, doctor.", "facts": facts + (extra or [])}


def fake_slots(n_key: int = 6, empty: tuple = ()) -> dict:
    """A filled generator form (every slot filled unless listed in empty)."""
    from vip.generator import SLOTS
    slots = {}
    for i, name in enumerate(SLOTS):
        slots[name] = None if name in empty else {
            "clinical": f"Finding about {name}", "lay": f"Something about my {name.replace('_', ' ')}.",
            "importance": "key" if i < n_key else "supporting", "keywords": ["word"]}
    return {"diagnosis": "Test condition; differentials: A, B", "occupation": "Teacher",
            "opening_line": "Hello, doctor.", "slots": slots}


FAKE_SLOTS = fake_slots()
MARCUS = CASES["chest_pain_marcus"]


def load_script(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ------------------------------------------------------- fake OpenAI API --
class FakeOpenAI(BaseHTTPRequestHandler):
    calls: list = []
    reply_override: str | None = None  # set by a test to make the patient say something specific
    delays: dict = {}  # seconds to wait before answering, by JSON-schema name

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        FakeOpenAI.calls.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
        if self.path.endswith("/audio/speech"):
            return self._send(b"ID3-fake-mp3", "audio/mpeg")
        if self.path.endswith("/audio/transcriptions"):
            return self._send(json.dumps({"text": "Where exactly is the pain?"}).encode(), "application/json")
        request = json.loads(body)
        name = request["response_format"]["json_schema"]["name"]
        time.sleep(FakeOpenAI.delays.get(name, 0))  # a test can make one kind of call slow
        bye ="goodbye" in request["messages"][-1]["content"].lower()
        content = {
            "patient_turn": {"emotion": "relieved" if bye else "in_pain",  # same field order as the real schema
                             "delivery": "winces, short breaths, quiet",
                             "reply": "Bye, thanks!" if bye else (FakeOpenAI.reply_override or TWO_SENTENCES),
                             "revealed_fact_ids": [] if bye else ["location", "not_a_real_id"], "new_details": [],
                             "ending": bye},
            "patient_case": FAKE_SLOTS,
            "case_review": {"issues": []},
            "coverage_assessment": {"facts": [
                {"id": "location", "details": [
                    {"detail": "left side of the chest", "said": True, "evidence": "on the left side of my chest"}]},
                {"id": "chief_complaint", "details": [
                    {"detail": "chest pain", "said": True, "evidence": "left side of my chest"},
                    {"detail": "since last night", "said": False, "evidence": ""}]},
                {"id": "smoking", "details": [  # invented quote: must not count
                    {"detail": "smokes a pack a day", "said": True, "evidence": "I smoke forty a day"}]},
                {"id": "not_a_fact", "details": [{"detail": "x", "said": True, "evidence": "x"}]}]},
            "history_feedback": {"strengths": ["Good opening"], "improvements": ["Ask about family history"]},
            "communication_checklist": {  # feedback/checklist.py: every point "yes", citing turn 1
                "items": {item_id: {"evidence_turns": [1], "rating": "yes", "comment": "ok"}
                          for item_id, *_ in CHECKLIST_ITEMS}},
            "diagnosis_check": {"evidence_turns": [], "stated": "", "verdict": "not_stated",
                                "explanation": "You did not tell the patient what you think is wrong."},
            "replay_judgement": {"turns": [], "summary": "fine"},
        }[name]
        usage = {"prompt_tokens": 1000, "completion_tokens": 50}
        if request.get("stream"):  # server-sent events, a few characters at a time like the real API
            text = json.dumps(content)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for i in range(0, len(text), 7):
                chunk = {"choices": [{"delta": {"content": text[i:i + 7]}}]}
                self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
            self.wfile.write(f"data: {json.dumps({'choices': [], 'usage': usage})}\n\ndata: [DONE]\n\n".encode())
            return
        reply = {"choices": [{"message": {"content": json.dumps(content)}}], "usage": usage}
        self._send(json.dumps(reply).encode(), "application/json")

    def _send(self, data: bytes, content_type: str):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def start(server):
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def post_stream(base: str, data: dict) -> list[dict]:
    request = urllib.request.Request(base + "/api/turn", json.dumps({**data, "stream": True}).encode(),
                                     {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=20) as r:
        return [json.loads(line) for line in r.read().decode().splitlines() if line.strip()]


def post(base: str, path: str, data: dict) -> tuple[int, dict]:
    request = urllib.request.Request(base + path, json.dumps(data).encode(), {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read())


def get(base: str, path: str) -> dict:
    with urllib.request.urlopen(base + path, timeout=10) as r:
        return json.loads(r.read())


# ------------------------------------------------------------------ tests --
class CaseTests(unittest.TestCase):
    def test_bundled_files_load(self):
        self.assertIn("chest_pain_marcus", CASES)
        self.assertIn("asthma_daniel", CASES)
        self.assertEqual({"anxious", "chatty", "downplayer", "matter_of_fact", "reserved", "frustrated",
                          "sceptical"}, set(PERSONAS))

    def test_validation_catches_errors(self):
        bad = {"case_id": "x", "patient": {"name": "A", "age": "forty"}, "opening_line": "Hi",
               "facts": [{"id": "a", "category": "made up", "clinical": "c", "lay": "l"},
                         {"id": "a", "category": "negatives", "clinical": "c", "lay": "l"}]}
        errors = " | ".join(validate_case(bad))
        for expected in ("gender", "whole number", "unknown category", "duplicate"):
            self.assertIn(expected, errors)

    def test_prompt_never_contains_diagnosis(self):
        prompt = build_system_prompt(MARCUS, PERSONAS["anxious"])
        self.assertNotIn("pericarditis", prompt.lower())
        self.assertIn("id=fh_father_mi", prompt)

    def test_quote_check_and_half_credit(self):
        from feedback import coverage, quote_found
        lines = ["I've been having these really bad headaches.", "Um, I know, I'm generally healthy."]
        self.assertTrue(quote_found("really bad headaches", lines))
        self.assertTrue(quote_found("I’ve been having these REALLY bad headaches", lines))  # curly quote, case
        self.assertFalse(quote_found("they last four to six hours", lines))
        self.assertFalse(quote_found("no", lines))  # must not match inside "know"
        case = {"facts": [
            {"id": "a", "category": "presenting complaint", "clinical": "A", "lay": "a", "importance": "key"},
            {"id": "b", "category": "presenting complaint", "clinical": "B", "lay": "b", "importance": "key"}]}
        c = coverage(case, {"a": {"status": "covered", "evidence": "x", "missing": ""},
                            "b": {"status": "partial", "evidence": "y", "missing": "duration"}})
        self.assertEqual(75, c["percent"])
        self.assertEqual([{"clinical": "B", "missing": "duration"}], c["partial_key"])

    def test_arjun_andersen_bundled_fact_is_only_partial(self):
        """The real case: 'Non-smoker, drinks 1-2 a week' was ticked although smoking never came up."""
        from feedback import assess_coverage, coverage

        class StubJudge:
            def chat_json(self, model, messages, name, schema, temperature=0.7):
                return {"facts": [{"id": "social", "details": [
                    {"detail": "non-smoker", "said": False, "evidence": ""},
                    {"detail": "drinks 1-2 drinks a week", "said": True,
                     "evidence": "just one or two drinks a week"}]}]}, {}

        case = {"facts": [{"id": "social", "category": "social history", "importance": "supporting",
                           "clinical": "Non-smoker and consumes alcohol socially, about 1-2 drinks per week.",
                           "lay": "x"}]}
        history = [{"role": "doctor", "text": "Are you drinking any fizzy drinks?"},
                   {"role": "patient", "text": "I don’t drink fizzy drinks, just one or two drinks a week."}]
        assessment, _ = assess_coverage(StubJudge(), "m", case, history)
        self.assertEqual("partial", assessment["social"]["status"])
        self.assertEqual("non-smoker", assessment["social"]["missing"])
        self.assertEqual(50, coverage(case, assessment)["percent"])

    def test_lay_must_keep_the_numbers(self):
        from vip.generator import lay_misses_numbers
        fact = {"clinical": "Severe headache lasting approximately 4-6 hours", "lay": "Really bad headaches."}
        self.assertTrue(lay_misses_numbers(fact))  # Chloe Rossi's chief complaint
        self.assertFalse(lay_misses_numbers(dict(fact, lay="They last four to six hours.")))
        self.assertFalse(lay_misses_numbers(dict(fact, lay="About 4 to 6 hours each time.")))
        self.assertFalse(lay_misses_numbers({"clinical": "Smokes 1 pack/day", "lay": "A pack a day."}))

    def test_coverage(self):
        c = coverage(MARCUS, ["chief_complaint", "smoking"])
        self.assertIn("Father had a myocardial infarction at age 45", c["missed_key"])
        self.assertGreater(c["key_percent"], 0)
        self.assertLess(c["percent"], c["key_percent"])


class TextToolTests(unittest.TestCase):
    def test_transcript_parser(self):
        turns = parse_transcript("D: What brought you in?\n\nP: Chest pain.\nIt is sharp.\nD; OK.\nP: Yes.")
        self.assertEqual([("D", "What brought you in?"), ("P", "Chest pain. It is sharp."), ("D", "OK."),
                          ("P", "Yes.")], turns)
        self.assertEqual(2, len(question_answer_pairs(turns)))

    def test_reading_a_half_written_reply(self):
        from vip.streaming import first_sentence, partial_field
        so_far = '{"emotion":"anxious","delivery":"quick, nervous","reply":"Um... it started last night. It\\u2019s'
        self.assertEqual(("anxious", True), partial_field(so_far, "emotion"))
        reply, finished = partial_field(so_far, "reply")
        self.assertFalse(finished)
        self.assertEqual("Um... it started last night.", first_sentence(reply))
        self.assertIsNone(first_sentence("Um... it started last night"))  # nothing follows yet
        self.assertIsNone(first_sentence("Oh. Well"))  # too short to send alone
        self.assertEqual((None, False), partial_field('{"emotion":"sad"', "reply"))
        self.assertEqual('He said "ok"', partial_field('{"reply":"He said \\"ok\\""}', "reply")[0])

    def test_jargon(self):
        self.assertEqual(["dyspnoea", "exertional"], find_jargon("I have exertional dyspnoea."))
        self.assertEqual([], find_jargon("I get out of breath on the stairs and my mum has asthma."))


class GeneratorTests(unittest.TestCase):
    def test_profiles_respect_specialty_and_sex(self):
        import random
        from vip.generator import CONDITIONS, SPECIALTIES, pick_profile
        rng = random.Random(1)
        for _ in range(200):
            p = pick_profile("genitourinary", rng)
            self.assertEqual("genitourinary", p["specialty"])
            spec = next(c for c in CONDITIONS if c[1] == p["condition"])
            self.assertTrue(spec[2] <= p["age"] <= spec[3])
            if spec[4]:
                self.assertEqual({"M": "male", "F": "female"}[spec[4]], p["gender"])
        self.assertEqual(set(SPECIALTIES), {c[0] for c in CONDITIONS})

    def test_quality_checks_catch_chloe_rossi_problems(self):
        from vip.generator import quality_problems
        def case_with(**kw):
            return {"case_id": "gen_x", "patient": {"name": "A", "age": 26, "gender": "female", "occupation": "x"},
                    "opening_line": "Hi", **fake_case(**kw)}
        self.assertEqual([], quality_problems(case_with(), "migraine"))
        giveaway = {"id": "pmh", "category": "past medical history", "clinical": "History of migraines",
                    "lay": "I've had migraines since I was a teen.", "importance": "key", "keywords": []}
        family = {"id": "fh", "category": "family history", "clinical": "Mother has migraine",
                  "lay": "My mum gets migraines.", "importance": "supporting", "keywords": []}
        problems = " | ".join(quality_problems(case_with(n_key=15, extra=[giveaway, family]), "migraine"))
        self.assertIn("mark only 6-10 as key", problems)
        self.assertIn("'pmh' gives the diagnosis away", problems)
        self.assertNotIn("'fh'", problems)  # family history may name it
        asthma = dict(giveaway, lay="My asthma's been bad.", clinical="Known asthma")
        self.assertEqual([], quality_problems(case_with(extra=[asthma]), "asthma exacerbation"))
        self.assertIn("it has 10 facts", " ".join(quality_problems(case_with(n_facts=10), "migraine")))

    def test_generation_retries_with_feedback_then_keeps_best(self):
        import random
        from vip.generator import generate_case

        class StubClient:
            def __init__(self, drafts, reviews):
                self.drafts, self.reviews, self.prompts = list(drafts), list(reviews), []

            def chat_json(self, model, messages, name, schema, temperature=0.7):
                self.prompts.append(messages[-1]["content"])
                if name == "case_review":
                    return {"issues": self.reviews.pop(0)}, {}
                return json.loads(json.dumps(self.drafts.pop(0))), {}

        bad = fake_slots(n_key=15)
        # draft 1 fails the code checks, draft 2 fails the review, draft 3 is clean
        client = StubClient([bad, fake_slots(), fake_slots()], [["alcohol contradicts smoking"], []])
        case, _ = generate_case(client, "m", "neurological", random.Random(3))
        self.assertEqual({"attempts": 3, "issues": [], "checks_passed": True, "reviewed": True}, case["quality"])
        self.assertIn("mark only 6-10 as key", client.prompts[1])  # draft 2 was told about draft 1's problem
        self.assertIn("alcohol contradicts smoking", client.prompts[3])  # draft 3 about the review's

        # every draft fails the cheap checks: the kept draft is STILL reviewed (fix 3)
        no_smoking = fake_slots(n_key=15, empty=("smoking",))
        client = StubClient([no_smoking, no_smoking, no_smoking], [["smoking and alcohol bundled in 'alcohol'"]])
        case, _ = generate_case(client, "m", "neurological", random.Random(3))
        self.assertEqual(4, len(client.prompts))  # 3 drafts + 1 review
        issues = " | ".join(case["quality"]["issues"])
        self.assertIn("required slots left empty: smoking", issues)
        self.assertIn("bundled", issues)
        self.assertTrue(case["quality"]["reviewed"])


class VoiceTests(unittest.TestCase):
    def test_each_patient_keeps_one_fitting_voice(self):
        from vip.voice import VOICE_POOLS, describe_voice, pick_voice, voice_instructions
        persona = PERSONAS["anxious"]
        voices = set()
        for i in range(40):
            case = {"case_id": f"gen_{i}", "patient": {"name": "A B", "age": 72, "gender": "female"}}
            voice = pick_voice(case, persona)
            self.assertEqual(voice, pick_voice(case, persona))
            self.assertIn(voice, VOICE_POOLS["female"])
            voices.add(voice)
        self.assertGreater(len(voices), 1)
        self.assertIn("elderly", describe_voice(case))
        self.assertNotIn("For this line", voice_instructions(case, persona, "sad"))
        self.assertIn("For this line: sighs.", voice_instructions(case, persona, "sad", "sighs."))


class MockPatientTests(unittest.TestCase):
    def setUp(self):
        self.session = PatientSession(MARCUS, PERSONAS["matter_of_fact"], MockBrain())
        self.session.start()

    def test_reveals_only_what_is_asked(self):
        r = self.session.ask("What brings you in today?")
        self.assertEqual(["chief_complaint"], r["newly_revealed"])
        r = self.session.ask("Do you smoke?")
        self.assertEqual(["smoking"], r["revealed_fact_ids"])
        self.assertIn("pack a day", r["reply"])

    def test_denies_things_not_in_case(self):
        self.assertIn("not that I know of", self.session.ask("Do you have diabetes?")["reply"])
        self.assertIn("39", self.session.ask("How old are you?")["reply"])


class ServerTests(unittest.TestCase):
    def test_mock_mode_flow(self):
        settings = replace(get_settings(), api_key="", port=0)
        server = start(make_server(settings))
        base = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            self.assertEqual("mock", get(base, "/api/status")["mode"])
            self.assertTrue(get(base, "/api/cases")["cases"])
            _, s = post(base, "/api/session", {"case_id": "chest_pain_marcus", "persona_id": "anxious"})
            self.assertNotIn("audio_b64", s)
            _, t = post(base, "/api/turn", {"session_id": s["session_id"], "text": "Where is the pain?"})
            self.assertIn("left side", t["reply"])
            code, _ = post(base, "/api/turn", {"session_id": s["session_id"], "audio_b64": "AAAA"})
            self.assertEqual(400, code)
            _, end = post(base, "/api/end", {"session_id": s["session_id"]})
            self.assertIsNone(end["feedback"])
            self.assertIn("location", str(end["coverage"]))
            with urllib.request.urlopen(base + "/", timeout=10) as r:
                self.assertIn(b"Anamnesis", r.read())
            self.assertEqual(404, post(base, "/api/turn", {"session_id": "nope", "text": "hi"})[0])

            # a freshly generated patient each time, random personality, goodbye ends the talk
            names = set()
            for _ in range(4):
                code, g = post(base, "/api/session", {"specialty": "any", "persona_id": "random"})
                self.assertEqual(200, code, g)
                names.add(g["patient"]["name"])
            self.assertGreater(len(names), 1)
            _, t = post(base, "/api/turn", {"session_id": g["session_id"], "text": "Where is the pain?"})
            self.assertFalse(t["ending"])
            _, t = post(base, "/api/turn", {"session_id": g["session_id"], "text": "Okay, take care, goodbye!"})
            self.assertTrue(t["ending"])
            self.assertEqual(400, post(base, "/api/session", {"specialty": "astrology"})[0])
        finally:
            server.shutdown(); server.server_close()

    def test_history_reopens_saved_reports_and_retries_after_restart(self):
        settings = replace(get_settings(), api_key="", port=0)
        server = start(make_server(settings))
        base = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            _, s = post(base, "/api/session", {"case_id": "chest_pain_marcus", "persona_id": "anxious"})
            self.assertEqual("chest_pain_marcus", s["case_id"])  # the history groups attempts by case
            post(base, "/api/turn", {"session_id": s["session_id"], "text": "Where is the pain?"})
            _, end = post(base, "/api/end", {"session_id": s["session_id"]})

            # the history page reopens the report by its session id, with the patient for the results screen
            saved = get(base, f"/api/results/{s['session_id']}")
            self.assertEqual(s["session_id"], saved["session_id"])
            self.assertEqual(end["coverage"], saved["coverage"])
            self.assertEqual("Where is the pain?", saved["conversation"][0]["text"])
            self.assertEqual(s["patient"]["name"], saved["session"]["patient"]["name"])
            self.assertEqual("anxious", saved["session"]["persona"]["persona_id"])
            self.assertEqual("chest_pain_marcus", saved["session"]["case_id"])
            for bad in ("0" * 32, "../../etc/passwd", s["session_id"][:8]):
                with self.assertRaises(urllib.error.HTTPError) as err:
                    get(base, f"/api/results/{bad}")
                self.assertEqual(404, err.exception.code)

            # "Treat again" from the history after the session expired (server restarted): same patient, persona
            vip_server.Handler.app.sessions.clear()
            code, again = post(base, "/api/session", {"retry_of": s["session_id"], "specialties": ["cardiology"]})
            self.assertEqual(200, code, again)
            self.assertNotEqual(s["session_id"], again["session_id"])
            self.assertEqual(s["patient"]["name"], again["patient"]["name"])
            self.assertEqual("anxious", again["persona"]["persona_id"])

            # a generated patient is found again in logs/patients
            _, g = post(base, "/api/session", {"specialty": "any", "persona_id": "reserved"})
            post(base, "/api/turn", {"session_id": g["session_id"], "text": "Hello, what brings you in?"})
            post(base, "/api/end", {"session_id": g["session_id"]})
            vip_server.Handler.app.sessions.clear()
            code, g2 = post(base, "/api/session", {"retry_of": g["session_id"]})
            self.assertEqual(200, code, g2)
            self.assertEqual(g["case_id"], g2["case_id"])
            self.assertEqual("reserved", g2["persona"]["persona_id"])
        finally:
            server.shutdown(); server.server_close()

    def test_every_answer_is_saved_even_without_feedback(self):
        settings = replace(get_settings(), api_key="", port=0)
        server = start(make_server(settings))
        base = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            _, s = post(base, "/api/session", {"case_id": "chest_pain_marcus", "persona_id": "reserved"})
            post(base, "/api/turn", {"session_id": s["session_id"], "text": "Where is the pain?"})
            draft = get(base, f"/api/results/{s['session_id']}")
            self.assertFalse(draft["finished"])
            self.assertEqual(1, draft["turns"])
            self.assertNotIn("diagnosis", draft)  # nothing that would spoil the case before feedback
            self.assertNotIn("coverage", draft)
            post_stream(base, {"session_id": s["session_id"], "text": "When did it start?"})  # the app's streamed turns
            draft = get(base, f"/api/results/{s['session_id']}")
            self.assertEqual(2, draft["turns"])
            self.assertEqual(["Where is the pain?", "When did it start?"],
                             [t["text"] for t in draft["conversation"] if t["role"] == "doctor"])
            files = list(vip_server.RESULTS_DIR.glob(f"*_{s['session_id'][:8]}.json"))
            self.assertEqual(1, len(files))

            # feedback later replaces the draft in the same file
            post(base, "/api/end", {"session_id": s["session_id"]})
            final = get(base, f"/api/results/{s['session_id']}")
            self.assertTrue(final["finished"])
            self.assertIn("coverage", final)
            self.assertEqual(files, list(vip_server.RESULTS_DIR.glob(f"*_{s['session_id'][:8]}.json")))

            # an unfinished consultation can be treated again after a restart
            _, u = post(base, "/api/session", {"case_id": "chest_pain_marcus", "persona_id": "chatty"})
            post(base, "/api/turn", {"session_id": u["session_id"], "text": "Hello"})
            vip_server.Handler.app.sessions.clear()
            code, again = post(base, "/api/session", {"retry_of": u["session_id"]})
            self.assertEqual(200, code, again)
            self.assertEqual("chatty", again["persona"]["persona_id"])
        finally:
            server.shutdown(); server.server_close()

    def test_streamed_end_reports_steps_and_runs_checklist_in_parallel(self):
        FakeOpenAI.calls, FakeOpenAI.delays = [], {"coverage_assessment": 0.6, "communication_checklist": 0.6}
        fake = start(ThreadingHTTPServer(("127.0.0.1", 0), FakeOpenAI))
        settings = replace(get_settings(), api_key="test-key", port=0, voice_provider="openai",
                           base_url=f"http://127.0.0.1:{fake.server_address[1]}/v1")
        server = start(make_server(settings))
        base = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            _, s = post(base, "/api/session", {"case_id": "chest_pain_marcus", "persona_id": "chatty"})
            for q in ("Where is the pain?", "When did it start?", "Anything else?"):
                post(base, "/api/turn", {"session_id": s["session_id"], "text": q, "speak": False})
            request = urllib.request.Request(base + "/api/end",
                                             json.dumps({"session_id": s["session_id"], "stream": True}).encode(),
                                             {"Content-Type": "application/json"})
            began = time.perf_counter()
            with urllib.request.urlopen(request, timeout=10) as r:
                self.assertEqual("application/x-ndjson", r.headers["Content-Type"])
                events = [json.loads(line) for line in r.read().decode().splitlines() if line.strip()]
            took = time.perf_counter() - began
            self.assertEqual("steps", events[0]["type"])
            self.assertEqual(["facts", "communication", "diagnosis", "feedback"], [st["id"] for st in events[0]["steps"]])
            done_steps = [e["step"] for e in events if e["type"] == "step_done"]
            self.assertEqual({"facts", "feedback", "communication", "diagnosis"}, set(done_steps))
            self.assertEqual("not_stated", events[-1]["diagnosis_check"]["verdict"])
            self.assertEqual("done", events[-1]["type"])
            self.assertEqual(12, len(events[-1]["communication"]["checklist"]))
            self.assertIsNone(events[-1]["feedback_note"])
            # the written feedback runs last and reads the verified checklist and diagnosis verdict
            bodies = [json.loads(c["body"]) for c in FakeOpenAI.calls if c["path"].endswith("/chat/completions")]
            written = next(b for b in bodies if b["response_format"]["json_schema"]["name"] == "history_feedback")
            prompt = written["messages"][1]["content"]
            self.assertIn("Communication checklist (verified)", prompt)
            self.assertIn("- Greeted and introduced yourself", prompt)
            self.assertIn("did NOT tell the patient", prompt)
            # both 0.6 s calls at once: well under the 1.2 s they would take one after the other
            self.assertLess(took, 1.1, f"end took {took:.2f}s: the checklist did not run in parallel")
        finally:
            FakeOpenAI.delays = {}
            server.shutdown(); server.server_close(); fake.shutdown(); fake.server_close()

    def test_openai_path_with_fake_api(self):
        FakeOpenAI.calls = []
        fake = start(ThreadingHTTPServer(("127.0.0.1", 0), FakeOpenAI))
        settings = replace(get_settings(), api_key="test-key", port=0, voice_provider="openai",
                           base_url=f"http://127.0.0.1:{fake.server_address[1]}/v1")
        server = start(make_server(settings))
        base = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            self.assertEqual("openai", get(base, "/api/status")["mode"])
            _, s = post(base, "/api/session", {"case_id": "chest_pain_marcus", "persona_id": "chatty"})
            self.assertNotIn("audio_b64", s)  # the doctor speaks first: no patient opening line
            code, t = post(base, "/api/turn", {"session_id": s["session_id"],
                                               "audio_b64": base64.b64encode(b"webm-bytes").decode()})
            self.assertEqual(200, code, t)
            self.assertEqual("Where exactly is the pain?", t["transcript"])
            self.assertEqual("in_pain", t["emotion"])
            self.assertEqual(1, t["newly_revealed"])  # the unknown id was dropped
            self.assertEqual({"stt", "llm", "tts", "total"}, set(t["timings_ms"]))
            self.assertGreater(t["turn_cost_usd"], 0)
            for q in ("When did it start?", "Anything else?"):  # 3 questions: enough to be evaluated
                post(base, "/api/turn", {"session_id": s["session_id"], "text": q, "speak": False})
            _, end = post(base, "/api/end", {"session_id": s["session_id"]})
            self.assertFalse(end["too_short"])
            self.assertEqual(["Good opening"], end["feedback"]["strengths"])
            self.assertNotIn("overall", end["feedback"])  # no written summary any more
            self.assertEqual(["doctor", "patient"] * 3, [t["role"] for t in end["conversation"]])  # transcript download
            # evidence-checked scoring: quotes verified, invented evidence thrown out, partial = half credit
            self.assertEqual("evidence", end["coverage_method"])
            cats = {c["category"]: c for c in end["coverage"]["categories"]}
            found = {f["id"]: f for f in cats["presenting complaint"]["found"]}
            self.assertEqual("on the left side of my chest", found["location"]["evidence"])
            self.assertEqual("since last night", cats["presenting complaint"]["partial"][0]["missing"])
            smoking = next(f for f in cats["social history"]["missed"] if f["id"] == "smoking")
            self.assertTrue(smoking["unverified"])
            self.assertEqual({"covered": 1, "partial": 1, "not_covered": len(MARCUS["facts"]) - 2},
                             end["coverage"]["counts"])
            # communication checklist (feedback/checklist.py) on the same consultation
            self.assertIsNone(end["feedback_note"])  # nothing failed
            comm = end["communication"]
            items = {c["id"]: c for c in comm["checklist"]}
            self.assertEqual(12, len(items))
            self.assertEqual("yes", items["greets_introduces"]["rating"])  # cites turn 1, a student turn
            self.assertEqual(("student", "patient"), (comm["turns"][0]["speaker"], comm["turns"][1]["speaker"]))
            self.assertIsNotNone(comm["turns"][0]["t_start"])  # vip/patient.py now timestamps every entry
            # a "throughout" point answered "yes" but citing turn 1 keeps "yes" and cites nothing
            self.assertEqual(("yes", []), (items["respectful"]["rating"], items["respectful"]["evidence_turns"]))
            self.assertEqual(12, comm["total"]["applicable"])
            self.assertNotIn("emotion_moments", comm)

            chat = [json.loads(c["body"]) for c in FakeOpenAI.calls if c["path"].endswith("/chat/completions")]
            self.assertTrue(all(c["response_format"]["json_schema"]["strict"] for c in chat))
            self.assertTrue(all(c["auth"] == "Bearer test-key" for c in FakeOpenAI.calls))
            speech = [json.loads(c["body"]) for c in FakeOpenAI.calls if c["path"].endswith("/audio/speech")]
            self.assertIn("Marcus Hale", speech[0]["instructions"])
            # asked about the pain, the patient groans first (vip/patient.py usable_sound)
            self.assertIn("For this line: groans first, then: winces, short breaths, quiet.", speech[0]["instructions"])
            patient_call = next(c for c in chat if c["response_format"]["json_schema"]["name"] == "patient_turn")
            self.assertIn("SPOKEN aloud", patient_call["messages"][0]["content"])
            stt = next(c["body"] for c in FakeOpenAI.calls if c["path"].endswith("/audio/transcriptions"))
            self.assertIn(b'name="file"', stt)
            self.assertIn(b"webm-bytes", stt)

            # generated patient: name/age/gender come from code, ids are cleaned, the case is saved
            code, g = post(base, "/api/session", {"specialty": "neurological", "persona_id": "anxious"})
            self.assertEqual(200, code, g)
            self.assertNotEqual("ignored", g["patient"]["name"])
            self.assertEqual("Teacher", g["patient"]["occupation"])
            saved = [json.loads(p.read_text(encoding="utf-8")) for p in vip_server.PATIENT_DIR.glob("gen_*.json")]
            ours = [c for c in saved if c["patient"]["occupation"] == "Teacher"]  # other test saves mock ones too
            self.assertTrue(ours)
            self.assertEqual("main_complaint", ours[0]["facts"][0]["id"])
            self.assertEqual({"attempts": 1, "issues": [], "checks_passed": True, "reviewed": True}, ours[0]["quality"])
            self.assertEqual("social history", next(f for f in ours[0]["facts"] if f["id"] == "smoking")["category"])
            _, t = post(base, "/api/turn", {"session_id": g["session_id"], "text": "Thank you, goodbye."})
            self.assertTrue(t["ending"])

            # the results screen is saved with the conversation
            _, end = post(base, "/api/end", {"session_id": g["session_id"]})
            saved_path = Path(end["saved_to"])
            self.assertEqual(vip_server.RESULTS_DIR, saved_path.parent)
            saved_result = json.loads(saved_path.read_text(encoding="utf-8"))
            self.assertTrue(saved_result["too_short"])  # one turn: too little conversation to evaluate
            self.assertIsNone(saved_result["feedback"])
            self.assertIn("Too little conversation", saved_result["feedback_note"])
            self.assertEqual("Thank you, goodbye.", saved_result["conversation"][-2]["text"])
            self.assertIn("coverage", saved_result)
        finally:
            server.shutdown(); server.server_close()
            fake.shutdown(); fake.server_close()

    def test_streamed_turn_speaks_first_sentence_early(self):
        FakeOpenAI.calls = []
        fake = start(ThreadingHTTPServer(("127.0.0.1", 0), FakeOpenAI))
        settings = replace(get_settings(), api_key="test-key", port=0, voice_provider="openai",
                           base_url=f"http://127.0.0.1:{fake.server_address[1]}/v1")
        server = start(make_server(settings))
        base = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            _, s = post(base, "/api/session", {"case_id": "chest_pain_marcus", "persona_id": "anxious"})
            self.assertNotIn("reactions", s)
            with self.assertRaises(urllib.error.HTTPError):  # no escaping the web folder
                urllib.request.urlopen(base + "/../.env", timeout=10)

            FakeOpenAI.calls = []
            events = post_stream(base, {"session_id": s["session_id"], "text": "Where is the pain?"})
            self.assertEqual(["transcript", "audio", "audio", "done"], [e["type"] for e in events])
            first, rest, done = events[1], events[2], events[3]
            self.assertEqual("It's, um... on the left side of my chest.", first["text"])  # "um..." is no break
            self.assertEqual("It hurts more when I lie down.", rest["text"])
            self.assertEqual("in_pain", first["emotion"])
            self.assertEqual(TWO_SENTENCES, done["reply"])
            self.assertLessEqual(done["timings_ms"]["first_audio"], done["timings_ms"]["total"])
            spoken = [json.loads(c["body"])["input"] for c in FakeOpenAI.calls if c["path"].endswith("/audio/speech")]
            # two pieces, nothing spoken twice (made in parallel, so the requests may arrive in either order;
            # the order the browser receives them in is checked above)
            self.assertCountEqual([first["text"], rest["text"]], spoken)
            chat = [json.loads(c["body"]) for c in FakeOpenAI.calls if c["path"].endswith("/chat/completions")]
            self.assertTrue(chat[0]["stream"])

            # voice off: just the text, no audio
            events = post_stream(base, {"session_id": s["session_id"], "text": "Okay.", "speak": False})
            self.assertEqual(["transcript", "done"], [e["type"] for e in events])
            # errors before the stream starts are normal error replies
            code, err = post(base, "/api/turn", {"session_id": s["session_id"], "text": "", "stream": True})
            self.assertEqual(400, code)
        finally:
            server.shutdown(); server.server_close()
            fake.shutdown(); fake.server_close()

    def test_streamed_turn_in_mock_mode(self):
        server = start(make_server(replace(get_settings(), api_key="", port=0)))
        base = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            _, s = post(base, "/api/session", {"case_id": "chest_pain_marcus", "persona_id": "anxious"})
            events = post_stream(base, {"session_id": s["session_id"], "text": "Do you smoke?"})
            self.assertEqual(["transcript", "done"], [e["type"] for e in events])
            self.assertIn("pack a day", events[-1]["reply"])
        finally:
            server.shutdown(); server.server_close()


class ScriptTests(unittest.TestCase):
    def test_replay_and_report_offline(self):
        replay = load_script("replay_test")
        with tempfile.TemporaryDirectory() as tmp:
            transcript = Path(tmp) / "t.txt"
            transcript.write_text("D: What brought you in today?\nP: Chest pain.\nD: Do you smoke?\nP: Yes.\n")
            turns, session = replay.replay(MARCUS, PERSONAS["matter_of_fact"], MockBrain(), transcript, 10)
            self.assertEqual(2 + len(replay.PROBES), len(turns))
            summary = replay.summarise(MARCUS, PERSONAS["matter_of_fact"], turns, session, None, 0.0, "mock")
            self.assertIsNone(summary["contradiction_pct"])
            replay.REPORT_DIR = Path(tmp) / "reports"
            self.assertIn("Replay test", replay.write_report(summary).read_text())

    def test_extract_dry_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "CAR9999.txt").write_text("D: Hi\nP: Hello\n" * 50)
            out = subprocess.run([sys.executable, str(ROOT / "scripts" / "extract_cases.py"), "--input", tmp,
                                  "--dry-run"], capture_output=True, text=True, timeout=60)
            self.assertEqual(0, out.returncode, out.stderr)
            self.assertIn("1 transcripts", out.stdout)


if __name__ == "__main__":
    unittest.main()
