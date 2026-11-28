"""Minimal OpenAI REST client using only the standard library.

No SDK on purpose: the project runs with plain Python (no pip install), and
the three calls we need are small: chat with a JSON schema, transcription,
and speech.
"""
from __future__ import annotations

import http.client
import json
import re
import time
import urllib.error
import urllib.request
import uuid

# Timeouts, resets and cut-off answers; turned into OpenAIError so callers' fallbacks run.
NETWORK_ERRORS = (TimeoutError, ConnectionError, http.client.HTTPException, OSError)


class OpenAIError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class OpenAIClient:
    def __init__(self, api_key: str, base_url: str = "https://api.openai.com/v1", timeout: float = 60, retries: int = 2):
        if not api_key:
            raise OpenAIError("OPENAI_API_KEY is not set. Put it in .env (see .env.example).")
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.retries = retries

    # -- transport -------------------------------------------------------
    def _post(self, path: str, body: bytes, content_type: str) -> bytes:
        for attempt in range(self.retries + 1):
            response = self._open(path, body, content_type)
            try:
                with response:
                    return response.read()
            except NETWORK_ERRORS as err:  # the connection broke while the answer was arriving
                if attempt < self.retries:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                raise OpenAIError(f"The connection to OpenAI broke off: {err or type(err).__name__}") from None
        raise OpenAIError("unreachable")

    def _open(self, path: str, body: bytes, content_type: str):
        """Send the request (retrying before any data arrives) and return the open response."""
        url = f"{self.base_url}/{path.lstrip('/')}"
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": content_type}
        for attempt in range(self.retries + 1):
            request = urllib.request.Request(url, data=body, headers=headers, method="POST")
            try:
                return urllib.request.urlopen(request, timeout=self.timeout)
            except urllib.error.HTTPError as err:
                detail = err.read().decode("utf-8", "replace")
                try:
                    detail = json.loads(detail)["error"]["message"]
                except (ValueError, KeyError, TypeError):
                    pass
                if err.code in (429, 500, 502, 503) and attempt < self.retries:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                raise OpenAIError(f"OpenAI API error {err.code}: {detail}", err.code) from None
            except (urllib.error.URLError, *NETWORK_ERRORS) as err:  # no connection, timeout, reset
                if attempt < self.retries:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                reason = getattr(err, "reason", None) or err or type(err).__name__
                raise OpenAIError(f"Could not reach the OpenAI API: {reason}") from None
        raise OpenAIError("unreachable")

    def _post_json(self, path: str, payload: dict) -> bytes:
        return self._post(path, json.dumps(payload).encode("utf-8"), "application/json")

    # -- endpoints -------------------------------------------------------
    def chat_json(self, model: str, messages: list[dict], schema_name: str, schema: dict,
                  temperature: float = 0.7) -> tuple[dict, dict]:
        """Chat completion constrained to a JSON schema. Returns (parsed JSON, usage)."""
        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": schema_name, "strict": True, "schema": schema},
            },
        }
        try:
            data = json.loads(self._post_json("chat/completions", payload))
            message = data["choices"][0]["message"]
        except (ValueError, KeyError, IndexError, TypeError) as err:
            raise OpenAIError(f"OpenAI sent an unexpected answer: {err}") from None
        if message.get("refusal"):
            raise OpenAIError(f"Model refused: {message['refusal']}")
        try:
            parsed = json.loads(message["content"])
        except (TypeError, ValueError) as err:
            raise OpenAIError(f"Model did not return valid JSON: {message.get('content')!r}") from err
        return parsed, data.get("usage", {})

    def chat_json_stream(self, model: str, messages: list[dict], schema_name: str, schema: dict,
                         temperature: float = 0.7, on_text=None) -> tuple[dict, dict]:
        """Like chat_json, but streamed: on_text(text_so_far) is called as the JSON is written."""
        payload = {
            "model": model, "messages": messages, "temperature": temperature,
            "stream": True, "stream_options": {"include_usage": True},
            "response_format": {"type": "json_schema",
                                "json_schema": {"name": schema_name, "strict": True, "schema": schema}},
        }
        text, usage = "", {}
        try:
            with self._open("chat/completions", json.dumps(payload).encode("utf-8"), "application/json") as response:
                for raw in response:
                    line = raw.decode("utf-8", "replace").strip()
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    chunk = json.loads(data)
                    usage = chunk.get("usage") or usage
                    for choice in chunk.get("choices", []):
                        delta = choice.get("delta") or {}
                        if delta.get("refusal"):
                            raise OpenAIError(f"Model refused: {delta['refusal']}")
                        if delta.get("content"):
                            text += delta["content"]
                            if on_text:
                                on_text(text)
        except NETWORK_ERRORS as err:
            raise OpenAIError(f"The connection to OpenAI broke off mid-answer: {err or type(err).__name__}") from None
        except (ValueError, AttributeError) as err:
            raise OpenAIError(f"OpenAI sent a garbled stream: {err}") from None
        try:
            return json.loads(text), usage
        except ValueError as err:
            raise OpenAIError(f"Model did not return valid JSON: {text[:200]!r}") from err

    def transcribe(self, audio: bytes, filename: str, model: str, prompt: str | None = None,
                   language: str = "en") -> str:
        fields = {"model": model, "response_format": "json", "language": language}
        if prompt:
            fields["prompt"] = prompt
        # Only safe characters: a name with quotes or line breaks could inject extra form fields.
        filename = re.sub(r"[^A-Za-z0-9._-]", "", filename)[:40] or "speech.webm"
        boundary = f"----vip{uuid.uuid4().hex}"
        parts = []
        for name, value in fields.items():
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            f"Content-Type: application/octet-stream\r\n\r\n".encode() + audio + b"\r\n"
        )
        parts.append(f"--{boundary}--\r\n".encode())
        raw = self._post("audio/transcriptions", b"".join(parts), f"multipart/form-data; boundary={boundary}")
        try:
            return str(json.loads(raw).get("text", "")).strip()
        except (ValueError, AttributeError) as err:
            raise OpenAIError(f"OpenAI sent an unexpected transcription: {err}") from None

    def speech(self, text: str, model: str, voice: str, instructions: str | None = None,
               response_format: str = "mp3") -> bytes:
        payload = {"model": model, "voice": voice, "input": text, "response_format": response_format}
        if instructions:
            payload["instructions"] = instructions
        return self._post_json("audio/speech", payload)
