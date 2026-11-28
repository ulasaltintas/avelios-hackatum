# Avelios Challenge – HackaTUM 2026

Our team's project for the **Avelios** challenge at [HackaTUM 2026](https://hack.tum.de) (TU Munich).

## Challenge

**VIP – Virtual Interview Patient:** _give every future doctor a patient to practise on._

Medical students need to practise history-taking and breaking bad news, but simulated-patient actors are expensive and hard to book. The goal is a virtual patient students can **talk to by voice**, any time.

The patient has:
1. **A medical background story:** symptoms, past illnesses, medication and a life story
2. **A distinct personality:** anxious, chatty, or someone who downplays everything
3. **A conversation that flows:** it feels like talking to a person, not filling in a form

It knows the whole case but **reveals facts only when asked**, in lay language ("my chest feels tight on the stairs", not "exertional angina").

### Requirements

| Must have | Nice to have | Not needed |
|---|---|---|
| Believable medical background story | Structured patient-history extraction from the talk | Login / user management / polished UI |
| English speech in and out | Feedback for the student after the talk | Coverage of every medical speciality |
| Distinct personality, with emotion in the voice | Tool for teachers to create new patients | Business plan or pitch slides |
| Flowing conversation that reveals facts only when asked | Avatar or facial expressions | |
| Working demo (recording or live) | | |

### Judging criteria

- **Naturalness:** fast responses; the patient stays in character
- **Medical consistency:** no invented or contradictory facts
- **Personality:** two patients with the same disease feel different
- **A demo that works:** someone talking to the patient, recorded or live

### Hard parts to keep in mind

- **Latency:** measure each turn end to end, from the first prototype
- **Selective disclosure:** reveal facts only when asked, in lay language
- **Consistency:** no contradictions, even 15 minutes into the conversation
- **Turn-taking:** students interrupt, pause and change topic mid-sentence
- **Evaluation:** show the patient behaves correctly beyond one lucky demo run
- Practical: API keys are capped (cache, test cheaply); the room is loud (headset mic, backup video, text fallback)

## Our Idea

_TODO: What we're building and why._

## Tech Stack

_TODO_

## Getting Started

```bash
git clone https://github.com/ulasaltintas/avelios-hackatum.git
cd avelios-hackatum
```

### Text patient prototype (Python)

```bash
cp .env.example .env          # add your OPENAI_API_KEY
python -m venv .venv && .venv/Scripts/activate   # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python patient.py             # optional: python patient.py cases/x.json personas/y.json
```

### LLM tracing ($30 budget)

Every OpenAI call should go through `traced_chat` in `tracing.py`. It logs tokens, estimated cost and latency (time to first token + total) to `logs/traces.jsonl` (git-ignored). Check spend with:

```bash
python tracing.py
```

### Conversation history & feedback

`session_log.py` records every turn (`turn`, `speaker`, `t_start`/`t_end`, `text`, `facts_revealed`, `emotional_cue`, `patient_emotion`, `interrupted_by_student`). Patient turns are labelled by a cheap background LLM call, so they add no latency. It is not wired into `patient.py` yet: the patient loop calls `rec.add_turn(...)` per turn and `rec.finish()` at the end (see the module docstring). `finish()` writes `logs/sessions/<session_id>.json` with the `session` info, the full `history` and a `performance_eval` block: fact coverage per category, 1–5 scores (questioning technique, empathy/rapport, emotion handling, structure, clear language), which emotional moments the student handled, strengths, improvements and written feedback.

```bash
python session_log.py                       # report for the latest session
python session_log.py logs/sessions/<id>.json --regenerate   # re-run only the feedback call

# test the pipeline without the patient: a scripted conversation of "S: ..." / "P: ..." lines
python session_log.py --simulate < samples/asthma_daniel_session.txt
python session_log.py --simulate --fixed-feedback < samples/asthma_daniel_session.txt  # no feedback LLM call
```

### Frontend (React + Vite + Tailwind)

```bash
cd frontend
npm install
npm run dev   # http://localhost:5173
```

Onboarding preferences (specialties, skills, personalities, difficulty) are defined in `frontend/src/onboarding/options.ts` and saved to `localStorage` under `vip.preferences`. Later they'll pick which patient cases to serve.

## Team

- Ulaş Altıntaş
- _add yourself here_
