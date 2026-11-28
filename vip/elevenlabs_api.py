"""Minimal ElevenLabs REST client: speech-to-text (Scribe) and text-to-speech.

Reuses OpenAIClient's standard-library transport (pooled connections, retries); only the address and the
auth header differ. Errors are raised as OpenAIError, so the server's existing error handling applies.
"""
from __future__ import annotations

import json
import re
import uuid

from .openai_api import OpenAIClient, OpenAIError


class ElevenLabsClient(OpenAIClient):
    service = "ElevenLabs"

    def __init__(self, api_key: str, base_url: str = "https://api.elevenlabs.io/v1", timeout: float = 60,
                 retries: int = 2):
        if not api_key:
            raise OpenAIError("ELEVENLABS_API_KEY is not set. Put it in .env (see .env.example).")
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.retries = retries

    def _headers(self, content_type: str) -> dict:
        return {"xi-api-key": self.api_key, "Content-Type": content_type}

    def transcribe(self, audio: bytes, filename: str, model: str, language: str = "en") -> str:
        fields = {"model_id": model, "language_code": language, "tag_audio_events": "false"}
        filename = re.sub(r"[^A-Za-z0-9._-]", "", filename)[:40] or "speech.webm"  # no injected form fields
        boundary = f"----vip{uuid.uuid4().hex}"
        parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
                 for k, v in fields.items()]
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
                     f"Content-Type: application/octet-stream\r\n\r\n".encode() + audio + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        raw = self._post("speech-to-text", b"".join(parts), f"multipart/form-data; boundary={boundary}")
        try:
            return str(json.loads(raw).get("text", "")).strip()
        except (ValueError, AttributeError) as err:
            raise OpenAIError(f"ElevenLabs sent an unexpected transcription: {err}") from None

    def speech(self, text: str, model: str, voice_id: str, output_format: str = "mp3_44100_128") -> bytes:
        voice_id = re.sub(r"[^A-Za-z0-9]", "", voice_id)  # it goes into the URL path
        payload = {"text": text, "model_id": model}
        return self._post(f"text-to-speech/{voice_id}?output_format={output_format}",
                          json.dumps(payload).encode(), "application/json")
