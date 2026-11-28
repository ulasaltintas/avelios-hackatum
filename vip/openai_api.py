"""Minimal OpenAI REST client using only the standard library.

No SDK on purpose: the project runs with plain Python (no pip install), and
the three calls we need are small: chat with a JSON schema, transcription,
and speech.
"""
from __future__ import annotations

import http.client
import json
import re
import threading
import time
import uuid
from urllib.parse import urlsplit

# Timeouts, resets and cut-off answers; turned into OpenAIError so callers' fallbacks run.
NETWORK_ERRORS = (TimeoutError, ConnectionError, http.client.HTTPException, OSError)

# Reused connections: opening a new encrypted connection to OpenAI costs ~0.1-0.3 s per request, which
# adds up on every turn (patient reply + voice). Idle connections wait here, shared by all clients.
_POOL: dict[tuple, list] = {}
_POOL_LOCK = threading.Lock()
_POOL_MAX = 6


def _acquire(key: tuple, timeout: float):
    """An idle connection to this host (reused=True), or a new one."""
    with _POOL_LOCK:
        idle = _POOL.get(key, [])
        conn = idle.pop() if idle else None
    if conn is not None:
        if conn.sock is not None:
            conn.sock.settimeout(timeout)
        conn.timeout = timeout
        return conn, True
    scheme, host, port = key
    cls = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
    return cls(host, port, timeout=timeout), False


def _release(key: tuple, conn) -> None:
    with _POOL_LOCK:
        idle = _POOL.setdefault(key, [])
        if len(idle) < _POOL_MAX:
            idle.append(conn)
            return
    conn.close()


class _Response:
    """An answer being read; its connection goes back to the pool once the answer is fully read."""

    def __init__(self, key: tuple, conn, resp):
        self.key, self.conn, self.resp = key, conn, resp

    def read(self) -> bytes:
        return self.resp.read()

    def __iter__(self):
        while True:
            line = self.resp.readline()
            if not line:
                return
            yield line

    def __enter__(self):
        return self

    def __exit__(self, exc_type, *_):
        reusable = exc_type is None and not self.resp.will_close
        if reusable:
            try:
                self.resp.read()  # finish reading so the connection can carry the next request
            except NETWORK_ERRORS:
                reusable = False
        if reusable and self.resp.isclosed():
            _release(self.key, self.conn)
        else:
            self.conn.close()
        return False


class OpenAIError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class OpenAIClient:
    service = "OpenAI"  # name used in error messages (ElevenLabsClient reuses this transport)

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
                raise OpenAIError(f"The connection to {self.service} broke off: {err or type(err).__name__}") from None
        raise OpenAIError("unreachable")

    def _key(self) -> tuple[tuple, str]:
        parts = urlsplit(self.base_url)
        port = parts.port or (443 if parts.scheme == "https" else 80)
        return (parts.scheme, parts.hostname, port), parts.path.rstrip("/")

    def warm(self, connections: int = 2) -> None:
        """Open connections ahead of time (no request, no cost) so the first turn doesn't wait for them."""
        key, _ = self._key()
        for _ in range(connections):
            conn, reused = _acquire(key, self.timeout)
            try:
                if not reused:
                    conn.connect()
                _release(key, conn)
            except NETWORK_ERRORS:
                conn.close()

    def _headers(self, content_type: str) -> dict:
        return {"Authorization": f"Bearer {self.api_key}", "Content-Type": content_type}

    def _open(self, path: str, body: bytes, content_type: str) -> _Response:
        """Send the request (retrying before any data arrives) and return the open response."""
        key, base_path = self._key()
        target = f"{base_path}/{path.lstrip('/')}"
        headers = self._headers(content_type)
        attempt = 0
        while True:
            conn, reused = _acquire(key, self.timeout)
            try:
                conn.request("POST", target, body=body, headers=headers)
                resp = conn.getresponse()
            except NETWORK_ERRORS as err:  # no connection, timeout, reset
                conn.close()
                if reused:
                    continue  # an idle connection had gone stale: try again at once on a fresh one
                if attempt < self.retries:
                    attempt += 1
                    time.sleep(1.5 * attempt)
                    continue
                raise OpenAIError(f"Could not reach the {self.service} API: {err or type(err).__name__}") from None
            if resp.status >= 400:
                detail = ""
                try:
                    detail = resp.read().decode("utf-8", "replace")
                    detail = json.loads(detail)["error"]["message"]
                except (ValueError, KeyError, TypeError, *NETWORK_ERRORS):
                    pass  # keep the raw text (or nothing) as the detail
                conn.close()
                if resp.status in (429, 500, 502, 503) and attempt < self.retries:
                    attempt += 1
                    time.sleep(1.5 * attempt)
                    continue
                raise OpenAIError(f"{self.service} API error {resp.status}: {detail}", resp.status) from None
            return _Response(key, conn, resp)

    def _post_json(self, path: str, payload: dict) -> bytes:
        return self._post(path, json.dumps(payload).encode("utf-8"), "application/json")

    # -- endpoints -------------------------------------------------------
    def chat_json(self, model: str, messages: list[dict], schema_name: str, schema: dict,
                  temperature: float = 0.7, max_tokens: int | None = None) -> tuple[dict, dict]:
        """Chat completion constrained to a JSON schema. Returns (parsed JSON, usage)."""
        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            **({"max_completion_tokens": max_tokens} if max_tokens else {}),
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
                         temperature: float = 0.7, on_text=None, max_tokens: int | None = None) -> tuple[dict, dict]:
        """Like chat_json, but streamed: on_text(text_so_far) is called as the JSON is written."""
        payload = {
            "model": model, "messages": messages, "temperature": temperature,
            **({"max_completion_tokens": max_tokens} if max_tokens else {}),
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
