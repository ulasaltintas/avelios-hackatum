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

### Frontend (React + Vite + Tailwind)

```bash
cd frontend
npm install
npm run dev   # http://localhost:5173
```

Onboarding preferences (specialties, skills, personalities, difficulty) are defined in `frontend/src/onboarding/options.ts` and saved to `localStorage` under `vip.preferences`. Later they'll pick which patient cases to serve.

## Datasets

Patient cases are extracted from three datasets into `cases/<dataset>/` (committed). The raw downloads in `data/` are git-ignored; recreate them for free with `python fetch_transcripts.py`. Extraction calls the OpenAI API: check the cost first with `python extract_cases.py --source <name> --dry-run`.

| Dataset | What | Licence | Cases |
|---|---|---|---|
| [Fareez et al. (2022)](https://doi.org/10.6084/m9.figshare.c.5545842.v1) | 272 simulated OSCE interviews, mostly respiratory | CC0 | `cases/fareez/` |
| [PriMock57, Korfiatis et al. (2022)](https://github.com/babylonhealth/primock57) | 57 mock primary-care consultations | CC BY 4.0 | `cases/primock57/` |
| [AgentClinic-MedQA, Schmidgall et al. (2024)](https://github.com/samuelschmidgall/agentclinic) | 215 OSCE-style patient cases | MIT | `cases/agentclinic/` |

Case files are derived from these datasets: every fact keeps a `source_quote` copied from the original, and facts whose quote is not found there are dropped.

## Team

- Ulaş Altıntaş
- _add yourself here_
