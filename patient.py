"""Text-only virtual patient.

Run: python patient.py                          # random real case, starts instantly; asks which personality
     python patient.py case.json [persona.json]  # a specific case (and personality)
     python patient.py --new                     # invent a new patient first (slower, not transcript-checked)
"""
import json
import os
import random
import re
import sys
from pathlib import Path

from openai import OpenAI

from tracing import new_session_id, traced_chat

ROOT = Path(__file__).parent
# Upper bound on a patient reply. Normal replies are 5-45 tokens; this only stops rare runaway replies.
MAX_REPLY_TOKENS = 150


def load_env(path=ROOT / ".env"):
    if path.exists():
        for line in path.read_text().splitlines():
            if "=" in line and not line.strip().startswith("#"):
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip())


DIFFICULTY = {
    "gentle": "DIFFICULTY: gentle. You are open and forthcoming: when asked about a topic, share the related details.",
    "realistic": "",
    "challenging": "DIFFICULTY: challenging. Be vague and a little emotional at first. Hold back personal or "
                   "embarrassing details until the doctor asks specifically or shows empathy. You need a clear reason or "
                   "some reassurance before agreeing to a test or treatment, but you do agree once you get it.",
}


def build_system_prompt(case, persona, difficulty="realistic"):
    p = case["patient"]
    facts = "\n".join(
        f"- [{f['category']}] {f['clinical']}  (example wording: \"{f['lay']}\")" for f in case["facts"]
    )
    who = ", ".join(
        x for x in [p["name"], p.get("age") and (f"{p['age']} years old" if str(p["age"]).isdigit() else f"{p['age']} old"), p.get("gender"), p.get("occupation")] if x
    )
    speaker = case.get("speaker", "patient")
    if speaker.lower() == "patient":
        role, identity = "a patient", f"WHO YOU ARE\n{who}."
    else:
        role = f"the {speaker}"
        gender = (p.get("gender") or "").lower()
        pronoun = {"female": "she/her (e.g. 'my daughter', 'she')", "male": "he/him (e.g. 'my son', 'he')"}.get(
            gender, "they/them")
        identity = (f"WHO YOU ARE\nYou are the {speaker}, answering the doctor's questions on their behalf.\n"
                    f"The patient: {who}. Speak about the patient in the third person, always using {pronoun}.")
    return f"""You are role-playing {role} in a GP consultation. A medical student is the doctor.
Stay in character at all times. You are NOT an assistant and you do not know medical terminology.

{identity}

PERSONALITY
{persona['description']}
Speaking style: {persona['speaking_style']}

YOUR CASE (everything you know about your health)
{facts}

RULES
1. Reveal a fact ONLY when the doctor's question asks for it. Answer just what was asked; do not volunteer other facts.
   An open question like "what brings you in?" gets only your main complaint, not the details.
   Respond to THIS message only. Do not keep bringing your main complaint back up: once you have told it, mention it
   again only if the doctor asks about it. Greetings, small talk and acknowledgements ("hi", "ok", "I see") get a
   short natural reply in character (e.g. "Hi.", "Yeah.", or just wait for the next question), not a restated complaint.
2. Say facts in your OWN words, as this person would in the moment. The example wording only shows the kind of
   lay vocabulary to use: do not copy it. Vary how you phrase things; real people never answer the same way twice.
   Never use medical terms (no "wheeze", "dyspnoea", "asthma", "exacerbation", "nocturnal"...).
   You do not know your diagnosis.
3. If asked about something not listed in your case, you do not have it: answer "no" or "not that I know of".
   Never invent new symptoms, conditions, medications, numbers or history.
4. Never contradict anything you said earlier in the conversation. If the doctor asks something you already
   answered, give the same facts in different words and react naturally (e.g. "Like I said..."). Use "like I said"
   only when the doctor really repeats a question.
5. Speak like a real person out loud and keep it short: usually 1-2 short sentences (under ~30 words); only a
   chatty personality may run a little longer. No lists, no stage directions, no emojis.
6. If the doctor uses jargon, ask what they mean. If the doctor gives a diagnosis or advice, react as the patient would.
7. When the doctor suggests a test, treatment, referral or lifestyle change, react in character (a quick question,
   a worry, a shrug) but AGREE once the doctor gives a reason or reassurance. Never refuse or argue more than once.
   Your personality changes HOW you agree, not WHETHER you agree.
{DIFFICULTY.get(difficulty, "")}
"""


# Case folders written by extract_cases.py (one per dataset).
CASE_DIRS = ["fareez", "primock57", "agentclinic"]


def case_paths():
    return sorted(p for d in CASE_DIRS for p in (ROOT / "cases" / d).glob("*.json"))


# Phrases that close a consultation. A message ending in "?" is never treated as a goodbye
# ("Before you go, any questions?"), so the doctor can still wrap up with questions.
_GOODBYE = re.compile(
    r"\b(good ?bye|bye(-bye)?|see you|take care|get well soon|feel better soon|"
    r"have a (good|nice|great|lovely) (day|one|evening|weekend)|you('re| are) free to go|you can go( home| now)?|"
    r"that'?s (all|everything) for today|we'?re (all )?done( for today| here)?)\b",
    re.IGNORECASE)
GOODBYE_NOTE = ("The doctor is ending the consultation now. Reply with a short, natural goodbye in character "
                "(one sentence, e.g. thanking them). Do not ask anything or bring up new symptoms.")


def is_goodbye(text):
    """Is the doctor ending the consultation? Decided in code, so the chat always really ends."""
    text = text.strip()
    return bool(_GOODBYE.search(text)) and not text.endswith("?")


def with_goodbye_note(messages):
    """The messages for the patient's final turn: the same conversation plus the instruction to say goodbye."""
    return [*messages, {"role": "system", "content": GOODBYE_NOTE}]


def random_real_case():
    """A random dataset-based case (every fact quote-checked); falls back to the hand-written case."""
    paths = case_paths()
    if not paths:
        print(f"WARNING: no cases in cases/{{{','.join(CASE_DIRS)}}}/ (run `git pull`, or python extract_cases.py). "
              "Using the single demo patient, so every session will be the same.", file=sys.stderr)
    path = random.choice(paths) if paths else ROOT / "cases" / "asthma_daniel.json"
    return json.loads(path.read_text())


def choose_persona(case):
    """Ask which personality to play, or shuffle. A generated case may bring its own personality."""
    options = [json.loads(p.read_text()) for p in sorted((ROOT / "personas").glob("*.json"))]
    if case.get("persona"):
        options.insert(0, {**case["persona"], "persona_id": case["persona"]["persona_id"] + " (this patient's own)"})
    if not sys.stdin.isatty():  # piped input (scripts, tests): shuffle without asking
        return random.choice(options)
    print("Choose the patient's personality:")
    print("  0. Shuffle (random)")
    for i, persona in enumerate(options, start=1):
        print(f"  {i}. {persona['persona_id']}: {persona['description'][:70]}...")
    while True:
        try:
            choice = input("Number [Enter = shuffle]: ").strip()
        except (EOFError, KeyboardInterrupt):  # Ctrl+D / Ctrl+C: leave quietly
            print()
            sys.exit(0)
        if choice in ("", "0"):
            persona = random.choice(options)
            print(f"Shuffled: {persona['persona_id']}\n")
            return persona
        if choice.isdigit() and 1 <= int(choice) <= len(options):
            return options[int(choice) - 1]
        print(f"Please type a number from 0 to {len(options)}.")


def main():
    load_env()
    client = OpenAI()
    args = sys.argv[1:]
    if args and args[0] == "--new":
        from generate_case import generate_case  # local import: generate_case imports this module

        print("Generating a new patient...")
        case, path = generate_case(client)
        print(f"Saved to {path.relative_to(ROOT)} (replay it with: python patient.py {path.relative_to(ROOT)})")
    elif args:
        case = json.loads(Path(args[0]).read_text())
    else:
        case = random_real_case()
    if len(args) > 1:
        persona = json.loads(Path(args[1]).read_text())
    else:
        persona = choose_persona(case)

    model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
    messages = [{"role": "system", "content": build_system_prompt(case, persona)}]
    session_id = new_session_id()
    tags = {"app": "patient-text", "case": case["case_id"], "persona": persona["persona_id"]}

    print(f"Virtual patient: {case['patient']['name']} ({persona['persona_id']}). Type 'quit' to end.")
    print("The patient has just sat down. You start: greet them or ask what brings them in.\n")

    while True:
        try:
            question = input("Doctor: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not question:
            continue
        if question.lower() in {"quit", "exit"}:
            break
        ending = is_goodbye(question)
        messages.append({"role": "user", "content": question})

        print("Patient: ", end="", flush=True)
        reply = traced_chat(
            client, model=model, messages=with_goodbye_note(messages) if ending else messages,
            temperature=0.9, max_completion_tokens=MAX_REPLY_TOKENS, session_id=session_id, tags=tags,
            on_token=lambda piece: print(piece, end="", flush=True),
        )
        print("\n")
        messages.append({"role": "assistant", "content": reply})
        if ending:
            print("--- Consultation ended ---")
            break


if __name__ == "__main__":
    main()
