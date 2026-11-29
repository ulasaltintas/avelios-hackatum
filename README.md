# Anamnesis – virtual patients for history-taking

Our project for the **Avelios** challenge at [HackaTUM 2026](https://hack.tum.de) (TU Munich):
**VIP – Virtual Interview Patient**, *give every future doctor a patient to practise on.*

Anamnesis is a patient you can talk to at 11 pm. You speak, the patient answers out loud, in its own
personality, and it only tells you what you ask for. Afterwards you get honest feedback on your history taking.

---

## The problem

Medical students learn history taking (*anamnesis*) by talking to patients. Practice patients are actors,
who are expensive and hard to book, so most students get very little practice. The challenge: build a
virtual patient that students can **talk to by voice, any time**, and that behaves like a real patient:

- it has a **believable medical story** (symptoms, past illnesses, medicines, a life);
- it has a **personality** (anxious, chatty, someone who plays everything down, ...) and emotion in its voice;
- it **reveals facts only when asked**, in everyday words ("my chest feels tight on the stairs", not
  "exertional angina");
- the conversation **flows**: fast replies, and it copes with interruptions, pauses and topic changes.

## What a student does

1. **Choose** the areas of medicine (cardiology, respiratory, paediatrics, ...), the personalities and the
   difficulty, or let it surprise you.
2. **Talk.** Press the mic and speak (or type). You open the conversation, as a doctor would. Interrupt the
   patient and they stop. Switch between a chat view and a voice-only view with an animated face whose
   expression follows the patient's emotion. Open **Notes** to jot things down as you go (or start from an
   outline of the usual history headings); your notes are only for you, never sent or scored.
3. **Stuck?** Ask for a hint (3 per patient). A hint says what to ask about next, never the answer.
4. **End the talk** ("take care, goodbye") and get your **feedback**: which facts you uncovered (each checked
   against the transcript, with the patient's own words as proof), a score on the key points (a point you
   only partly found counts half), whether your diagnosis was right, a 12-point communication checklist,
   and written advice: what went well, what to improve, and example questions to try. You can download it
   as a PDF.
5. **Try again** with the same patient and see your progress compared with the last attempt.
6. **Look back.** The start screen lists every patient you treated, with the date of each consultation, your
   score each time and the trend. Reopen any report, or treat the patient again. Every question is saved as
   you go, so a talk you left without feedback is kept too, and you can still ask for its feedback later.
   The history stays in your browser (there are no accounts).

**Teachers** can create their own patients: describe one in plain words ("58-year-old bus driver, crushing
chest pain on the stairs, smokes, hides that he stopped his statins"), review the case the AI writes, and
publish it to the patient pool or share it as a link.

## How it works

We don't train a model. A language model (OpenAI `gpt-4o-mini`) plays the patient, and every reply is
grounded in three things:

1. **A case file**: every medical fact about the patient, each with the clinical truth and the everyday words
   a patient would use. The diagnosis is kept for the feedback but never shown to the patient model.
2. **A personality**: one of 7 (anxious, chatty, downplayer, frustrated, reserved, sceptical,
   matter-of-fact). Any personality works with any case, so the same disease can be played by different people.
3. **A memory** of what the patient has already said, so it stays consistent 15 minutes in.

```
Student speaks ─▶ speech-to-text ─▶ patient model ─▶ voice with emotion ─▶ student hears
                                        ▲
                     case file + personality + what it already said
```

Each reply comes back as structured data: the words, the **emotion** (which drives the voice and the face),
an optional sound (a cough, a sigh) and **which facts it revealed** (which lets us score the student
afterwards without guessing). Code checks every reply too: it removes lines where the patient starts acting
like the doctor, catches word-for-word repeats and flags medical jargon.

**Speed:** the reply is streamed. The first sentence goes to the voice while the rest is still being written,
so the patient starts talking after about 2 seconds.

**Voice:** ElevenLabs (if a key is set) hears the student and speaks with a voice that fits the patient's age
and sex; otherwise OpenAI's speech models are used. Without any key the app runs in a free **mock mode**
with a simple offline patient and the browser's own voice.

## Where the patients come from

| Source | What | Cases |
|---|---|---|
| [Fareez et al. (2022)](https://doi.org/10.6084/m9.figshare.c.5545842.v1) | Recorded practice interviews (OSCE), mostly respiratory | 272 |
| [PriMock57](https://github.com/babylonhealth/primock57) | Mock GP consultations | 57 |
| [AgentClinic-MedQA](https://github.com/samuelschmidgall/agentclinic) | Exam-style patient cases | 215 |
| Teachers | Made with the Patient Constructor (`cases/teacher/`) | grows |
| Generated | A brand-new patient written on demand for the chosen area | on demand |

Cases from the datasets were turned into case files once (and committed, so nobody pays for that again).
Every fact keeps a quote from the original transcript and is dropped if the quote can't be found, so the
patient's story comes from real interviews, not from the model's imagination. Missing basics (age, job,
allergies) are filled in plausibly and marked as filled in; medical history is never invented.

## How we know it works

Two automatic evaluations, both run on 28 Nov 2026 (morning). They ran **before** that day's later changes
(more cases, parents answering for children, the emotion rules), and the samples are small.

**1. Requirement tests** (`scripts/evaluate.py`): 6 scripted conversations, 111 patient replies, ~$0.07.
Every criterion passed in the final run:

| What we checked | Result |
|---|---|
| Thinking time per reply | median 1.35 s (90% within 1.70 s) |
| Wait until the voice starts | median 2.24 s (only 5 voiced turns) |
| "What brings you in?" gets only the main complaint | 5 of 5 |
| A targeted question gets the asked fact and nothing more | 37 of 37, 0 over-shared |
| No medical jargon / never names its own diagnosis | 0 / 0 |
| No invented medical facts / no contradictions (incl. a 15-minute talk) | 0 / 0 |
| Symptoms not in the case are denied | 6 of 6 |
| Repeated and leading questions get the same true answer | 7 of 7 |
| Turn-taking: cut-off question, "um...", topic change, two questions at once | all passed (2 each) |
| Personalities differ (chatty 20 words, downplayer 12) and a blind judge recognises them | 3 of 3 |

These show the patient *can* behave correctly; with 6 conversations they don't yet show how *reliably*.

**2. Replaying real interviews** (`scripts/evaluate.py --sample`): the real doctors' questions from 10
recorded interviews (6 areas) were asked to our patient, and its 220 answers compared with what the real
patients said (~$0.10):

| What we checked | Result |
|---|---|
| Invented medical facts | **0** of 220 |
| Contradictions | **4** of 220 (1.8%), target 0: mostly pain scores or details made up when asked for a number |
| Same answer to repeated questions at the end | 20 of 20 |
| Volunteering facts that weren't asked for | 7 of 220 (3%), target ≤ 10% |
| Medical jargon | 0 of 220 |
| Thinking time per reply | median 1.23 s |

This is the strongest evidence so far: real doctors' questions, compared with real patients' answers.

**Known weak spots:** the 1.8% contradiction rate above; and in a quick extra check, two *different* patients
with the same disease felt clearly different, but the *same* case played by different personalities often
reused the case's wording and sounded alike. A larger evaluation with repeated runs and 95% ranges
(`scripts/evaluate_all.py`) is ready but has not been run yet.

## Run it

You need **Python 3.10+** (standard library only, no `pip install`) and **Node.js** for the web app.

```bash
git clone https://github.com/ulasaltintas/avelios-hackatum.git
cd avelios-hackatum
npm install --prefix frontend   # once
npm run dev                     # then open http://localhost:5173
```

On Windows PowerShell, if `npm` is blocked by the script policy, use `npm.cmd` instead.

Without a key the app starts in **mock mode** (free). For the real patient, copy `.env.example` to `.env`
(git ignores it), add your `OPENAI_API_KEY` (and optionally `ELEVENLABS_API_KEY` for the voice), and restart.
`python run.py --mock` forces mock mode, and `python run.py` alone serves an older one-page version at
http://127.0.0.1:8000.

### Useful commands

| Command | What it does | Cost |
|---|---|---|
| `python -m unittest discover -s tests` | Offline tests, including the full OpenAI path against a fake API | free |
| `cd frontend && npm test` | Offline tests of the practice history (dates, scores, grouping per patient) | free |
| `python scripts/evaluate.py` | The requirement tests above; writes a pass/fail report to `reports/` | ~$0.07 |
| `python scripts/evaluate.py --sample --small --sample-turns 20` | Replays 10 real interviews | ~$0.10 |
| `python scripts/evaluate_all.py --dry-run` | Shows what the large repeated evaluation would run and cost | free |
| `python -m feedback` | Prints the latest finished consultation as a feedback report | free |
| `python scripts/spend.py` / `python tracing.py` | How much the API has cost, and how long each step takes | free |
| `python scripts/extract_cases.py --source primock57 --dry-run` | Estimates turning a dataset into case files | free |

Costs are approximate `gpt-4o-mini` list prices (see `vip/config.py`).

## Project layout

```
frontend/     the web app (React): setup, conversation, face, hints, notes, feedback, history, teacher page
vip/          the patient: session and memory, prompts, voice, case generator, teacher tool, web server
feedback/     after the talk: fact coverage, diagnosis check, communication checklist, written feedback
cases/        case files: fareez/, primock57/, agentclinic/, teacher/, plus two hand-checked examples
personas/     the 7 personalities
scripts/      dataset download, case extraction, evaluations, cost reports
reports/      evaluation results
tests/        offline tests
web/          the older one-page app (python run.py)
```

To write a case by hand, copy `cases/chest_pain_marcus.json`: each fact needs an `id`, a `category`
(presenting complaint, past history, medication, ...), the `clinical` truth and the `lay` wording; mark the
5-10 facts that matter most for the diagnosis as `"importance": "key"`.

## Team

- Ulaş Altıntaş
- Barış Altıntaş
- Aral Akus
- Peter Huang
