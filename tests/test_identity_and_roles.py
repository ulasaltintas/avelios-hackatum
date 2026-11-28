"""Tests for: no background generation (identity first, story on click) and the patient never taking the
doctor's role. Run with the other tests: python -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import random
import unittest
import urllib.request
from dataclasses import replace
from http.server import ThreadingHTTPServer

from test_vip import CASES, PERSONAS, FakeOpenAI, post, post_stream, start  # noqa: F401

from vip import server as vip_server
from vip.config import get_settings
from vip.generator import CONDITIONS, mock_case, pick_identity, pick_profile
from vip.patient import MockBrain, PatientSession, drop_doctor_questions
from vip.prompts import build_system_prompt
from vip.server import make_server


def get(base: str, path: str) -> dict:
    with urllib.request.urlopen(base + path, timeout=10) as r:
        return json.loads(r.read())


class IdentityFirst(unittest.TestCase):
    def test_condition_always_fits_the_shown_person(self):
        rng = random.Random(7)
        for _ in range(500):
            spec = rng.choice(["any", "genitourinary", "musculoskeletal", "endocrine", "mental_health"])
            who = pick_identity(spec, rng)
            profile = pick_profile(spec, rng, who)
            _, _, lo, hi, sex = next(c for c in CONDITIONS if c[1] == profile["condition"])
            self.assertEqual((who["name"], who["age"], who["gender"]),
                             (profile["name"], profile["age"], profile["gender"]))
            self.assertTrue(lo <= who["age"] <= hi)
            self.assertTrue(sex is None or sex.lower() == who["gender"][0])
            self.assertTrue(spec == "any" or profile["specialty"] == spec)

    def test_mock_case_uses_the_identity(self):
        case = mock_case(list(CASES.values()), random.Random(1), {"name": "Ana Silva", "age": 30, "gender": "male"})
        self.assertEqual({"name": "Ana Silva", "age": 30, "gender": "male"},
                         {k: case["patient"][k] for k in ("name", "age", "gender")})

    def test_nothing_is_generated_until_start(self):
        FakeOpenAI.calls = []
        fake = start(ThreadingHTTPServer(("127.0.0.1", 0), FakeOpenAI))
        settings = replace(get_settings(), api_key="test-key", port=0, voice_provider="openai",
                           base_url=f"http://127.0.0.1:{fake.server_address[1]}/v1")
        server = start(make_server(settings))
        base = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            get(base, "/api/status")
            get(base, "/api/cases")
            who = get(base, "/api/identity?specialty=musculoskeletal")
            get(base, "/api/identity?specialty=nonsense")  # unknown area: still answers
            self.assertEqual([], FakeOpenAI.calls)  # page load and previews cost nothing
            self.assertEqual({"name", "age", "gender"}, set(who))

            code, s = post(base, "/api/session", {"specialty": "musculoskeletal", "persona_id": "anxious",
                                                   "identity": who, "speak": False})
            self.assertEqual(200, code, s)
            self.assertEqual((who["name"], who["age"], who["gender"]),
                             (s["patient"]["name"], s["patient"]["age"], s["patient"]["gender"]))
            names = [json.loads(c["body"])["response_format"]["json_schema"]["name"] for c in FakeOpenAI.calls]
            self.assertEqual(["patient_case", "case_review"], names)  # generated only now, on Start
            self.assertIn(f"{who['name']}, {who['age']}-year-old {who['gender']}",
                          json.loads(FakeOpenAI.calls[0]["body"])["messages"][1]["content"])

            code, s = post(base, "/api/session", {"specialty": "any", "persona_id": "anxious", "speak": False,
                                                   "identity": {"name": "x", "age": True, "gender": "robot"}})
            self.assertEqual(200, code, s)  # a malformed identity is ignored; the server picks someone
            self.assertNotEqual("x", s["patient"]["name"])
        finally:
            server.shutdown(); server.server_close()
            fake.shutdown(); fake.server_close()


class PatientStaysThePatient(unittest.TestCase):
    def test_doctor_questions_are_removed(self):
        self.assertEqual("That's great to hear!", drop_doctor_questions("That's great to hear! So, what brings you in today?"))
        self.assertEqual("", drop_doctor_questions("So, what can I do for you?"))
        kept = ["Not great, to be honest. And you?", "My wife asks what brings on these attacks. I don't know."]
        for reply in kept:
            self.assertEqual(reply, drop_doctor_questions(reply))

    def test_prompt_forbids_the_doctors_role(self):
        prompt = build_system_prompt(CASES["chest_pain_marcus"], PERSONAS["chatty"])
        self.assertIn("never ask what\n   brings them in", prompt)
        self.assertIn('small talk ("How are you?"), answer briefly and honestly', prompt)  # in fresh words, no stock line

    def test_streamed_reply_never_speaks_the_doctors_question(self):
        FakeOpenAI.calls = []
        fake = start(ThreadingHTTPServer(("127.0.0.1", 0), FakeOpenAI))
        settings = replace(get_settings(), api_key="test-key", port=0, voice_provider="openai",
                           base_url=f"http://127.0.0.1:{fake.server_address[1]}/v1")
        server = start(make_server(settings))
        base = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            _, s = post(base, "/api/session", {"case_id": "chest_pain_marcus", "persona_id": "chatty", "speak": False})
            FakeOpenAI.reply_override = "That's great to hear! So, what brings you in today? I'm all ears."
            FakeOpenAI.calls = []
            events = post_stream(base, {"session_id": s["session_id"], "text": "I'm good too, thank you."})
            done = events[-1]
            self.assertEqual("That's great to hear! I'm all ears.", done["reply"])
            spoken = " ".join(json.loads(c["body"])["input"] for c in FakeOpenAI.calls if c["path"].endswith("/audio/speech"))
            self.assertNotIn("brings you", spoken)
            history = vip_server.Handler.app.sessions[s["session_id"]].history
            self.assertNotIn("brings you", history[-1]["text"])
        finally:
            FakeOpenAI.reply_override = None
            server.shutdown(); server.server_close()
            fake.shutdown(); fake.server_close()

    def test_mock_patient_session_unaffected(self):
        session = PatientSession(CASES["chest_pain_marcus"], PERSONAS["matter_of_fact"], MockBrain())
        session.start()
        self.assertIn("left side", session.ask("Where is the pain?")["reply"])


if __name__ == "__main__":
    unittest.main()
