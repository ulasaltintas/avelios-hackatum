"""Tests for the fixes from the Gemini code review (lists A and B). Run with the other tests:
python -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import random
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from test_vip import CASES, MARCUS, PERSONAS, FakeOpenAI, fake_slots, post, post_stream, start  # noqa: F401

from vip import server as vip_server
from vip.cases import list_cases, validate_case
from vip.config import get_settings
from feedback import coverage, evidence_ok, quote_found
from vip.generator import generate_case, giveaway_in, lay_misses_numbers
from vip.openai_api import OpenAIClient, OpenAIError
from vip.patient import MockBrain, PatientSession
from vip.server import make_server
from vip.streaming import first_sentence, partial_field


# --------------------------------------------------------------- generator --
class GeneratorFixes(unittest.TestCase):
    def test_giveaway_check_has_no_false_alarms(self):  # finding: false give-aways
        f = lambda cat, lay: {"category": cat, "lay": lay}  # noqa: E731
        fine = [("lower urinary tract infection", f("presenting complaint", "I keep needing to pee, it burns.")),
                ("lower urinary tract infection", f("presenting complaint", "It hurts when I'm urinating.")),
                ("deep vein thrombosis", f("past medical history", "I've got varicose veins.")),
                ("deep vein thrombosis", f("negatives", "I've never had a blood clot.")),
                ("lumbar disc herniation with sciatica", f("presenting complaint", "Discomfort down my leg.")),
                ("congestive heart failure", f("presenting complaint", "No nose congestion, just breathless.")),
                ("migraine", f("family history", "My mum gets migraines.")),
                ("asthma exacerbation", f("past medical history", "My asthma's been bad."))]
        for condition, fact in fine:
            self.assertIsNone(giveaway_in(fact, condition), (condition, fact["lay"]))
        caught = [("migraine", f("past medical history", "I've had migraines since I was a teen.")),
                  ("lower urinary tract infection", f("presenting complaint", "I think it's a urine infection.")),
                  ("subarachnoid haemorrhage", f("presenting complaint", "Could it be a hemorrhage?"))]
        for condition, fact in caught:
            self.assertIsNotNone(giveaway_in(fact, condition), (condition, fact["lay"]))

    def test_number_check_both_ways(self):  # finding: number check
        flagged = [("Pain 8/10 lasting 4-6 hours", "It's an 8 out of 10."), ("Severity 10/10", "It's tender.")]
        fine = [("Ibuprofen 400mg", "I take 400mg."), ("1.5 litres", "About one and a half litres."),
                ("Smoked for 25 years", "For twenty-five years."), ("Aspirin 75 mg", "Seventy-five milligrams."),
                ("2 times a week", "Twice a week."), ("Paracetamol 500 mg", "Five hundred milligrams."),
                ("Temperature 38.1", "Thirty-eight point one."), ("Smokes 1 pack/day", "A pack a day.")]
        for clinical, lay in flagged:
            self.assertTrue(lay_misses_numbers({"clinical": clinical, "lay": lay}), clinical)
        for clinical, lay in fine:
            self.assertFalse(lay_misses_numbers({"clinical": clinical, "lay": lay}), clinical)

    def _stub(self, drafts, reviews):
        class Stub:
            def __init__(self):
                self.drafts, self.reviews, self.calls = list(drafts), list(reviews), []

            def chat_json(self, model, messages, name, schema, temperature=0.7):
                self.calls.append(name)
                if name == "case_review":
                    review = self.reviews.pop(0)
                    if isinstance(review, Exception):
                        raise review
                    return {"issues": review}, {}
                return json.loads(json.dumps(self.drafts.pop(0))), {}
        return Stub()

    def test_reviewed_draft_beats_unreviewed_one(self):  # finding: retry loop kept a worse draft
        good = fake_slots()                                  # passes cheap checks -> reviewed: 2 issues
        cheap_fail = fake_slots(empty=("smoking",))          # fails cheap checks (1 issue), never reviewed
        client = self._stub([good, cheap_fail, cheap_fail], [["a", "b"]])
        case, _ = generate_case(client, "m", "neurological", random.Random(1))
        self.assertTrue(case["quality"]["checks_passed"])
        self.assertEqual(["a", "b"], case["quality"]["issues"])
        self.assertEqual(1, client.calls.count("case_review"))  # no extra review of a worse draft

    def test_failed_review_keeps_the_draft(self):
        client = self._stub([fake_slots()], [OpenAIError("review down")])
        case, _ = generate_case(client, "m", "neurological", random.Random(1))
        self.assertEqual("review down", case["quality"]["review_error"])

    def test_blank_required_slot_and_empty_opening(self):  # finding: empty values
        draft = fake_slots()
        draft["slots"]["allergies"] = {"clinical": " ", "lay": " ", "importance": "supporting", "keywords": []}
        draft["opening_line"], draft["occupation"] = "  ", "  "
        client = self._stub([draft] * 3, [[]])
        case, _ = generate_case(client, "m", "neurological", random.Random(1))
        self.assertIn("required slots left empty: allergies", " ".join(case["quality"]["issues"]))
        self.assertEqual("Hello, doctor.", case["opening_line"])
        self.assertEqual("office worker", case["patient"]["occupation"])

    def test_validation_and_bad_case_files(self):
        bad = {"case_id": "x", "patient": {"name": "A", "age": True, "gender": "f", "occupation": "x"},
               "opening_line": "", "facts": ["not a fact"]}
        errors = " | ".join(validate_case(bad))
        for expected in ("whole number", "opening_line", "must be an object"):
            self.assertIn(expected, errors)
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "broken.json").write_text("{ not json")
            Path(tmp, "invalid.json").write_text(json.dumps(bad))
            self.assertEqual({}, list_cases([Path(tmp)]))  # skipped, not crashed
        session = PatientSession(dict(MARCUS, opening_line=""), PERSONAS["anxious"], MockBrain())
        self.assertEqual({"emotion": "anxious"}, session.start())  # the doctor speaks first: nothing said yet
        self.assertEqual([], session.history)


# --------------------------------------------------------------- streaming --
class StreamingFixes(unittest.TestCase):
    def test_sentence_breaks(self):  # finding: first sentence cut in odd places
        cases = {"Well, um... I think it started yesterday. Then it got worse.": "Well, um... I think it started yesterday.",
                 "It started... I think on Monday. Then it spread.": "It started... I think on Monday.",
                 "I saw Dr. Smith last week. He said rest.": "I saw Dr. Smith last week.",
                 " Well, it hurts a lot. Started yesterday.": "Well, it hurts a lot.",
                 "Really? I didn't know that. Is it bad?": "Really? I didn't know that."}
        for reply, expected in cases.items():
            self.assertEqual(expected, first_sentence(reply))

    def test_half_written_escapes_never_reach_the_voice(self):  # finding: backslash glitch
        b = chr(92)
        value, _ = partial_field('{"reply":"I' + b + "u2019ve had pain. Wait " + b + b, "reply")
        self.assertEqual("I’ve had pain. Wait " + b, value)
        self.assertEqual(("It", False), partial_field('{"reply":"It' + b + "u20", "reply"))
        self.assertEqual(("Back", False), partial_field('{"reply":"Back' + b, "reply"))


# ----------------------------------------------------------------- scoring --
class ScoringFixes(unittest.TestCase):
    def test_quote_check(self):  # finding: lenient quote check
        lines = ["It started about three days ago.", "No, I don't have any chest pain."]
        self.assertFalse(quote_found("started about three weeks ago", lines))
        self.assertFalse(quote_found("I have chest pain", lines))
        self.assertFalse(quote_found("no no no no headache", lines))
        self.assertTrue(quote_found("started, um, about three days ago", lines))
        self.assertTrue(quote_found("don't have any chest pain", lines))

    def test_short_answers_must_answer_the_right_question(self):
        history = [{"role": "patient", "text": "Hi."}, {"role": "doctor", "text": "Do you smoke at all?"},
                   {"role": "patient", "text": "No."}, {"role": "doctor", "text": "Any allergies?"},
                   {"role": "patient", "text": "Yes, penicillin."}]
        self.assertTrue(evidence_ok("No", "non-smoker", history))
        self.assertFalse(evidence_ok("No", "no drug allergies", history))
        self.assertTrue(evidence_ok("Yes", "allergic to penicillin", history))
        self.assertFalse(evidence_ok("Yes", "smokes a pack a day", history))

    def test_partial_credit_is_proportional(self):
        case = {"facts": [{"id": "n", "category": "negatives", "clinical": "x", "lay": "x"}]}
        for said, expected in ((1, 25), (3, 75)):
            a = {"n": {"status": "partial", "details": [{"said": i < said} for i in range(4)]}}
            self.assertEqual(expected, coverage(case, a)["percent"])

    def test_undo_takes_back_an_unheard_turn(self):
        session = PatientSession(MARCUS, PERSONAS["matter_of_fact"], MockBrain())
        session.start()
        answer = session.ask("Do you smoke?")
        self.assertIn("smoking", session.revealed)
        session.undo(answer)
        self.assertEqual(0, len(session.history))  # the doctor speaks first, so nothing is left
        self.assertNotIn("smoking", session.revealed)


# ----------------------------------------------------------------- network --
class _Broken(BaseHTTPRequestHandler):
    mode = "cut"

    def log_message(self, *args):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        if _Broken.mode == "slow":
            time.sleep(1.5)
        try:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", "500")  # promises 500 bytes...
            self.end_headers()
            self.wfile.write(b'{"choices": [')     # ...and sends far fewer, then hangs up
            self.wfile.flush()
        except OSError:
            pass  # the client already gave up (the timeout test)


class NetworkFixes(unittest.TestCase):
    def setUp(self):
        self.srv = start(ThreadingHTTPServer(("127.0.0.1", 0), _Broken))
        self.client = OpenAIClient("k", f"http://127.0.0.1:{self.srv.server_address[1]}/v1", timeout=0.5, retries=0)

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close()

    def test_cut_off_answer_becomes_openai_error(self):  # finding: network errors crashed the app
        _Broken.mode = "cut"
        with self.assertRaises(OpenAIError):
            self.client.chat_json("m", [], "x", {})

    def test_timeout_becomes_openai_error(self):
        _Broken.mode = "slow"
        with self.assertRaises(OpenAIError):
            self.client.speech("hi", "m", "ash")


# ------------------------------------------------------------------ server --
class ServerFixes(unittest.TestCase):
    def setUp(self):
        FakeOpenAI.calls = []
        self.fake = start(ThreadingHTTPServer(("127.0.0.1", 0), FakeOpenAI))
        settings = replace(get_settings(), api_key="test-key", port=0, voice_provider="openai",
                           base_url=f"http://127.0.0.1:{self.fake.server_address[1]}/v1")
        self.server = start(make_server(settings))
        self.app = vip_server.Handler.app
        self.port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"

    def tearDown(self):
        self.server.shutdown(); self.server.server_close()
        self.fake.shutdown(); self.fake.server_close()

    def _raw(self, data: bytes) -> bytes:
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as s:
            s.sendall(data)
            return s.recv(200)

    def _request(self, path, body=b"{}", headers=None, method="POST"):
        req = urllib.request.Request(self.base + path, body if method == "POST" else None, headers or {}, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status
        except urllib.error.HTTPError as err:
            return err.code

    def test_other_websites_and_bad_requests_are_refused(self):  # finding: websites could spend credit
        js = {"Content-Type": "application/json"}
        self.assertEqual(415, self._request("/api/session", headers={"Content-Type": "text/plain"}))
        self.assertEqual(403, self._request("/api/session", headers={**js, "Origin": "https://evil.example"}))
        self.assertEqual(403, self._request("/api/status", headers={"Sec-Fetch-Site": "cross-site"}, method="GET"))
        self.assertEqual(400, self._request("/api/turn", body=b"[]", headers=js))
        self.assertIn(b" 400 ", self._raw(b"POST /api/turn HTTP/1.0\r\nContent-Type: application/json\r\n"
                                          b"Content-Length: -1\r\n\r\n"))
        self.assertIn(b" 404 ", self._raw(b"GET /a\x00b HTTP/1.0\r\n\r\n"))
        own = {**js, "Origin": self.base, "Sec-Fetch-Site": "same-origin"}
        self.assertEqual(200, self._request("/api/session", json.dumps({"case_id": "chest_pain_marcus", "persona_id":
                                                                         "anxious", "speak": False}).encode(), own))

    def test_end_falls_back_when_the_fact_check_breaks(self):  # finding: network errors / hidden notes
        _, s = post(self.base, "/api/session", {"case_id": "chest_pain_marcus", "persona_id": "anxious",
                                                 "speak": False})
        for q in ("Where is it?", "When did it start?", "Anything else?"):  # enough to be evaluated
            post(self.base, "/api/turn", {"session_id": s["session_id"], "text": q, "speak": False})
        original = vip_server.assess_coverage

        def broken(*args, **kwargs):
            raise TimeoutError("read timed out")
        vip_server.assess_coverage = broken
        try:
            code, end = post(self.base, "/api/end", {"session_id": s["session_id"]})
        finally:
            vip_server.assess_coverage = original
        self.assertEqual(200, code, end)
        self.assertEqual("live", end["coverage_method"])
        self.assertIn("read timed out", end["feedback_note"])
        self.assertEqual(["Good opening"], end["feedback"]["strengths"])  # feedback still written

    def test_try_again_gets_the_same_patient(self):  # "Try again": same case, personality and difficulty
        _, first = post(self.base, "/api/session", {"case_id": "chest_pain_marcus", "persona_id": "anxious",
                                                     "speak": False})
        _, again = post(self.base, "/api/session", {"retry_of": first["session_id"]})
        self.assertNotEqual(first["session_id"], again["session_id"])
        a, b = self.app.sessions[first["session_id"]], self.app.sessions[again["session_id"]]
        self.assertIs(a.case, b.case)
        self.assertEqual(("anxious", a.difficulty), (b.persona["persona_id"], b.difficulty))

    def test_feedback_sees_the_verified_checklist(self):  # finding: feedback contradicting the checklist
        _, s = post(self.base, "/api/session", {"case_id": "chest_pain_marcus", "persona_id": "anxious",
                                                 "speak": False})
        for q in ("Where is it?", "When did it start?", "Anything else?"):  # enough to be evaluated
            post(self.base, "/api/turn", {"session_id": s["session_id"], "text": q, "speak": False})
        post(self.base, "/api/end", {"session_id": s["session_id"]})
        prompt = next(json.loads(c["body"]) for c in FakeOpenAI.calls if c["path"].endswith("/chat/completions")
                      and json.loads(c["body"])["response_format"]["json_schema"]["name"] == "history_feedback")
        text = prompt["messages"][0]["content"] + prompt["messages"][1]["content"]
        self.assertIn("VERIFIED", text)
        self.assertIn("Left side of the chest -> UNCOVERED", text)
        self.assertIn("-> NOT uncovered", text)

    def test_failed_voice_takes_the_turn_back(self):  # finding: abandoned turns kept running
        _, s = post(self.base, "/api/session", {"case_id": "chest_pain_marcus", "persona_id": "anxious",
                                                 "speak": False})
        self.app.voice.client.base_url = "http://127.0.0.1:9/v1"  # nothing listens here: the voice fails
        self.app.voice.client.retries = 0
        events = post_stream(self.base, {"session_id": s["session_id"], "text": "Where is it?"})
        self.assertEqual(["transcript", "error"], [e["type"] for e in events])
        self.assertIn("Could not reach", events[-1]["error"])
        session = self.app.sessions[s["session_id"]]
        for _ in range(50):  # the patient's answer may still be arriving in the background
            if len(session.history) == 0:
                break
            time.sleep(0.1)
        self.assertEqual(0, len(session.history))  # the unheard turn was taken back (the doctor speaks first)

    def test_file_name_cannot_inject_form_fields(self):  # finding: unsafe file name
        _, s = post(self.base, "/api/session", {"case_id": "chest_pain_marcus", "persona_id": "anxious",
                                                 "speak": False})
        post(self.base, "/api/turn", {"session_id": s["session_id"], "audio_b64": "aGVsbG8=", "speak": False,
                                       "audio_name": 'x"\r\nContent-Disposition: form-data; name="model"\r\n\r\nevil'})
        body = next(c["body"] for c in FakeOpenAI.calls if c["path"].endswith("/audio/transcriptions"))
        self.assertEqual(1, body.count(b'name="model"'))
        self.assertNotIn(b"evil\r\n", body)


if __name__ == "__main__":
    unittest.main()
