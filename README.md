# Avelios Challenge – HackaTUM 2026

Our team's project for the **Avelios** challenge at [HackaTUM 2026](https://hack.tum.de) (TU Munich).

## Challenge

**VIP – Virtual Interview Patient:** _give every future doctor a patient to practise on._

Our project: **Anamnesis**, a virtual patient you can talk to at 11 pm: real voice, real personality, and honest feedback on your history taking.

Medical students need to practise history-taking and breaking bad news, but simulated-patient actors are expensive and hard to book. The goal is a virtual patient students can **talk to by voice**, any time.

The patient has:

1. **A medical background story:** symptoms, past illnesses, medication and a life story
2. **A distinct personality:** anxious, chatty, or someone who downplays everything
3. **A conversation that flows:** it feels like talking to a person, not filling in a form

It knows the whole case but **reveals facts only when asked**, in lay language ("my chest feels tight on the stairs", not "exertional angina").

### Requirements

| Must have                                               | Nice to have                                        | Not needed                            |
| ------------------------------------------------------- | --------------------------------------------------- | ------------------------------------- |
| Believable medical background story                     | Structured patient-history extraction from the talk | Login / user management / polished UI |
| English speech in and out                               | Feedback for the student after the talk             | Coverage of every medical speciality  |
| Distinct personality, with emotion in the voice         | Tool for teachers to create new patients            | Business plan or pitch slides         |
| Flowing conversation that reveals facts only when asked | Avatar or facial expressions                        |                                       |
| Working demo (recording or live)                        |                                                     |                                       |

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

We don't train a model. An LLM plays the patient, grounded every turn in three inputs:

1. **A case file**: every medical fact about the patient, each with clinical wording and the everyday words
   the patient would use. **Every consultation gets a newly generated patient**: the setup screen shows the
   next patient's name, age and sex (picked in code, free, with a 🎲 button for someone else). Nothing is
   generated in the background: only when you click Generate does the code pick one of ~45 common conditions
   that fits that person (and the chosen area of medicine), and the
   LLM writes the history by filling in a fixed form (`vip/generator.py`): one slot per piece of history
   (onset, severity, duration, smoking, alcohol, ...), so facts can't be bundled and the number of facts is
   right by design. Each draft is checked in code (required slots filled, 6-10 key facts, numbers kept in
   the patient's wording, no diagnosis give-aways) and reviewed by the LLM for contradictions and misleading
   features; a failing draft is rewritten with the problems listed, up to 3 attempts, and the draft that is
   kept is always reviewed. This takes roughly 10-30 seconds after clicking Generate. Generated
   cases are saved to `logs/patients/` (with any remaining issues under `quality`). The diagnosis is kept for
   feedback but never shown to the patient LLM.
2. **A personality** (`personas/*.json`): anxious, chatty, downplayer or matter-of-fact. Any personality works
   with any case, so the same disease can be played by different patients.
3. **A memory of what it has already said**: the facts revealed so far (tracked by fact id) and any small
   details it made up, so it stays consistent 15 minutes in.

Each reply comes back as JSON (`reply`, `emotion`, `revealed_fact_ids`). The emotion drives the voice
("anxious: slightly fast, a bit shaky"), and the revealed ids let us score the student's history-taking
afterwards without guessing.

```
Student speaks -> speech-to-text -> patient brain (LLM) -> emotional text-to-speech -> student hears
                                       ^ case file + personality + what it already said
```

The datasets (Fareez OSCE, PriMock57, ...) are used offline: to build case files (`scripts/extract_cases.py`)
and to test the patient against real interviews (`scripts/replay_test.py`).

## Tech Stack

- **Python 3.10+, standard library only.** No `pip install`: the server, the OpenAI calls and the tests all
  use the standard library.
- **OpenAI API:** a chat model with JSON-schema output for the patient (default `gpt-4o-mini`).
- **ElevenLabs API (voice):** Scribe (`scribe_v1`) hears the doctor; `eleven_v4_turbo` speaks with a voice matched
  to the patient's gender and age (young / adult / older). Used whenever `ELEVENLABS_API_KEY` is set; without it
  (or with `VIP_VOICE=openai`) the voice falls back to `gpt-4o-mini-transcribe` and `gpt-4o-mini-tts`.
- **Browser UI:** HTML + vanilla JS, styled with Tailwind (loaded from a CDN, so the page needs internet for
  full styling) plus custom CSS animations. Push-to-talk (hold the mic or Space), with a text fallback.
- **Mock mode:** with no API key the app still runs: a simple offline keyword-matching patient (one of the two
  bundled cases under a new name), plus the browser's own speech recognition and voice (Chrome or Edge).
  Useful for testing the flow for free.

## Getting Started

```bash
git clone https://github.com/ulasaltintas/avelios-hackatum.git
cd avelios-hackatum
npm install --prefix frontend   # once
npm run dev                     # then open http://localhost:5173
```

`npm run dev` starts the Python server (`run.py`, port 8000) and the React app (`frontend/`, port 5173)
together: the onboarding (areas, personalities, difficulty) and the chat with voice. The Python side
needs nothing installed. The older one-page UI is still served by `python run.py` alone at
http://127.0.0.1:8000.

Without an API key this starts in **mock mode**. For the real patient:

1. Copy `.env.example` to `.env` (git ignores `.env`, so your key is never committed).
2. Put your key after `OPENAI_API_KEY=`.
3. Restart `npm run dev` (or `python run.py`). In mock mode the chat says so at the top.

`python run.py --mock` forces mock mode even when a key is set, so nothing is spent.

### Using the React app (`npm run dev`)

The onboarding asks which patients you want to meet (several areas; geriatrics means 65 or older; every
patient is 16 or older and speaks for themselves), which personalities (or a surprise mix)
and how hard it should be. Each patient is a real recorded interview from those areas. You start the
conversation: type, or hold the mic button to speak. **Voice on** in the header makes the patient speak
(OpenAI voice with a key, the browser's voice in mock mode); with voice off the reply appears word by word.
Speaking while the patient talks interrupts them. Say goodbye ("take care") and the consultation ends for
certain; **See your feedback** (or **End consultation and get feedback** at any time) opens the results:
the facts you uncovered, checked against the transcript, the key ones you missed, the diagnosis (hidden until
you reveal it) and written feedback. Feedback costs one short call, so it only runs when you ask for it.

### Patient Constructor (teachers)

Open **Teacher? Create a patient** on the start page (or `#teacher`). Describe the patient in your own words,
e.g. *"58-year-old bus driver, crushing chest pain on the stairs since this morning, smokes 20 a day, father had
a heart attack at 55, hides that he stopped his statins, downplays everything"*. The AI writes the full history
around it (`vip/teacher.py`, one gpt-4o-mini call, about $0.003); everything you left out is filled with the
same rules as the real cases (`scripts/fill_missing.py`). You see an overview: which facts came from your text
and which the AI added, what the patient hides (they dodge it until asked well), the hidden diagnosis, and
automatic checks (every detail you wrote is in the case, the history fits the diagnosis, no contradictions).
**Regenerate with changes** ("make him 65, and he doesn't drink") or **Approve and publish**: the case is saved
to `cases/teacher/` and joins the patient pool (its area, e.g. Cardiology, like any other case); it also
gets a link (`/?case=T1A2B3C`) that starts it for a student directly.

### Using the one-page UI (`python run.py`)

Choose **Real interview** (the default: an instant patient from a recorded consultation, every fact checked
against what the real patient said) or **Generate a new patient** (written for you in 10-30 s). Pick an area of
medicine (or "Surprise me"; with real interviews each area shows how many cases it has), a personality (or a
random one) and a difficulty (gentle, realistic or challenging), press start, then hold the mic (or Space)
while you speak, or type. You start the conversation; the patient waits. In some real cases a parent answers
for a child ("my daughter..."). Talking while the patient speaks
interrupts them. To cut the wait, the reply is streamed: the first sentence is sent to the voice as soon as
it is written, while the rest is still being generated, and the pieces play one after another in the same
bubble. The avatar's colour and badge follow the patient's emotion. Under the chat you see the
latency of each step (hearing, thinking, voice). When you close the consultation ("take care, goodbye"),
the patient says goodbye and the results open by themselves (the goodbye is detected in code, so the
consultation always really ends and later questions are refused; "Before you go, any questions?" does not end it); **End consultation** does the same at any time.
Results show which facts you uncovered, the key ones you missed, the diagnosis (hidden until you reveal it),
with each fact checked against the transcript when the talk ends: ✓ fully said (with the patient's quote),
◐ partly said (half credit, with what is missing), ✗ never came up. Quotes are verified in code, so the
checker cannot invent evidence. In mock mode the patient's own live tracking is used instead.
With an API key you also get written feedback with the structured history you took, and a communication
checklist (12 Calgary-Cambridge points, each yes or no with the question that shows it, e.g. 6 of 12; see
`feedback/SCORING.md`). Every turn is logged to
`logs/turns.jsonl`, and every results screen (scores, feedback and the full conversation) is saved to
`logs/results/`.

### Tools

| Command                                                                        | What it does                                                                                                                                                                                                                                                        | Cost          |
| ------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------- |
| `python -m unittest discover -s tests -v`                                    | Offline tests, including the full OpenAI path against a fake API                                                                                                                                                                                                    | free          |
| `python scripts/evaluate.py`                                                 | Checks the patient against the challenge requirements (latency, selective disclosure, consistency incl. a 48-turn conversation, turn-taking, personality, naturalness) with pass/fail criteria; writes `reports/eval_*.md` with every transcript in the `.json` | ~$0.07        |
| `python scripts/evaluate.py --mock`                                          | The same evaluation as an offline smoke test (no judge)                                                                                                                                                                                                             | free          |
| `python scripts/evaluate.py --sample --small --sample-turns 20`              | Replays 10 real Fareez interviews (all six areas) against cases extracted from them; reports per interview, separating patient mistakes from case-file gaps (needs the case files: `extract_cases.py --ids ...`)                                                  | ~$0.10        |
| `python scripts/evaluate.py --sample --only CAR0005 MSK0001`                 | The same for just a few interviews (cheap re-checks after a fix)                                                                                                                                                                                                    | ~$0.01 each   |
| `python scripts/evaluate.py --rescore reports/eval_sample_X.json`            | Re-scores a saved sample run with the current rules                                                                                                                                                                                                                 | free          |
| `python scripts/fetch_transcripts.py`                                        | Downloads the three datasets (text only, never audio) into `data/`                                                                                                                                                                                                | free          |
| `python scripts/extract_cases.py --source primock57 --dry-run`               | Counts and estimates the cost of turning a dataset (`fareez`, `primock57`, `agentclinic`) into case files                                                                                                                                                     | free          |
| `python scripts/extract_cases.py --source primock57`                         | Creates quote-checked case files in `cases/<dataset>/` (only the ones not done yet; `--overwrite` redoes them)                                                                                                                                                  | ~$0.0015 each |
| `python scripts/fill_missing.py`                                             | Fills a missing age, sex, occupation or allergy default (marked as generated, never medical facts)                                                                                                                                                                  | free          |
| `python scripts/spend.py`                                                    | How much of the API budget the logs show as spent, and the student's wait per turn                                                                                                                                                                                  | free          |
| `python tracing.py`                                                          | Every OpenAI call (patient turns, voice, transcription, feedback, generation, extraction) is traced to `logs/traces.jsonl` with its session, case, personality, full prompt, reply, tokens, cost and time; this prints spend and latency by kind and model        | free          |
| `python scripts/replay_test.py --case chest_pain_marcus`                     | Asks the patient the real doctor's questions from CAR0001 and reports contradictions, invented facts, over-sharing, jargon and latency to `reports/`                                                                                                              | ~$0.05        |
| `python scripts/replay_test.py --all-generated --limit 5`                    | Same for several generated cases                                                                                                                                                                                                                                    | ~$0.1-0.3     |
| `python -m feedback [logs/results/X.json]`                                   | Prints a finished consultation as a report: turns with emotions and facts, coverage, communication checklist and scores (newest result by default); `--regenerate` re-runs the checklist                                                                          | free / <$0.01 |
| `python -m feedback --simulate < feedback/samples/asthma_daniel_session.txt` | Grades a scripted conversation (`S:` / `P(worried):` lines) without the patient; add `--fixed-feedback` for no LLM calls at all                                                                                                                               | <$0.01 / free |

Costs are approximate list prices for `gpt-4o-mini`; check https://openai.com/api/pricing and edit
`vip/config.py` if they change. The scripts read the datasets from `data/` (`scripts/fetch_transcripts.py`), or from
`VIP_DATASET_DIR` if that folder is not there.

### Datasets

Real-interview cases are extracted from three datasets into `cases/<dataset>/` (committed, so nobody has to
pay for them again). The raw downloads in `data/` are git-ignored.

| Dataset                                                                                       | What                                              | Licence   | Cases                  |
| --------------------------------------------------------------------------------------------- | ------------------------------------------------- | --------- | ---------------------- |
| [Fareez et al. (2022)](https://doi.org/10.6084/m9.figshare.c.5545842.v1)                       | 272 simulated OSCE interviews, mostly respiratory | CC0       | `cases/fareez/`      |
| [PriMock57, Korfiatis et al. (2022)](https://github.com/babylonhealth/primock57)               | 57 mock primary-care consultations                | CC BY 4.0 | `cases/primock57/`   |
| [AgentClinic-MedQA, Schmidgall et al. (2024)](https://github.com/samuelschmidgall/agentclinic) | 215 OSCE-style patient cases                      | MIT       | `cases/agentclinic/` |

Every fact keeps a `source_quote` copied from the original and is dropped if the quote is not found there
(the PriMock57 clinician note gives only the diagnosis and demographics, the AgentClinic answer key only the
diagnosis). A missing age, sex or occupation and a missing allergy answer are filled in plausibly and
listed under `generated` in the case file; medical history is never invented.

### Project layout

```
run.py              start the server
tracing.py          traces every OpenAI call to logs/traces.jsonl; python tracing.py summarises
vip/                patient session, patient generator, prompts, OpenAI client, voice, web server
feedback/           after the talk: fact coverage, written feedback, communication checklist; python -m feedback
frontend/           React app (onboarding, chat, voice, results); npm run dev
web/                one-page browser UI served by python run.py
cases/              hand-checked case files (asthma_daniel, chest_pain_marcus from Fareez CAR0001)
cases/<dataset>/    real-interview cases: fareez/, primock57/, agentclinic/ (scripts/extract_cases.py)
cases/generated/    older auto-extracted cases and saved generated patients
data/               downloaded datasets (git-ignored; scripts/fetch_transcripts.py)
personas/           personalities
scripts/            dataset download, case extraction and gap filling, evaluation, replay testing, spend
tests/              offline tests
```

### Writing a new case

Copy `cases/chest_pain_marcus.json`. Each fact needs a unique `id`, a `category` (presenting complaint,
negatives, past medical history, medication, allergies, family history, social history, or ideas, concerns,
expectations), the `clinical` truth and the `lay` wording. Mark the 5-10 facts that matter most for the
diagnosis as `"importance": "key"`. `keywords` are optional and only help mock mode.

## Team

- Ulaş Altıntaş
- _add yourself here_
