"""The patient's emotion reaches the ElevenLabs voice as an audio tag, and the prompt asks for honest
emotions and a real reaction to an inappropriate doctor. Offline."""
import json
import threading
import unittest
from dataclasses import replace
from http.server import ThreadingHTTPServer

from test_elevenlabs import FakeElevenLabs
from test_sounds import CALM, COUGH_CASE
from vip.config import get_settings
from vip.elevenlabs_api import ElevenLabsClient
from vip.prompts import EMOTIONS, build_system_prompt
from vip.voice import ELEVENLABS_EMOTION_TAGS, ElevenLabsVoice, elevenlabs_text


class EmotionTagTest(unittest.TestCase):
    def test_every_emotion_but_neutral_has_a_tag(self):
        self.assertEqual(set(EMOTIONS) - {"neutral"}, set(ELEVENLABS_EMOTION_TAGS))

    def test_tags_before_the_words(self):
        self.assertEqual("It's fine.", elevenlabs_text("It's fine.", "neutral"))
        self.assertEqual("[nervously] Is it serious?", elevenlabs_text("Is it serious?", "anxious"))
        self.assertEqual("[annoyed] Excuse me?", elevenlabs_text("Excuse me?", "irritated"))
        self.assertEqual("[coughs] [tired] Yes.", elevenlabs_text("Yes.", "tired", "coughs"))
        self.assertEqual("[groans in pain] It hurts.", elevenlabs_text("It hurts.", "neutral", "groans"))

    def test_unknown_emotion_adds_nothing(self):
        self.assertEqual("Hi.", elevenlabs_text("Hi.", "ecstatic, shouting"))

    def test_voice_sends_the_emotion(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), FakeElevenLabs)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            FakeElevenLabs.calls = []
            voice = ElevenLabsVoice(replace(get_settings(), elevenlabs_key="el-test"))
            voice.client = ElevenLabsClient("el-test", base_url=f"http://127.0.0.1:{server.server_port}/v1")
            voice.speak("That's not appropriate.", COUGH_CASE, CALM, "irritated", "firm, cold")
        finally:
            server.shutdown()
            server.server_close()
        sent = json.loads(FakeElevenLabs.calls[0]["body"])["text"]
        self.assertEqual("[annoyed] That's not appropriate.", sent)  # the free-text delivery is never sent


class PromptEmotionRulesTest(unittest.TestCase):
    def setUp(self):
        self.prompt = build_system_prompt(COUGH_CASE, CALM)

    def test_neutral_is_not_the_default(self):
        self.assertIn("it is not neutral by default", self.prompt)
        self.assertIn("Feelings carry over", self.prompt)

    def test_inappropriate_doctor_rule(self):
        self.assertIn("If the doctor behaves inappropriately", self.prompt)
        self.assertIn("never thank them for it", self.prompt)
        self.assertIn("see rules 12 and 13", self.prompt)


if __name__ == "__main__":
    unittest.main()
