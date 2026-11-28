"""Speech-to-text and emotional text-to-speech via OpenAI."""
from __future__ import annotations

import os
import random
import re
import time

from .config import Settings, stt_cost, tts_cost
from .openai_api import OpenAIClient

# Each patient gets one voice from the pool for their gender, fixed for the whole talk.
# Override with VIP_VOICES_MALE / VIP_VOICES_FEMALE in .env (comma-separated), e.g. to add newer voices.
VOICE_POOLS = {
    "male": ["ash", "ballad", "echo", "verse", "onyx"],
    "female": ["coral", "nova", "sage", "shimmer"],
}
FALLBACK_VOICE = "alloy"

EMOTION_DELIVERY = {
    "neutral": "calm and natural",
    "anxious": "anxious: slightly fast, a bit shaky, with nervous pauses",
    "worried": "worried and concerned, a little hesitant",
    "in_pain": "uncomfortable and in pain: strained, short of breath between phrases",
    "tired": "tired and flat, slow and low energy",
    "embarrassed": "embarrassed: quieter, a little awkward, hesitant",
    "irritated": "mildly irritated and impatient",
    "sad": "sad and subdued, slower",
    "relieved": "relieved, the tension easing out of the voice",
    "amused": "lightly amused, a small laugh in the voice",
}

PERSONA_DELIVERY = {
    "anxious": "Generally tense and quick to worry.",
    "chatty": "Warm, talkative and animated.",
    "downplayer": "Relaxed, casual and a bit dismissive, shrugging things off.",
    "matter_of_fact": "Plain, cooperative and to the point.",
}

# Helps transcription with words a doctor is likely to say.
STT_PROMPT = ("A doctor is taking a medical history: chest pain, shortness of breath, cough, wheeze, "
              "palpitations, fever, medications, allergies, smoking, alcohol, family history.")


def _speaker_is_carer(case: dict) -> bool:
    return str(case.get("speaker", "patient")).strip().lower() != "patient"


def _gender(case: dict) -> str:
    """Gender of whoever speaks: the patient, or the carer answering for them (a baby's mother)."""
    if _speaker_is_carer(case):
        speaker = str(case.get("speaker", "")).lower()
        if re.search(r"\b(mother|mum|mom|daughter|wife|grandmother|aunt|sister)\b", speaker):
            return "female"
        if re.search(r"\b(father|dad|son|husband|grandfather|uncle|brother)\b", speaker):
            return "male"
    g = str(case["patient"].get("gender", "")).lower()
    return "female" if g.startswith("f") else "male" if g.startswith("m") else "other"


def voice_pool(gender: str) -> list[str]:
    env = os.environ.get(f"VIP_VOICES_{gender.upper()}", "")
    custom = [v.strip() for v in env.split(",") if v.strip()]
    return custom or VOICE_POOLS.get(gender, [FALLBACK_VOICE])


def pick_voice(case: dict, persona: dict) -> str:
    """Same patient -> same voice; different patients get different voices."""
    if persona.get("tts_voice") or case["patient"].get("voice"):
        return persona.get("tts_voice") or case["patient"]["voice"]
    return random.Random(case["case_id"]).choice(voice_pool(_gender(case)))


def describe_voice(case: dict) -> str:
    age = 35 if _speaker_is_carer(case) else (case["patient"].get("age") or 40)  # a carer is an adult
    if age < 18:
        sound = "a teenager: young, quick, a little unsure of themselves"
    elif age < 30:
        sound = "a young adult: casual and quick"
    elif age < 50:
        sound = "a middle-aged adult: natural, everyday"
    elif age < 70:
        sound = "an older adult: a bit slower and lower, a little weathered"
    else:
        sound = "an elderly person: slower, softer, slightly frail"
    return f"Voice: {sound}."


def voice_instructions(case: dict, persona: dict, emotion: str, delivery: str = "") -> str:
    p = case["patient"]
    character = persona.get("voice_instructions") or PERSONA_DELIVERY.get(persona["persona_id"], "")
    this_line = f" For this line: {delivery.rstrip('.')}." if delivery else ""
    who = (f"the {case['speaker']}, talking to a doctor about {p['name']}" if _speaker_is_carer(case)
           else f"{p['name']}, a {p.get('age_text') or str(p['age']) + '-year-old'} {p['gender']} patient talking to a doctor")
    return (f"You are {who}. "
            f"{describe_voice(case)} Personality: {character} "
            f"Right now you sound {EMOTION_DELIVERY.get(emotion, 'natural')}.{this_line} "
            "Speak like a real person in a consultation, not a narrator or announcer: natural rhythm, real "
            "pauses at '...' and dashes, fillers said casually and quickly, never over-enunciated.")


class Voice:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.client = OpenAIClient(settings.api_key, settings.base_url)

    def transcribe(self, audio: bytes, filename: str) -> dict:
        started = time.perf_counter()
        text = self.client.transcribe(audio, filename, self.settings.stt_model, prompt=STT_PROMPT)
        return {"text": text, "ms": round((time.perf_counter() - started) * 1000),
                "cost_usd": stt_cost(self.settings.stt_model, text)}

    def speak(self, text: str, case: dict, persona: dict, emotion: str, delivery: str = "") -> dict:
        started = time.perf_counter()
        # WAV: OpenAI's recommended format for the fastest speech (no MP3 encoding step); same price.
        audio = self.client.speech(text, self.settings.tts_model, pick_voice(case, persona),
                                   voice_instructions(case, persona, emotion, delivery), response_format="wav")
        return {"audio": audio, "mime": "audio/wav", "ms": round((time.perf_counter() - started) * 1000),
                "cost_usd": tts_cost(self.settings.tts_model, text)}
