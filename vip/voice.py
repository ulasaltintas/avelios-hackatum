"""Speech-to-text and the patient's voice: ElevenLabs (default when ELEVENLABS_API_KEY is set) or OpenAI."""
from __future__ import annotations

import os
import random
import re
import time

from .config import Settings, elevenlabs_tts_cost, stt_cost, tts_cost
from .elevenlabs_api import ElevenLabsClient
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
        carer = str((case.get("carer") or {}).get("gender", "")).lower()  # set by scripts/fill_missing.py
        if carer in ("female", "male"):
            return carer
        speaker = str(case.get("speaker", "")).lower()
        if re.search(r"\b(mother|mum|mom|daughter|wife|grandmother|aunt|sister)\b", speaker):
            return "female"
        if re.search(r"\b(father|dad|son|husband|grandfather|uncle|brother)\b", speaker):
            return "male"
        return "other"  # never the child's gender: the child is not the one speaking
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
    age = ((case.get("carer") or {}).get("age") or 35) if _speaker_is_carer(case) else (case["patient"].get("age") or 40)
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


class OpenAIVoice:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.client = OpenAIClient(settings.api_key, settings.base_url)

    def transcribe(self, audio: bytes, filename: str) -> dict:
        started = time.perf_counter()
        text = self.client.transcribe(audio, filename, self.settings.stt_model, prompt=STT_PROMPT)
        return {"text": text, "ms": round((time.perf_counter() - started) * 1000),
                "cost_usd": stt_cost(self.settings.stt_model, text)}

    def speak(self, text: str, case: dict, persona: dict, emotion: str, delivery: str = "", sound: str = "") -> dict:
        started = time.perf_counter()
        if sound:  # OpenAI would read a bracketed tag aloud: ask for the sound in the instructions instead
            delivery = f"{sound} first, then: {delivery}" if delivery else f"{sound} first"
        # WAV: OpenAI's recommended format for the fastest speech (no MP3 encoding step); same price.
        audio = self.client.speech(text, self.settings.tts_model, pick_voice(case, persona),
                                   voice_instructions(case, persona, emotion, delivery), response_format="wav")
        return {"audio": audio, "mime": "audio/wav", "ms": round((time.perf_counter() - started) * 1000),
                "cost_usd": tts_cost(self.settings.tts_model, text)}


# -- ElevenLabs ---------------------------------------------------------------
# Voice ids by (gender, age group). Young/adult voices are ElevenLabs' default voices; the older ones come from
# its public voice library. To change one: ElevenLabs -> Voices -> a voice's menu -> Copy voice ID.
ELEVENLABS_VOICES = {
    ("male", "young"): ["TX3LPaxmHKxFdv7VOQHJ", "bIHbv24MWmeRgasZH58o", "UgBBYS2sOqTuMpoF3BR0"],  # Liam, Will, Mark
    ("male", "adult"): ["nPczCjzI2devNBz1zQrb", "iP95p4xoKVk53GoZ742B", "cjVigY5qzO86Huf0OWal"],  # Brian, Chris, Eric
    ("male", "older"): ["pqHfZKP75CvOlQylNhV4"],                                            # Bill
    ("female", "young"): ["cgSgspJ2msm6clMCkdW9", "FGY2WhTYpPnrIDTdsKH5", "EXAVITQu4vr4xnSDxMaL"],  # Jessica, Laura, Sarah
    ("female", "adult"): ["hpp4J3VqNfWAUOO0d1Us", "XrExE9yKIg1WjnnlVkGX"],                  # Bella, Matilda
    ("female", "older"): ["jVMsZEw3hfmEAe9OUUtS", "mdpRX5ndZ28fmYwb5P0J"],                  # Nan, Gramma Sherry
}
ELEVENLABS_NEUTRAL_VOICE = "SAz9YHcvj6GT2YYXdXww"  # River: gender unknown
# Audio tags are free text; for some sounds a fuller wording is performed more reliably (tested: plain
# "groans" often comes out as a sigh, "groans in pain" as a groan).
ELEVENLABS_TAGS = {"groans": "groans in pain", "panting": "breathing heavily"}
# The reply's emotion as an audio tag before the words, so the voice itself changes (ElevenLabs has no
# per-line instructions like OpenAI's). Neutral gets no tag. Only these fixed words are ever sent as a tag:
# the free-text delivery could be read aloud.
ELEVENLABS_EMOTION_TAGS = {
    "anxious": "nervously", "worried": "worried", "in_pain": "in pain", "tired": "tired",
    "embarrassed": "embarrassed", "irritated": "annoyed", "sad": "sad", "relieved": "relieved",
    "amused": "amused",
}


def elevenlabs_text(text: str, emotion: str = "", sound: str = "") -> str:
    """The words with their audio tags: the sound first, then the emotion ("[coughs] [nervously] Yes...")."""
    tags = [ELEVENLABS_TAGS.get(sound, sound)] if sound else []
    if emotion in ELEVENLABS_EMOTION_TAGS:
        tags.append(ELEVENLABS_EMOTION_TAGS[emotion])
    return "".join(f"[{tag}] " for tag in tags) + text


def age_group(case: dict) -> str:
    """young (<30), adult, older (60+) of whoever speaks; a carer by their own age (unknown: adult)."""
    age = (case.get("carer") or {}).get("age") if _speaker_is_carer(case) else case["patient"].get("age")
    if not isinstance(age, (int, float)):
        return "adult"
    return "young" if age < 30 else "older" if age >= 60 else "adult"


def pick_elevenlabs_voice(case: dict) -> str:
    """Same patient -> same voice, matched to the speaker's gender and age."""
    pool = ELEVENLABS_VOICES.get((_gender(case), age_group(case))) or [ELEVENLABS_NEUTRAL_VOICE]
    return random.Random(case["case_id"]).choice(pool)


class ElevenLabsVoice:
    """ElevenLabs Scribe for the doctor, an age- and gender-matched ElevenLabs voice for the patient.
    The voice carries emotion from the words themselves (no per-line instructions like OpenAI's)."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.client = ElevenLabsClient(settings.elevenlabs_key)

    def transcribe(self, audio: bytes, filename: str) -> dict:
        started = time.perf_counter()
        text = self.client.transcribe(audio, filename, self.settings.elevenlabs_stt_model)
        return {"text": text, "ms": round((time.perf_counter() - started) * 1000),
                "cost_usd": 0.0}  # billed by audio length; not estimated (see config.py)

    def speak(self, text: str, case: dict, persona: dict, emotion: str, delivery: str = "", sound: str = "") -> dict:
        """sound (e.g. "coughs") and the emotion are performed before the words, as ElevenLabs audio tags."""
        started = time.perf_counter()
        model = self.settings.elevenlabs_tts_model
        audio = self.client.speech(elevenlabs_text(text, emotion, sound), model, pick_elevenlabs_voice(case))
        return {"audio": audio, "mime": "audio/mpeg", "ms": round((time.perf_counter() - started) * 1000),
                "cost_usd": elevenlabs_tts_cost(model, text)}

    def warm(self, case: dict) -> None:
        """Library voices take ~10 s on their first use: say one syllable now (about 1 credit) so the
        patient's first reply is quick. Also opens the connections ahead of time."""
        try:
            self.client.warm(2)
            self.client.speech("Mm.", self.settings.elevenlabs_tts_model, pick_elevenlabs_voice(case))
        except Exception:  # noqa: BLE001 - only an optimisation
            pass


def Voice(settings: Settings):  # noqa: N802 - kept as the name the server already uses
    """The configured voice: ElevenLabs or OpenAI."""
    if settings.voice_provider == "elevenlabs":
        return ElevenLabsVoice(settings)
    return OpenAIVoice(settings)
