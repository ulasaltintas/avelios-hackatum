"""Settings, .env loading and (approximate) cost estimates."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_env(path: Path = ROOT / ".env") -> None:
    """Load KEY=VALUE lines from .env into os.environ (real env vars win)."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = re.split(r"\s+#", value, maxsplit=1)[0]  # drop inline comments
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key.strip(), value)


@dataclass
class Settings:
    api_key: str
    base_url: str
    chat_model: str
    judge_model: str
    gen_model: str
    stt_model: str
    tts_model: str
    host: str
    port: int
    dataset_dir: Path
    # Voice: "elevenlabs" (default when ELEVENLABS_API_KEY is set) or "openai". Chat always uses OpenAI.
    voice_provider: str = "openai"
    elevenlabs_key: str = ""
    elevenlabs_stt_model: str = "scribe_v1"
    elevenlabs_tts_model: str = "eleven_v4_turbo"

    @property
    def mock(self) -> bool:
        """No API key -> offline mock patient + the browser's own speech."""
        return not self.api_key


def get_settings() -> Settings:
    load_env()
    env = os.environ.get
    chat_model = env("OPENAI_MODEL", "gpt-4o-mini")
    elevenlabs_key = env("ELEVENLABS_API_KEY", "").strip()
    if elevenlabs_key.startswith("your-"):  # the .env.example placeholder
        elevenlabs_key = ""
    return Settings(
        api_key=env("OPENAI_API_KEY", "").strip(),
        base_url=env("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/"),
        chat_model=chat_model,
        judge_model=env("OPENAI_JUDGE_MODEL", chat_model),
        gen_model=env("OPENAI_GEN_MODEL", chat_model),
        stt_model=env("OPENAI_STT_MODEL", "gpt-4o-mini-transcribe"),
        tts_model=env("OPENAI_TTS_MODEL", "gpt-4o-mini-tts"),
        host=env("VIP_HOST", "127.0.0.1"),
        port=int(env("VIP_PORT", "8000")),
        dataset_dir=Path(env("VIP_DATASET_DIR", r"D:\Avelios Dataset")),
        voice_provider=env("VIP_VOICE", "elevenlabs" if elevenlabs_key else "openai").strip().lower(),
        elevenlabs_key=elevenlabs_key,
        elevenlabs_stt_model=env("ELEVENLABS_STT_MODEL", "scribe_v1"),
        elevenlabs_tts_model=env("ELEVENLABS_MODEL", "eleven_v4_turbo"),
    )


# Approximate list prices in USD. Prices change: check
# https://openai.com/api/pricing and edit these before trusting the numbers.
CHAT_PRICES_PER_1M = {  # model: (input, output)
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1-nano": (0.10, 0.40),
    "gpt-4.1": (2.00, 8.00),
}
TTS_PRICE_PER_MIN = {"gpt-4o-mini-tts": 0.015, "tts-1": 0.015}
STT_PRICE_PER_MIN = {"gpt-4o-mini-transcribe": 0.003, "gpt-4o-transcribe": 0.006, "whisper-1": 0.006}


def chat_cost(model: str, usage: dict | None) -> float:
    if not usage:
        return 0.0
    price_in, price_out = CHAT_PRICES_PER_1M.get(model, (0.0, 0.0))
    return (usage.get("prompt_tokens", 0) * price_in + usage.get("completion_tokens", 0) * price_out) / 1e6


def tts_cost(model: str, text: str) -> float:
    minutes = len(text) / 900  # ~15 spoken characters per second
    return minutes * TTS_PRICE_PER_MIN.get(model, 0.0)


# ElevenLabs bills in credits. Text-to-speech: 1 credit per character, half for the turbo/flash/conversational
# models. USD per credit is approximate (Starter plan: $6 for ~30k credits); set ELEVENLABS_USD_PER_CREDIT to
# match your plan. Speech-to-text (Scribe) is billed by audio length and not estimated here.
def elevenlabs_tts_credits(model: str, text: str) -> float:
    return len(text) * (0.5 if re.search(r"turbo|flash|conversational", model) else 1.0)


def elevenlabs_tts_cost(model: str, text: str) -> float:
    return elevenlabs_tts_credits(model, text) * float(os.environ.get("ELEVENLABS_USD_PER_CREDIT", "0.0002"))


def stt_cost(model: str, transcript: str) -> float:
    minutes = len(transcript.split()) / 150  # ~150 spoken words per minute
    return minutes * STT_PRICE_PER_MIN.get(model, 0.0)
