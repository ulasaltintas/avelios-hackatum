"""ElevenLabs voice: voice choice by age and gender, and the REST calls (against a local fake server, offline)."""
import json
import threading
import unittest
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from vip.config import elevenlabs_tts_credits, get_settings
from vip.elevenlabs_api import ElevenLabsClient
from vip.voice import (ELEVENLABS_NEUTRAL_VOICE, ELEVENLABS_VOICES, ElevenLabsVoice, OpenAIVoice, Voice, age_group,
                       pick_elevenlabs_voice)


def case(case_id="C1", age=40, gender="female", speaker="patient"):
    return {"case_id": case_id, "speaker": speaker, "patient": {"name": "Sam", "age": age, "gender": gender}}


class FakeElevenLabs(BaseHTTPRequestHandler):
    calls: list = []

    def do_POST(self):  # noqa: N802
        body = self.rfile.read(int(self.headers["Content-Length"]))
        FakeElevenLabs.calls.append({"path": self.path, "key": self.headers.get("xi-api-key"),
                                     "auth": self.headers.get("Authorization"), "body": body})
        if self.path.startswith("/v1/speech-to-text"):
            out, kind = json.dumps({"text": " How long have you had the cough? "}).encode(), "application/json"
        else:
            out, kind = b"ID3-fake-mp3", "audio/mpeg"
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *args):
        pass


class VoiceChoiceTest(unittest.TestCase):
    def test_age_groups(self):
        self.assertEqual("young", age_group(case(age=22)))
        self.assertEqual("adult", age_group(case(age=45)))
        self.assertEqual("older", age_group(case(age=75)))
        self.assertEqual("adult", age_group(case(age=None)))
        self.assertEqual("adult", age_group(case(age=8, speaker="mother of the patient")))  # the carer speaks

    def test_voice_fits_and_stays_the_same(self):
        old_woman = case("RES0104", age=80, gender="female")
        voice = pick_elevenlabs_voice(old_woman)
        self.assertIn(voice, ELEVENLABS_VOICES[("female", "older")])
        self.assertEqual(voice, pick_elevenlabs_voice(old_woman))
        self.assertIn(pick_elevenlabs_voice(case(age=20, gender="male")), ELEVENLABS_VOICES[("male", "young")])
        self.assertEqual(ELEVENLABS_NEUTRAL_VOICE, pick_elevenlabs_voice(case(gender="")))

    def test_provider_switch(self):
        base = replace(get_settings(), api_key="test-key", elevenlabs_key="el-test")
        self.assertIsInstance(Voice(replace(base, voice_provider="elevenlabs")), ElevenLabsVoice)
        self.assertIsInstance(Voice(replace(base, voice_provider="openai")), OpenAIVoice)

    def test_credits(self):
        self.assertEqual(5, elevenlabs_tts_credits("eleven_v4_turbo", "0123456789"))
        self.assertEqual(10, elevenlabs_tts_credits("eleven_v4", "0123456789"))


class ElevenLabsCallsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeElevenLabs)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.client = ElevenLabsClient("el-test", base_url=f"http://127.0.0.1:{cls.server.server_port}/v1")

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        FakeElevenLabs.calls = []

    def test_speech(self):
        audio = self.client.speech("Hello, doctor.", "eleven_v4_turbo", "pqHfZKP75CvOlQylNhV4")
        self.assertEqual(b"ID3-fake-mp3", audio)
        call = FakeElevenLabs.calls[0]
        self.assertEqual("/v1/text-to-speech/pqHfZKP75CvOlQylNhV4?output_format=mp3_44100_128", call["path"])
        self.assertEqual("el-test", call["key"])
        self.assertIsNone(call["auth"])  # never sends the OpenAI-style header
        self.assertEqual({"text": "Hello, doctor.", "model_id": "eleven_v4_turbo"}, json.loads(call["body"]))

    def test_voice_id_cannot_change_the_path(self):
        self.client.speech("Hi.", "eleven_v4_turbo", "../../v1/user?x=1")
        self.assertTrue(FakeElevenLabs.calls[0]["path"].startswith("/v1/text-to-speech/v1userx1?"))

    def test_transcribe(self):
        text = self.client.transcribe(b"webm-bytes", 'speech".webm', "scribe_v1")
        self.assertEqual("How long have you had the cough?", text)
        body = FakeElevenLabs.calls[0]["body"]
        self.assertEqual("/v1/speech-to-text", FakeElevenLabs.calls[0]["path"])
        self.assertIn(b'name="model_id"\r\n\r\nscribe_v1', body)
        self.assertIn(b'name="language_code"\r\n\r\nen', body)
        self.assertIn(b'filename="speech.webm"', body)  # the quote was stripped
        self.assertIn(b"webm-bytes", body)


if __name__ == "__main__":
    unittest.main()
