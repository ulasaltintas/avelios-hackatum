"""Patient sounds (coughs, sighs...): only ones the case supports, never two replies in a row, spoken as an
ElevenLabs audio tag before the words and never shown in the chat text. Offline."""
import json
import threading
import unittest
from dataclasses import replace
from http.server import ThreadingHTTPServer

from test_elevenlabs import FakeElevenLabs
from vip.config import get_settings
from vip.elevenlabs_api import ElevenLabsClient
from vip.patient import PatientSession
from vip.prompts import allowed_sounds, build_system_prompt
from vip.voice import ELEVENLABS_VOICES, ElevenLabsVoice

ANXIOUS = {"persona_id": "anxious", "description": "Worried.", "speaking_style": "Fast."}
CALM = {"persona_id": "matter_of_fact", "description": "Plain.", "speaking_style": "Plain."}


def fact(fid, category, clinical, lay="..."):
    return {"id": fid, "category": category, "clinical": clinical, "lay": lay}


def case(*facts):
    return {"case_id": "T1", "speaker": "patient", "facts": list(facts),
            "patient": {"name": "Sam", "age": 50, "gender": "male"}}


COUGH_CASE = case(fact("c1", "presenting complaint", "Dry cough for six months.", "I've had this cough for ages."),
                  fact("n1", "negatives", "No runny nose.", "No."))


class FixedBrain:
    """Answers with a given sound, like the model would in its JSON."""

    def __init__(self):
        self.sound = ""
        self.reply = "It's mostly at night."

    def respond(self, session, question):
        return ({"emotion": "neutral", "delivery": "", "sound": self.sound, "reply": self.reply,
                 "revealed_fact_ids": [], "new_details": [], "ending": False}, {}, "mock")


REFLUX_CASE = case(fact("r1", "presenting complaint", "Heartburn and burping after meals.", "I keep burping."),
                   fact("r2", "presenting complaint", "Upper abdominal pain.", "My stomach hurts."))
KNEE_CASE = case(fact("k1", "presenting complaint", "Knee pain when walking.", "My knee hurts."))
BREATH_CASE = case(fact("b1", "presenting complaint", "Shortness of breath on exertion.", "I get out of breath."))


class AllowedSoundsTest(unittest.TestCase):
    def test_sounds_follow_current_symptoms(self):
        sounds = allowed_sounds(COUGH_CASE, CALM)
        self.assertIn("coughs", sounds)
        self.assertIn("clears throat", sounds)
        self.assertIn("sighs", sounds)
        self.assertNotIn("sniffs", sounds)  # "No runny nose" is a negative, not a symptom
        self.assertNotIn("laughs", sounds)  # only some personalities laugh

    def test_negated_and_past_facts_do_not_count(self):
        sounds = allowed_sounds(case(fact("n", "negatives", "No cough."),
                                     fact("p", "past medical history", "Had a cough with flu last year."),
                                     fact("x", "presenting complaint", "No cough, but chest pain.")), CALM)
        self.assertNotIn("coughs", sounds)

    def test_word_boundaries_and_personality(self):
        self.assertNotIn("burps", allowed_sounds(case(fact("a", "presenting complaint", "Pain near the window.")), CALM))
        self.assertIn("burps", allowed_sounds(case(fact("a", "presenting complaint", "Heartburn after meals.")), CALM))
        self.assertIn("laughs", allowed_sounds(COUGH_CASE, ANXIOUS))

    def test_prompt_lists_only_this_cases_sounds(self):
        prompt = build_system_prompt(COUGH_CASE, CALM)
        self.assertIn("SOUNDS\nYou can make ONE of these sounds just before a reply: coughs, clears throat", prompt)
        self.assertNotIn("burps", prompt.split("SOUNDS\n")[1].split("\n")[0])


class SessionSoundTest(unittest.TestCase):
    def setUp(self):
        self.brain = FixedBrain()
        self.session = PatientSession(COUGH_CASE, CALM, self.brain)

    def test_allowed_sound_is_kept_but_not_in_the_text(self):
        self.brain.sound = "coughs"
        answer = self.session.ask("When is it worse?")
        self.assertEqual("coughs", answer["sound"])
        self.assertNotIn("[", answer["reply"])

    def test_sound_the_case_does_not_support_is_dropped(self):
        self.brain.sound = "burps"
        self.assertEqual("", self.session.ask("When is it worse?")["sound"])

    def test_never_two_sounds_in_a_row(self):
        self.brain.sound = "coughs"
        self.assertEqual("coughs", self.session.ask("When is it worse?")["sound"])
        self.assertEqual("", self.session.ask("And during the day?")["sound"])
        self.assertEqual("coughs", self.session.ask("Anything else?")["sound"])

    def test_coughs_when_asked_about_the_cough(self):
        self.brain.sound = "sighs"
        self.assertEqual("sighs", self.session.ask("How are you?")["sound"])
        self.brain.sound = ""  # the model forgot: the patient still coughs, even right after a sigh
        self.assertEqual("coughs", self.session.ask("Tell me about the coughing.")["sound"])

    def test_coughs_at_least_every_few_replies(self):
        sounds = [self.session.ask(q)["sound"] for q in ["Hi.", "Any fever?", "Do you smoke?", "Any allergies?",
                                                         "Any pets?", "Any travel?", "Weight loss?", "Sleep?"]]
        self.assertEqual(["", "", "", "coughs", "", "", "", "coughs"], sounds)  # one in every 4 replies

    def test_patients_without_a_cough_never_cough(self):
        session = PatientSession(case(fact("p", "presenting complaint", "Knee pain when walking.")), CALM, self.brain)
        self.assertEqual([""] * 6, [session.ask(q)["sound"] for q in ["Do you have a cough?"] * 6])

    def test_no_sound_on_the_goodbye(self):
        self.brain.sound = "sighs"
        self.assertEqual("", self.session.ask("Thanks, goodbye, take care.")["sound"])


class ElevenLabsSoundTest(unittest.TestCase):
    def test_sound_is_an_audio_tag_before_the_words(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), FakeElevenLabs)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            FakeElevenLabs.calls = []
            voice = ElevenLabsVoice(replace(get_settings(), elevenlabs_key="el-test"))
            voice.client = ElevenLabsClient("el-test", base_url=f"http://127.0.0.1:{server.server_port}/v1")
            voice.speak("It's mostly at night.", COUGH_CASE, CALM, "neutral", sound="coughs")
            voice.speak("No, nothing else.", COUGH_CASE, CALM, "neutral")
            voice.speak("It hurts.", COUGH_CASE, CALM, "neutral", sound="groans")
        finally:
            server.shutdown()
            server.server_close()
        texts = [json.loads(c["body"])["text"] for c in FakeElevenLabs.calls]
        self.assertEqual(["[coughs] It's mostly at night.", "No, nothing else.", "[groans in pain] It hurts."], texts)


class ParentSpeakingTest(unittest.TestCase):
    """A parent answering for a child: no child's symptom sounds, and the parent's own voice."""

    def setUp(self):
        self.case = {**COUGH_CASE, "speaker": "parents of the patient",
                     "patient": {"name": "Leo", "age": 4, "gender": "male"},
                     "carer": {"name": "Leah", "relation": "mother", "gender": "female", "age": 24,
                               "occupation": "nurse"}}

    def test_parent_does_not_cough_for_the_child(self):
        from vip.prompts import main_sound
        self.assertEqual(["sighs"], allowed_sounds(self.case, CALM))
        self.assertEqual("", main_sound(self.case))
        session = PatientSession(self.case, CALM, FixedBrain())
        self.assertEqual("", session.ask("Does he cough at night?")["sound"])

    def test_parent_voice_follows_the_parent(self):
        from vip.voice import _gender, age_group, pick_elevenlabs_voice
        self.assertEqual(("female", "young"), (_gender(self.case), age_group(self.case)))
        self.assertIn(pick_elevenlabs_voice(self.case), ELEVENLABS_VOICES[("female", "young")])
        unknown = {**self.case, "carer": {}}  # no record and "parents": never the child's gender
        self.assertEqual("other", _gender(unknown))


class OtherSoundsTest(unittest.TestCase):
    """Beyond the cough: burps, panting and groans follow the same rules."""

    def ask_all(self, the_case, questions, reply="It's mostly at night."):
        brain = FixedBrain()
        brain.reply = reply
        session = PatientSession(the_case, CALM, brain)
        return [session.ask(q)["sound"] for q in questions]

    def test_main_sound_is_the_first_symptom_with_one(self):
        from vip.prompts import main_sound
        self.assertEqual("burps", main_sound(REFLUX_CASE))
        self.assertEqual("panting", main_sound(BREATH_CASE))
        self.assertEqual("coughs", main_sound(COUGH_CASE))
        self.assertEqual("", main_sound(KNEE_CASE))  # pain has a sound, but it does not repeat

    def test_reflux_patient_burps_when_asked_and_every_few_replies(self):
        sounds = self.ask_all(REFLUX_CASE, ["Any heartburn?", "Fever?", "Weight loss?", "Smoking?", "Alcohol?"])
        self.assertEqual(["burps", "", "", "", "burps"], sounds)

    def test_pain_groans_only_when_asked_about_it(self):
        sounds = self.ask_all(KNEE_CASE, ["Hi.", "Any fever?", "Does it hurt to walk?", "Smoking?", "Alcohol?",
                                          "Sleep?", "Diet?", "Work?"])
        self.assertEqual(["", "", "groans", "", "", "", "", ""], sounds)

    def test_breathless_patient_pants(self):
        self.assertEqual("panting", self.ask_all(BREATH_CASE, ["Do you get breathless on the stairs?"])[0])

    def test_no_sound_when_the_answer_is_no(self):
        self.assertEqual([""], self.ask_all(KNEE_CASE, ["Any chest pain?"], reply="No, no chest pain."))

    def test_main_complaint_sound_even_if_the_reply_starts_with_no(self):
        # "Tell me about the cough." -> "No, it's completely dry." still coughs
        self.assertEqual(["coughs"], self.ask_all(COUGH_CASE, ["Tell me about the cough."],
                                                  reply="No, it's completely dry."))

    def test_main_sound_wins_when_several_fit(self):
        self.assertEqual(["burps"], self.ask_all(REFLUX_CASE, ["Does the heartburn hurt, is it painful?"]))

    def test_no_trigger_for_a_symptom_the_patient_does_not_have(self):
        self.assertEqual(["", ""], self.ask_all(KNEE_CASE, ["Do you have a cough?", "Any heartburn?"]))


if __name__ == "__main__":
    unittest.main()
