"""Parsing the Fareez / PriMock style 'D: ... / P: ...' transcripts."""
from __future__ import annotations

import re
from pathlib import Path

_SPEAKER = re.compile(r"^\s*([DP])\s*[:;]\s*(.*)$")


def parse_transcript(text: str) -> list[tuple[str, str]]:
    """Return [(speaker, text)] with speaker 'D' or 'P'; consecutive lines merge."""
    turns: list[list[str]] = []
    for line in text.splitlines():
        match = _SPEAKER.match(line)
        if match:
            speaker, words = match.groups()
            if turns and turns[-1][0] == speaker:
                turns[-1][1] += " " + words.strip()
            else:
                turns.append([speaker, words.strip()])
        elif line.strip() and turns:
            turns[-1][1] += " " + line.strip()
    return [(s, re.sub(r"\s+", " ", t).strip()) for s, t in turns if t.strip()]


def question_answer_pairs(turns: list[tuple[str, str]]) -> list[dict]:
    """Each doctor turn paired with the patient's next answer."""
    pairs = []
    for i, (speaker, text) in enumerate(turns):
        if speaker == "D" and i + 1 < len(turns) and turns[i + 1][0] == "P":
            pairs.append({"question": text, "answer": turns[i + 1][1]})
    return pairs


def load_pairs(path: Path) -> list[dict]:
    return question_answer_pairs(parse_transcript(Path(path).read_text(encoding="utf-8", errors="replace")))


def fareez_dir(settings) -> Path:
    """The Fareez transcripts: data/fareez/transcripts (scripts/fetch_transcripts.py) if present,
    otherwise the folder under VIP_DATASET_DIR."""
    from .config import ROOT
    local = ROOT / "data" / "fareez" / "transcripts"
    return local if local.is_dir() else Path(settings.dataset_dir) / "Fareez OSCE" / "Clean Transcripts"
