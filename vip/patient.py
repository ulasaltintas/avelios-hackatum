"""The patient: a conversation session plus a 'brain' that writes the replies.

OpenAIBrain  - the real patient (LLM grounded in the case file).
MockBrain    - offline stand-in used when no API key is set, so the app, the
               UI and the tests run without spending anything. It only matches
               keywords to case facts; it is not meant to be convincing.
"""
from __future__ import annotations

import random
import re
import threading
import time
import uuid

from .config import Settings, chat_cost
from .jargon import find_jargon
from .openai_api import OpenAIClient
from .prompts import (DENIAL, EMOTIONS, GOODBYE_NOTE, SOUND_EVERY, SOUND_TRIGGERS, TURN_SCHEMA, allowed_sounds,
                      build_system_prompt, main_sound, memory_note, today_note)


# Questions only the doctor asks. If the model slips into the doctor's role, these sentences are removed.
DOCTOR_QUESTIONS = re.compile(
    r"what (brings|brought) you( in| here)?|how (can|may) i help( you)?|what can i do for you|"
    r"what seems to be the (problem|trouble|matter)|what('s| is) (the problem|wrong with you|troubling you)|"
    r"how are you feeling today|what are your symptoms|tell me (more )?about your (symptoms|problem)",
    re.IGNORECASE)
_SENTENCES = re.compile(r"[^.!?]+(?:[.!?]+|$)")


def drop_doctor_questions(reply: str) -> str:
    """Remove sentences in which the patient asks the doctor's questions ("So, what brings you in?")."""
    if not DOCTOR_QUESTIONS.search(reply):
        return reply
    kept = [s.strip() for s in _SENTENCES.findall(reply) if s.strip() and not DOCTOR_QUESTIONS.search(s)]
    return " ".join(kept)


_FILLER = set("""i i'm im i've ive me my a an the and or but so to of in on at it it's its is was be been have has
had do does did not no yes yeah just really bit about that this there they for with when what like um uh well
maybe any know actually you your oh""".split())


def _content_words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9']+", text.lower().replace("’", "'")) if w not in _FILLER and len(w) > 2}


def facts_restated(reply: str, facts: list[dict]) -> list[str]:
    """Facts whose own wording the reply clearly repeats. Backs up the model's tagging, which it often forgets."""
    words = _content_words(reply)
    found = []
    for fact in facts:
        key = _content_words(fact["lay"])
        if (len(key) >= 3 and len(key & words) >= 0.6 * len(key)) or (len(key) == 2 and key <= words):
            found.append(fact["id"])
    return found


_REPEAT_LEADS = ["Like I said, ", "As I said, ", "Yeah, like I said, "]


def mark_repeat(reply: str, earlier: list[str]) -> str:
    """A word-for-word repeat of an earlier answer sounds robotic; people say "like I said" instead."""
    norm = lambda s: " ".join(re.findall(r"[a-z0-9']+", s.lower().replace("’", "'")))  # noqa: E731
    if len(reply.split()) < 7 or norm(reply) not in {norm(t) for t in earlier}:
        return reply
    lead = _REPEAT_LEADS[len(earlier) % len(_REPEAT_LEADS)]
    keep_capital = reply.startswith(("I ", "I'", "I’"))
    return lead + (reply if keep_capital else reply[0].lower() + reply[1:])


# The doctor closing the consultation. A message ending in "?" is never a goodbye ("Before you go, any
# questions?"). Decided in code, so the consultation always really ends, whatever the model writes.
_CLOSING = re.compile(
    r"\b(good ?bye|bye(-bye)?|see you|take care|get well soon|feel better soon|"
    r"have a (good|nice|great|lovely) (day|one|evening|weekend)|you('re| are) free to go|you can go( home| now)?|"
    r"that'?s (all|everything) for today|we'?re (all )?done( for today| here)?)\b",
    re.IGNORECASE)
# Upper bound on one patient turn (JSON: emotion, delivery, reply, ids). Replies are normally ~60-150
# tokens; this only stops a runaway reply from making the student wait.
MAX_TURN_TOKENS = 400

# Sounds before a reply (coughs, groans...): which ones a case may make, when the doctor's question triggers
# one, and which one repeats are set in vip/prompts.py (SOUND_TRIGGERS, REPEATING_SOUNDS, SOUND_EVERY).
_TRIGGERS = {sound: re.compile(pattern, re.IGNORECASE) for sound, pattern in SOUND_TRIGGERS.items()}


# Words after a goodbye that show the doctor isn't finished ("See you next week, but first let me...").
_MORE = re.compile(r"\b(but|before (you|we|i)|one more|another thing|also|first|wait|actually|hang on|hold on|"
                   r"quick(ly)?|let me|let's|i('d| would) (like|want) to|i want to|can you|could you|and then|then)\b",
                   re.IGNORECASE)


def is_goodbye(text: str) -> bool:
    """Did the doctor close the consultation? The goodbye must come at the END of the message (its last two
    sentences) with nothing after it that continues the consultation, and the message is not a question."""
    text = text.strip()
    if not text or text.endswith("?"):
        return False
    sentences = [s for s in re.split(r"(?<=[.!])\s+", text) if s.strip()]
    tail = " ".join(sentences[-2:])
    match = None
    for match in _CLOSING.finditer(tail):
        pass  # the last goodbye phrase in the closing sentences
    if match is None:
        return False
    return not _MORE.search(tail[match.end():])


class ConsultationEnded(Exception):
    """A question arrived after the consultation was closed."""


class PatientSession:
    def __init__(self, case: dict, persona: dict, brain, difficulty: str = "realistic"):
        self.id = uuid.uuid4().hex
        self.case = case
        self.persona = persona
        self.brain = brain
        self.difficulty = difficulty
        # Each consultation gets its own small circumstances, so the same patient never sounds the same twice.
        self.system_prompt = f"{build_system_prompt(case, persona, difficulty)}\n\n{today_note(random.Random())}"
        self.sounds = allowed_sounds(case, persona)  # e.g. a cough only if this case has a cough
        self.main_sound = main_sound(case)           # repeats every few replies, e.g. "coughs"; or ""
        self.closing = False            # this turn answers the doctor's goodbye
        self.ended = False              # the consultation is over: no more questions
        self.history: list[dict] = []   # {"role": "doctor"|"patient", "text", "emotion"?}
        self.revealed: list[str] = []   # fact ids in the order they came out
        self.details: list[str] = []    # invented non-medical details
        self.cost_usd = 0.0
        self.created = time.time()
        self.lock = threading.RLock()

    @property
    def fact_ids(self) -> set[str]:
        return {f["id"] for f in self.case["facts"]}

    def usable_sound(self, sound, question: str = "", reply: str = "") -> str:
        """The sound to make before this reply, or "". sound is the model's pick; reply is (the start of) the
        answer. The model rarely picks one, so code adds them:
        1. the doctor asks about a symptom the patient has: its sound ("Do you have a cough?" -> coughs),
           unless the patient answers no;
        2. the main complaint's sound (main_sound) comes back at least once every SOUND_EVERY replies;
        3. otherwise the model's pick, if this case allows it and the last reply had no sound."""
        sound = str(sound or "").strip().lower()
        if sound not in self.sounds:
            sound = ""
        replies = [t for t in self.history if t["role"] == "patient"]
        denies = bool(DENIAL.search(reply))  # "No, no chest pain." - but "No, it's a dry cough." is not a denial
        order = [self.main_sound] + [s for s in _TRIGGERS if s != self.main_sound] if self.main_sound else _TRIGGERS
        for candidate in order:
            if candidate in self.sounds and _TRIGGERS[candidate].search(question):
                if candidate == self.main_sound or not denies:  # the main complaint can't be denied
                    return candidate  # even right after another sound: the doctor asked about it
        if self.main_sound and not sound and len(replies) >= SOUND_EVERY - 1:
            if self.main_sound not in [t.get("sound") for t in replies[-(SOUND_EVERY - 1):]]:
                return self.main_sound
        if sound and replies and replies[-1].get("sound"):
            return ""
        return sound

    def start(self) -> dict:
        """The doctor opens the consultation: the patient waits silently until spoken to.
        Returns only the patient's starting mood (for the avatar)."""
        return {"emotion": self.persona.get("default_emotion", "neutral")}

    def ask(self, question: str, on_text=None) -> dict:
        """on_text(json_so_far) is called while the reply is written, if the brain can stream.

        One question at a time per session: a second one waits until the first is answered.
        """
        with self.lock:
            return self._ask(question, on_text)

    def _ask(self, question: str, on_text=None) -> dict:
        question = question.strip()
        if self.ended:
            raise ConsultationEnded("This consultation has ended; start a new patient.")
        self.closing = is_goodbye(question)
        asked_at = round(time.time() - self.created, 2)  # seconds into the consultation (for feedback/)
        started = time.perf_counter()
        if on_text and hasattr(self.brain, "respond_stream"):
            result, usage, model = self.brain.respond_stream(self, question, on_text)
        else:
            result, usage, model = self.brain.respond(self, question)
        llm_ms = round((time.perf_counter() - started) * 1000)

        raw_reply = str(result.get("reply", "")).strip()
        reply = drop_doctor_questions(raw_reply) or (
            "Sorry... what would you like to know?" if raw_reply else "Sorry, could you say that again?")
        reply = mark_repeat(reply, [t["text"] for t in self.history if t["role"] == "patient"])
        emotion = result.get("emotion") if result.get("emotion") in EMOTIONS else "neutral"
        sound = "" if self.closing else self.usable_sound(result.get("sound"), question, reply)
        tagged = [i for i in result.get("revealed_fact_ids", []) if i in self.fact_ids]
        ids = list(dict.fromkeys(tagged + facts_restated(reply, self.case["facts"])))
        newly = [i for i in dict.fromkeys(ids) if i not in self.revealed]
        self.revealed += newly
        added = [d for d in dict.fromkeys(result.get("new_details", [])) if d and d not in self.details]
        self.details += added

        self.history.append({"role": "doctor", "text": question, "at": asked_at})
        self.history.append({"role": "patient", "text": reply, "emotion": emotion, "revealed": newly, "sound": sound,
                             "at": round(time.time() - self.created, 2)})
        cost = chat_cost(model, usage)
        self.cost_usd += cost
        return {
            "reply": reply, "emotion": emotion, "revealed_fact_ids": ids, "newly_revealed": newly,
            "details_added": added, "ending": self._finish_if_closing(bool(result.get("ending"))),
            "role_slip_removed": reply != raw_reply and bool(DOCTOR_QUESTIONS.search(raw_reply)),
            "delivery": str(result.get("delivery", "")).strip()[:200], "sound": sound,
            "jargon": find_jargon(reply), "llm_ms": llm_ms, "usage": usage, "cost_usd": cost,
        }

    def _finish_if_closing(self, model_says_ending: bool) -> bool:
        """The consultation ends only when the DOCTOR closes it (is_goodbye). The model's own "ending" is
        ignored: a patient who says goodbye early must not cut the doctor off."""
        ending = self.closing
        self.ended = self.ended or ending
        self.closing = False
        return ending

    def undo(self, answer: dict) -> None:
        """Take back a turn the student never heard (its delivery failed), keeping its cost."""
        with self.lock:
            if answer.get("ending"):
                self.ended = False  # the goodbye was never heard: the consultation goes on
            if (len(self.history) >= 2 and self.history[-1]["role"] == "patient"
                    and self.history[-1]["text"] == answer["reply"]):
                del self.history[-2:]
                self.revealed = [i for i in self.revealed if i not in answer["newly_revealed"]]
                self.details = [d for d in self.details if d not in answer.get("details_added", [])]

    def mark_interrupted(self, heard: str) -> None:
        """The doctor cut the patient's last reply off: keep only what they heard, ending in a dash.

        Facts that were never heard do not count as revealed, and the patient knows it was cut off
        (the dash), so it can pick the point up again later without repeating itself.
        """
        with self.lock:
            last = self.history[-1] if len(self.history) >= 2 else None
            if not last or last["role"] != "patient" or last.get("interrupted"):
                return
            heard = " ".join(heard.split())
            if heard and " ".join(last["text"].split()).startswith(heard) and len(heard) >= len(last["text"]) - 1:
                return  # everything was heard after all
            last["interrupted"] = True
            if heard:
                last["text"] = f"{heard} —"
            else:
                last["text"] = "—"
                self.revealed = [i for i in self.revealed if i not in last.get("revealed", [])]

    def snapshot(self) -> tuple[list[dict], list[str]]:
        """A consistent copy of the conversation and revealed facts (for scoring at the end)."""
        with self.lock:
            return [dict(t) for t in self.history], list(self.revealed)


class OpenAIBrain:
    def __init__(self, client: OpenAIClient, model: str, temperature: float = 0.9):
        self.client = client
        self.model = model
        self.temperature = temperature

    def messages(self, session: PatientSession, question: str) -> list[dict]:
        messages = [{"role": "system", "content": session.system_prompt}]
        for turn in session.history:
            role = "user" if turn["role"] == "doctor" else "assistant"
            messages.append({"role": role, "content": turn["text"]})
        messages.append({"role": "system", "content": memory_note(session.case, session.revealed, session.details)})
        if session.closing:
            messages.append({"role": "system", "content": GOODBYE_NOTE})
        messages.append({"role": "user", "content": question})
        return messages

    def respond(self, session: PatientSession, question: str):
        result, usage = self.client.chat_json(
            self.model, self.messages(session, question), "patient_turn", TURN_SCHEMA, self.temperature,
            max_tokens=MAX_TURN_TOKENS)
        return result, usage, self.model

    def respond_stream(self, session: PatientSession, question: str, on_text):
        result, usage = self.client.chat_json_stream(
            self.model, self.messages(session, question), "patient_turn", TURN_SCHEMA, self.temperature, on_text,
            max_tokens=MAX_TURN_TOKENS)
        return result, usage, self.model


# ---------------------------------------------------------------- mock --
_STOP = set("""a an and are as at be been but by can could did do does doing for from had has have having
he her here hers him his how i if in into is it its just like me my no not of on or our please so some
tell than that the their them then there these they this those to up us was we were what which who
why will with would you your yours ok okay any anything else about well right also really""".split())
_YES_NO = re.compile(r"^(do|does|did|have|has|had|are|is|was|were|any|can|could|would|ever)\b")
_OPENING = re.compile(r"what (brings|brought)|how can i help|what can i do|what seems|why (are|have) you|reason for")
_GREETING = re.compile(r"^(hi|hello|hey|good (morning|afternoon|evening)|nice to meet|my name is)\b")
_GOODBYE = re.compile(r"\b(goodbye|good bye|bye|take care|you can go|you're free to go|see you|that's all for today|"
                      r"that is all for today|have a (good|nice|great) (day|one|evening)|get well soon)\b")
_MOCK_STYLE = {
    "anxious": {"suffixes": ["Is that bad?", "Should I be worried about that?"]},
    "downplayer": {"prefixes": ["Eh, ", "It's probably nothing, but "]},
    "chatty": {"suffixes": ["Sorry, I'm rambling.", "Anyway, that's what you asked, right?"]},
}


def _stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if len(word) > 4 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


def _tokens(text: str) -> set[str]:
    return {_stem(w) for w in re.findall(r"[a-z]+", text.lower()) if w not in _STOP and len(w) > 2}


class MockBrain:
    model = "mock"

    def respond(self, session: PatientSession, question: str):
        q = question.lower().strip()
        case, patient = session.case, session.case["patient"]
        fact, text = None, None
        if _GOODBYE.search(q):
            result = {"reply": "Okay. Thank you, doctor. Goodbye!", "emotion": "relieved",
                      "revealed_fact_ids": [], "new_details": [], "ending": True}
            return result, {}, self.model
        if _OPENING.search(q):
            fact = next((f for f in case["facts"] if f["category"] == "presenting complaint"), None)
        elif _GREETING.match(q) and len(q.split()) <= 6:
            text = "Hi, doctor."
        elif re.search(r"how old|your age", q):
            age = patient.get("age_text") or patient["age"]
            text = f"{age}." if str(case.get("speaker", "patient")).lower() != "patient" else f"I'm {age}."
        elif re.search(r"your name", q):
            text = f"I'm {patient['name']}."
        elif re.search(r"anything else|any other questions|anything you want", q):
            text = "No, I think that's everything."
        else:
            words = _tokens(q)
            best, best_score = None, 0.0
            for f in case["facts"]:
                score = 2.0 * len(words & {_stem(k.lower()) for k in f.get("keywords", [])})
                score += 1.0 * len(words & _tokens(f["clinical"])) + 0.5 * len(words & _tokens(f["lay"]))
                if score > best_score:
                    best, best_score = f, score
            if best_score >= 1.5:
                fact = best
        if fact:
            text = fact["lay"]
        elif text is None:
            text = "No, not that I know of." if _YES_NO.match(q) or " any " in f" {q} " else \
                "Sorry, I'm not sure what you mean."
        text = self._flavour(session, text)
        result = {
            "reply": text, "emotion": session.persona.get("default_emotion", "neutral"),
            "revealed_fact_ids": [fact["id"]] if fact else [], "new_details": [], "ending": False,
        }
        return result, {}, self.model

    @staticmethod
    def _flavour(session: PatientSession, text: str) -> str:
        style = session.persona.get("mock_style") or _MOCK_STYLE.get(session.persona["persona_id"], {})
        n = sum(1 for t in session.history if t["role"] == "doctor")
        if n % 2 == 1:
            return text
        if style.get("prefixes"):
            prefix = style["prefixes"][(n // 2) % len(style["prefixes"])]
            text = prefix + text[0].lower() + text[1:]
        if style.get("suffixes"):
            text = f"{text} {style['suffixes'][(n // 2) % len(style['suffixes'])]}"
        return text


def make_brain(settings: Settings):
    if settings.mock:
        return MockBrain()
    return OpenAIBrain(OpenAIClient(settings.api_key, settings.base_url), settings.chat_model)
