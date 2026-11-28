"""Reading a patient reply while it is still being written, to start the voice early."""
from __future__ import annotations

import json
import re

# A sentence ends at a single "." (not "..." - a pause, not an ending), or at "!" / "?", followed by a
# space and a capital letter. So "Um... I think" and "It started... I guess" are not split.
_BOUNDARY = re.compile(r"(?:[!?]+|(?<!\.)\.(?!\.))[\"')\]]?(?=\s+[\"'(]?[A-Z])")
_ABBREVIATIONS = {"dr", "mr", "mrs", "ms", "st", "prof", "vs", "etc", "eg", "ie", "approx"}
MIN_FIRST_SENTENCE = 8  # characters; avoids sending "Oh." on its own


def partial_field(text: str, name: str) -> tuple[str | None, bool]:
    """Value of a string field in half-written JSON. Returns (value so far or None, finished?).

    If the text so far cannot be decoded cleanly, returns (None, False) rather than raw escapes,
    so nothing garbled is ever sent to the voice.
    """
    match = re.search(rf'"{name}"\s*:\s*"((?:[^"\\]|\\.)*)("?)', text)
    if not match:
        return None, False
    raw, finished = match.group(1), match.group(2) == '"'
    if not finished:
        raw = re.sub(r"\\u[0-9a-fA-F]{0,3}$", "", raw)  # a \u escape cut in half
        if (len(raw) - len(raw.rstrip("\\"))) % 2 == 1:  # an odd trailing backslash starts an escape
            raw = raw[:-1]
    try:
        return json.loads(f'"{raw}"'), finished
    except ValueError:
        return None, False


def first_sentence(reply: str) -> str | None:
    """The first sentence (without leading spaces), once something follows it; None if no break yet."""
    reply = reply.lstrip()
    for match in _BOUNDARY.finditer(reply):
        words = re.findall(r"[A-Za-z.]+", reply[: match.start() + 1])
        last_word = words[-1].strip(".").replace(".", "").lower() if words else ""
        if last_word in _ABBREVIATIONS or len(last_word) == 1 and last_word.isalpha() and reply[match.start()] == ".":
            continue  # "Dr. Smith", "e.g. this", an initial like "J. Smith"
        if match.end() >= MIN_FIRST_SENTENCE:
            return reply[: match.end()]
    return None
