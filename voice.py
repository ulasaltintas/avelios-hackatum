"""Patient voice via ElevenLabs: speech-to-text for the doctor, an age- and gender-matched voice for the patient.

The patient's words come from the same text chat as typing (server.py /api/chat); this module only turns the
doctor's recording into text and the patient's reply into speech. The API key stays on the server.
Settings (.env): ELEVENLABS_API_KEY, ELEVENLABS_MODEL (default eleven_v4_turbo), ELEVENLABS_STT_MODEL (scribe_v1).
"""
import os
import random
import re
import threading

import httpx

from tracing import log_voice_usage

API = "https://api.elevenlabs.io"

# ElevenLabs voice ids by (gender, age group). Adult voices are ElevenLabs' default voices; the child and older
# ones come from the public voice library. Change them here after listening (ElevenLabs: Voices -> Copy voice ID).
VOICES = {
    ("male", "child"): ["8JVbfL6oEdmuxKn5DK2C"],                                            # Johnny Kid
    ("male", "young"): ["TX3LPaxmHKxFdv7VOQHJ", "bIHbv24MWmeRgasZH58o", "UgBBYS2sOqTuMpoF3BR0"],  # Liam, Will, Mark
    ("male", "adult"): ["nPczCjzI2devNBz1zQrb", "iP95p4xoKVk53GoZ742B", "cjVigY5qzO86Huf0OWal"],  # Brian, Chris, Eric
    ("male", "older"): ["pqHfZKP75CvOlQylNhV4"],                                            # Bill
    ("female", "child"): ["EeQEodFZVtBkjtgK3HBc"],                                          # Piku
    ("female", "young"): ["cgSgspJ2msm6clMCkdW9", "FGY2WhTYpPnrIDTdsKH5", "EXAVITQu4vr4xnSDxMaL"],  # Jessica, Laura, Sarah
    ("female", "adult"): ["hpp4J3VqNfWAUOO0d1Us", "XrExE9yKIg1WjnnlVkGX"],                  # Bella, Matilda
    ("female", "older"): ["jVMsZEw3hfmEAe9OUUtS", "mdpRX5ndZ28fmYwb5P0J"],                  # Nan, Gramma Sherry
}
NEUTRAL_VOICE = "SAz9YHcvj6GT2YYXdXww"  # River: gender unknown

CARER_GENDER = {"mother": "female", "mum": "female", "grandmother": "female", "wife": "female",
                "daughter": "female", "father": "male", "dad": "male", "grandfather": "male",
                "husband": "male", "son": "male"}
# Extra line for the patient prompt so the wording also fits the age (typed and spoken chat alike).
WORDING = {
    "child": "Use simple words and short sentences, like a child your age.",
    "young": "Use casual, informal wording.",
    "older": "Talk like an older person: unhurried, a little old-fashioned.",
}


def clean_gender(gender):
    gender = (gender or "").strip().lower()
    return gender if gender in ("female", "male") else None  # some cases store the string "null"


def speaker_profile(case, years):
    """(gender, age group, who-you-are sentence) for whoever speaks: the patient, or the carer answering for them."""
    speaker = case.get("speaker", "patient").lower()
    if speaker != "patient":  # e.g. "mother of the patient": their own age is unknown, so an adult
        gender = next((g for word, g in CARER_GENDER.items() if word in speaker.split()), None)
        noun = {"female": "woman", "male": "man"}.get(gender, "person")
        return gender, "adult", f"You are the {speaker}, an adult {noun}"
    gender = clean_gender(case["patient"].get("gender"))
    group = ("adult" if years is None else "child" if years < 13 else "young" if years < 30
             else "adult" if years < 60 else "older")
    minor = years is not None and years < 18
    noun = {"female": "girl" if minor else "woman", "male": "boy" if minor else "man"}.get(gender, "person")
    return gender, group, (f"You are a {years}-year-old {noun}" if years is not None else f"You are an adult {noun}")


def wording_rule(case, years):
    """Prompt line matching the speaker's age, or '' for adults."""
    _, group, who = speaker_profile(case, years)
    return f"\nHOW YOU TALK: {who}. {WORDING[group]}\n" if group in WORDING else ""


def pick_voice(case, years):
    gender, group, _ = speaker_profile(case, years)
    return random.choice(VOICES.get((gender, group)) or [NEUTRAL_VOICE])


def _key():
    key = os.environ.get("ELEVENLABS_API_KEY", "").strip()
    if not key or key.startswith("your-"):
        raise RuntimeError("ELEVENLABS_API_KEY is not set in .env")
    return key


def _client():
    return httpx.Client(base_url=API, headers={"xi-api-key": _key()}, timeout=60)


def tts_model():
    return os.environ.get("ELEVENLABS_MODEL", "eleven_v4_turbo")


def credits_for(text):
    """ElevenLabs credits for speaking `text`: turbo/flash/conversational models cost half per character."""
    return len(text) * (0.5 if re.search(r"turbo|flash|conversational", tts_model()) else 1.0)


def transcribe(audio: bytes, content_type: str, *, session_id=None, tags=None) -> str:
    model = os.environ.get("ELEVENLABS_STT_MODEL", "scribe_v1")
    with _client() as c:
        r = c.post("/v1/speech-to-text",
                   data={"model_id": model, "language_code": "en", "tag_audio_events": "false"},
                   files={"file": ("doctor.webm", audio, content_type or "audio/webm")})
    r.raise_for_status()
    text = (r.json().get("text") or "").strip()
    log_voice_usage(kind="speech-to-text", model=model, session_id=session_id, tags=tags, text=text,
                    audio_bytes=len(audio))
    return text


def speak(text: str, voice_id: str, *, session_id=None, tags=None):
    """Yield MP3 chunks of the patient saying `text`, as they arrive from ElevenLabs."""
    model = tts_model()
    with _client() as c, c.stream("POST", f"/v1/text-to-speech/{voice_id}/stream",
                                  params={"output_format": "mp3_44100_128"},
                                  json={"text": text, "model_id": model}) as r:
        if r.status_code != 200:
            raise RuntimeError(f"ElevenLabs text-to-speech failed ({r.status_code}): {r.read()[:200]!r}")
        yield from r.iter_bytes()
    log_voice_usage(kind="text-to-speech", model=model, session_id=session_id, tags=tags, text=text,
                    credits=credits_for(text))


def warm_up(voice_id: str):
    """Voices from the public library take ~10 s on their first use; say one syllable in the background so
    the first real reply is fast. Costs about one credit."""
    def run():
        try:
            for _ in speak("Mm.", voice_id):
                pass
        except Exception:
            pass  # only an optimisation
    threading.Thread(target=run, daemon=True).start()
