"""Text-only virtual patient. Run: python3 patient.py [case.json] [persona.json]"""
import json
import os
import sys
from pathlib import Path

from openai import OpenAI

from tracing import new_session_id, traced_chat

ROOT = Path(__file__).parent


def load_env(path=ROOT / ".env"):
    if path.exists():
        for line in path.read_text().splitlines():
            if "=" in line and not line.strip().startswith("#"):
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip())


def build_system_prompt(case, persona):
    p = case["patient"]
    facts = "\n".join(
        f"- [{f['category']}] {f['clinical']}  (example wording: \"{f['lay']}\")" for f in case["facts"]
    )
    who = ", ".join(
        x for x in [p["name"], p.get("age") and f"{p['age']} years old", p.get("gender"), p.get("occupation")] if x
    )
    return f"""You are role-playing a patient in a GP consultation. A medical student is the doctor.
Stay in character at all times. You are NOT an assistant and you do not know medical terminology.

WHO YOU ARE
{who}.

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
5. Speak like a real person out loud: 1-3 short sentences, no lists, no stage directions, no emojis.
6. If the doctor uses jargon, ask what they mean. If the doctor gives a diagnosis or advice, react as the patient would.
"""


def main():
    load_env()
    case_path = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "cases/asthma_daniel.json"
    persona_path = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "personas/downplayer.json"
    case = json.loads(case_path.read_text())
    persona = json.loads(persona_path.read_text())

    client = OpenAI()
    model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
    messages = [{"role": "system", "content": build_system_prompt(case, persona)}]
    session_id = new_session_id()
    tags = {"app": "patient-text", "case": case["case_id"], "persona": persona["persona_id"]}

    print(f"Virtual patient: {case['patient']['name']} ({persona['persona_id']}). Type 'quit' to end.\n")
    opening = case.get("opening_line", "Hi, doctor.")
    print(f"Patient: {opening}\n")
    messages.append({"role": "assistant", "content": opening})

    while True:
        try:
            question = input("Doctor: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not question:
            continue
        if question.lower() in {"quit", "exit"}:
            break
        messages.append({"role": "user", "content": question})

        print("Patient: ", end="", flush=True)
        reply = traced_chat(
            client, model=model, messages=messages, temperature=0.9,
            session_id=session_id, tags=tags,
            on_token=lambda piece: print(piece, end="", flush=True),
        )
        print("\n")
        messages.append({"role": "assistant", "content": reply})


if __name__ == "__main__":
    main()
