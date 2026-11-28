# Scoring design: session feedback

How the `feedback/` package turns a finished consultation into feedback for the student.

| Part | Where | Status |
| --- | --- | --- |
| Fact coverage, checked against the transcript (section 2) | `feedback/coverage.py` (team code, moved from `vip/feedback.py`) | Implemented |
| Written feedback (strengths, improvements, history write-up) | `feedback/written.py` (team code, moved) | Implemented |
| Communication checklist + code-computed scores (sections 3-4) | `feedback/checklist.py` | Implemented |
| Turn history in our format (`turn`, `t_start`/`t_end`, `patient_emotion`, `emotional_cue`...) | `feedback/history.py` | Implemented |
| Report, `--simulate`, `--regenerate`, `--fixed-feedback` | `python -m feedback` | Implemented |
| Patient-behaviour evaluation (section 6) | `scripts/evaluate.py`, `scripts/replay_test.py` | Team code, separate |

---

## 1. What we evaluate, and what we don't

There are three separate questions. This doc covers A and B.

|                              | Question                                                                                | Method                                                       |
| ---------------------------- | --------------------------------------------------------------------------------------- | ------------------------------------------------------------ |
| **A. History content** | Which facts of the case did the student find out?                                       | **LLM splits facts into details, code checks every quote** (section 2) |
| **B. Communication**   | *How* did the student run the interview?                                              | **LLM fills a checklist, code computes the scores**    |
| C. Patient quality           | Did our virtual patient behave correctly (no invented facts, revealed only when asked)? | Separate evaluation (section 6)                              |

**Design rule:** code computes every score. The LLM only does what code can't: find evidence and answer
narrow done / not-done questions, always with the turn number as evidence. It never invents a holistic
number. Directly asked 1-5 ratings drift between runs, bunch up around 3-4 and can't be checked.
Simmenroth-Nayda et al. (2014) found the same problem with trained human raters (per-item inter-rater
reliability ICC 0.05-0.57), and the cure is the same: narrow items, clear definitions and evidence.

---

## 2. History coverage

### 2.1 What a "fact" is

Every case file (`cases/*.json`) lists the patient's facts. Each one is a single, granular piece of the
history with an ID and a category:

```json
{"id": "triggers_cat", "category": "presenting complaint",
 "clinical": "Partner got a cat 2 months ago; symptoms worse when staying at her flat",
 "lay": "My girlfriend got a cat a couple of months ago..."}
```

Categories follow a standard history: presenting complaint, negatives, past medical history, medication,
allergies, family history, social history, ideas/concerns/expectations (ICE). `asthma_daniel` has 26 facts.

### 2.2 When a fact counts as covered

> **A fact is covered when the patient actually says it, in any wording, during the conversation.**
> Each fact is split into its details; covering some of them is a partial cover with partial credit.

How this is detected (`feedback/coverage.py`, written by the team):

1. **Live, during the talk:** the patient model tags `revealed_fact_ids` in the same call that writes each
   reply (`vip/patient.py`). That gives the live estimate.
2. **At the end:** `assess_coverage()` makes one LLM call that splits every fact into its details
   ("non-smoker, 1-2 drinks a week" = 2 details) and says for each detail whether the patient said it,
   **with a quote**. Code then checks every quote against what the patient really said
   (`evidence_ok`, `quote_found`): an invented or off-topic quote doesn't count.
3. `coverage()` sets each fact to covered (all details), partial (some) or not covered (none), gives
   partial credit by details, and reports `key_percent` for facts marked `"importance": "key"`.

We measure what the **patient revealed**, not what the student asked. That is intentional:

| Situation | Covered? | Why |
| --- | --- | --- |
| Student: "Anything make it worse?" Patient: "Cycling, and cold mornings." | `triggers_exercise` yes, `triggers_cold_air` yes | Both conveyed |
| Student never asks about pets | `triggers_cat` **no** | The downplayer never volunteers it. Finding it is the skill |
| Student: "Any medication?" Patient (downplayer): "Nothing special." | `medication` **no** | The student asked but didn't follow up; the borrowed inhaler is only found by probing |
| Student: "Any fever?" Patient: "Not now." | `no_fever` **yes** | Pertinent negatives are facts too (category "negatives") |
| Patient: "I get out of breath" (fact: "shortness of breath and wheeze for 3 weeks") | `chief_complaint` **partial** | Some details said, duration and wheeze not |
| Student asks about fever; patient adds unprompted: "...and my mum has asthma." | `family_history` yes | Oversharing still counts for the student; flagged as a patient issue (section 6) |

**Volunteered facts are no longer needed.** We planned to leave facts from the patient's opening line out
of the score. In the current app the patient waits silently until the student speaks (`opening_line` is
not spoken), so every fact comes out in answer to the student.

### 2.3 Output

`coverage()` returns (shortened):

```json
"coverage": {
  "percent": 36, "key_percent": 50,
  "counts": {"covered": 8, "partial": 2, "not_covered": 16},
  "missed_key": ["Partner got a cat 2 months ago; ..."],
  "categories": [
    {"category": "presenting complaint",
     "found": [{"id": "onset", "evidence": "a week after I had a cold", "...": "..."}],
     "partial": [{"id": "chief_complaint", "missing": "for 3 weeks"}],
     "missed": [{"id": "triggers_cat"}]}
  ]
}
```

### 2.4 Worked example

`feedback/samples/asthma_daniel_session.txt`: the expected results are listed at the bottom of the file.
`python -m feedback --simulate < feedback/samples/asthma_daniel_session.txt` runs it.

Without an API key (or with `--fixed-feedback`), simulate finds facts with the code-only matcher
`vip.patient.facts_restated`, which only catches replies close to the case file's own wording, so coverage
looks low. With a key it uses `assess_coverage`, the same check as the app.

### 2.5 Known weaknesses

| Weakness | Status |
| --- | --- |
| **Every fact weighs the same.** | Solved by the team: `importance: key` facts and `key_percent`. Hand-written cases (`asthma_daniel`) have no key facts yet |
| **Partial reveals count as full.** | Solved by the team: details and partial credit |
| **Assessment mistakes.** The LLM can miss a detail. | Temperature 0, quotes checked in code, and the stability check in section 5 |
| **Patient over-sharing gives free credit.** | Decided: keep the credit; flag it in the patient evaluation (section 6) |

---

## 3. Communication checklist (implemented: `feedback/checklist.py`)

Based on the 28-item history-taking version of the Calgary-Cambridge Guide (C-CG), adapted for a
conversation that is only text or voice.

### 3.1 Ratings

The LLM rates each item as:

| Rating       | Value    | Meaning                                                         |
| ------------ | -------- | --------------------------------------------------------------- |
| `done`     | 1.0      | Clearly done at least once, with an evidence turn               |
| `partly`   | 0.5      | Attempted but incomplete, late or clumsy                        |
| `not_done` | 0.0      | Had the chance and didn't                                       |
| `n_a`      | excluded | Didn't apply in this session (e.g. no emotional cue was raised) |

We use these four levels instead of the paper's five-point scale because coarse, concrete judgements are
more consistent for an LLM. Section 4 turns them into the familiar 1-5 scale per group.

**Validation in code:** a `done` or `partly` rating must cite at least one *student* turn as evidence.
Otherwise it is downgraded to `not_done`. Evidence pointing at patient turns or unknown turns is dropped.

### 3.2 Items

Method: **LLM** = judged by the checklist call; **code** = computed from data we already have;
**LLM + code** = the LLM rates it, code may lower `done` to `partly`.

Code rules, as implemented:
- `understandable_language`: any hit on `vip/jargon.py` in a student turn caps the item at `partly`, even
  if the term was explained (simple and predictable; the comment names the terms).
- `listens_attentively`: 3 or more cut-offs (`interrupted_by_student`) cap the item at `partly`.
- `explores_ideas_concerns`: from the fact coverage of the "ideas, concerns, expectations" category.
- `responds_to_cues`: from the checked `emotion_moments` (section 4.2).

**Opening** (C-CG "initiating the session")

| ID                          | C-CG item                            | Method | `done` means                                                                              |
| --------------------------- | ------------------------------------ | ------ | ------------------------------------------------------------------------------------------- |
| `greets_patient`          | Greets patient                       | LLM    | Says hello or uses the patient's name near the start                                        |
| `introduces_self_role`    | Introduces self and role             | LLM    | Gives name **and** role ("I'm Peter, a medical student")                              |
| `identifies_problem_list` | Identifies and confirms problem list | LLM    | Asks early whether there is anything else ("anything else bothering you?") before diving in |

**Gathering information**

| ID                          | C-CG item                           | Method     | `done` means                                                                                                                    |
| --------------------------- | ----------------------------------- | ---------- | --------------------------------------------------------------------------------------------------------------------------------- |
| `encourages_story`        | Encourages patient to tell story    | LLM        | Opens with an open question and lets the patient answer before narrowing down                                                     |
| `open_to_closed`          | Moves from open to closed questions | LLM        | Each topic starts open and narrows; few leading or stacked questions                                                              |
| `listens_attentively`     | Listens attentively                 | LLM + code | Builds on the answers and doesn't re-ask answered questions; voice sessions: few `interrupted_by_student`                       |
| `facilitates`             | Facilitates responses (verbal only) | LLM        | Uses encouragers ("go on", "tell me more")                                                                                        |
| `clarifies_statements`    | Clarifies patient's statements      | LLM        | Follows up on vague answers ("what do you mean by *nothing special*?")                                                          |
| `establishes_dates`       | Establishes dates                   | LLM        | Asks when it started and how it has changed over time                                                                             |
| `understandable_language` | Uses easily understood questions    | code + LLM | No jargon; any hit on the jargon list ("dyspnoea", "nocturnal"...) caps the item at `partly` |

**Patient perspective**

| ID                          | C-CG item                                            | Method | `done` means                                                                                                  |
| --------------------------- | ---------------------------------------------------- | ------ | --------------------------------------------------------------------------------------------------------------- |
| `explores_ideas_concerns` | Ideas about cause + concerns (two C-CG items merged) | code   | ICE facts covered: all = `done`, some = `partly`, none = `not_done`, case has none = `n_a`              |
| `encourages_emotions`     | Encourages expression of emotions                    | LLM    | Invites feelings ("how has this been for you?")                                                                 |
| `responds_to_cues`        | Picks up / responds to cues (verbal only)            | code   | From `emotion_moments`: ≥ 75 % handled = `done`, some = `partly`, none = `not_done`, no cues = `n_a` |

**Relationship**

| ID                       | C-CG item                            | Method | `done` means                                                      |
| ------------------------ | ------------------------------------ | ------ | ------------------------------------------------------------------- |
| `demonstrates_respect` | Demonstrates respect                 | LLM    | Polite and takes the patient seriously, even when they downplay     |
| `non_judgemental`      | Is not judgemental                   | LLM    | Neutral wording on smoking, alcohol, drugs and adherence            |
| `empathises_supports`  | Empathises with and supports patient | LLM    | Names or validates a feeling at least once ("that sounds worrying") |

**Structure and closing**

| ID                            | C-CG item                                       | Method | `done` means                                                                        |
| ----------------------------- | ----------------------------------------------- | ------ | ------------------------------------------------------------------------------------- |
| `summarises_inquiry`        | Summarises at end of a line of inquiry          | LLM    | Recaps a topic back to the patient ("so it's worse on the bike and on cold mornings") |
| `signposting`               | Progresses using transitional statements        | LLM    | Announces topic changes ("now I'd like to ask about your family")                     |
| `logical_sequence`          | Structures logical sequence                     | LLM    | Roughly: complaint → history → medication/allergies → family → social → ICE      |
| `invites_additional_points` | Encourages patient to discuss additional points | LLM    | Asks "is there anything else you'd like to mention?" near the end                     |
| `closing_summary`           | Closes interview by summarising                 | LLM    | Final recap of the main findings                                                      |
| `next_steps`                | Contracts with patient re next steps            | LLM    | States what happens next (examination, tests, plan)                                   |

### 3.3 Dropped C-CG items

| C-CG item                                       | Why                                                                                                    |
| ----------------------------------------------- | ------------------------------------------------------------------------------------------------------ |
| Negotiates agenda                               | Least reliable item in the study (ICC 0.10/0.15); the authors recommend dropping it for early students |
| Demonstrates appropriate non-verbal behaviour   | Not observable in text or voice                                                                        |
| If reads/writes, doesn't interfere with rapport | Not applicable                                                                                         |
| Appears confident                               | Mostly non-verbal; reconsider once voice exists (hesitation, filler words)                             |
| Attends to timing                               | Sessions have no time limit; revisit if we add one (`duration_s` is already recorded)                |

That gives 22 items: 28, minus the 5 dropped, minus 1 because two items are merged.

---

## 4. From checklist to scores (implemented)

All of this is plain code, so the same checklist always gives the same scores.

```
group_score = 1 + 4 × mean(values of the group's items, ignoring n_a)    → 1.0 … 5.0, one decimal
              null if every item in the group is n_a
```

What the student sees:

| Score                                                                                                                                                | Source              |
| ---------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------- |
| **History coverage** `36 %`, key facts `50 %`                                                                                                      | Section 2           |
| **Emotional cues handled** `1/3`                                                                                                             | `emotion_moments` |
| **Opening**, **Gathering information**, **Patient perspective**, **Relationship**, **Structure and closing**, each 1-5 | Checklist           |

**There is deliberately no overall score.** The paper warns that summing C-CG items into one number
is misleading because the scales don't form one coherent concept. Its factor analysis found separate
dimensions (patient orientation, structure, formal aspects, opening). The groups above follow the C-CG
sections. Structure and closing are merged because they load on the same factor in the paper.

### 4.1 Output

`/api/end` returns, and `logs/results/*.json` saves, a `communication` block next to the team's
`coverage` and `feedback`:

```json
"communication": {
  "turns": [{"turn": 14, "speaker": "patient", "t_start": 62.4, "t_end": 70.8,
             "text": "...Honestly, I can't afford to be off the bike.", "facts_revealed": ["concern"],
             "emotional_cue": ["can't afford to be off the bike"], "patient_emotion": "worried",
             "interrupted_by_student": false}],
  "checklist": [
    {"id": "introduces_self_role", "group": "opening", "method": "llm", "rating": "done",
     "evidence_turns": [1], "comment": "You gave your name and role."},
    {"id": "responds_to_cues", "group": "patient_perspective", "method": "code", "rating": "not_done",
     "evidence_turns": [], "comment": "You responded to 0 of 2 emotional cues."}
  ],
  "scores": {"opening": 3.7, "gathering_information": 3.3, "patient_perspective": 1.7,
             "relationship": 4.3, "structure_closing": 1.8},
  "emotion_moments": [{"turn": 14, "patient_emotion": "worried", "handled": false,
                       "cues": ["can't afford to be off the bike"], "comment": "You moved on to fever."}],
  "cues": {"handled": 0, "raised": 2},
  "jargon_used": ["dyspnoea", "nocturnal"],
  "cost_usd": 0.0006
}
```

Times are approximate: `vip/patient.py` stamps each history entry with `at` (seconds into the
consultation: when the question arrived, when the reply was ready), and `t_end` is the next entry's time.

### 4.2 Pipeline (`vip/server.py` `App._end`)

The three LLM calls are what makes the report slow; their time grows with how much they write
(`gpt-4o-mini`, measured in `logs/traces.jsonl`):

| Call | Output tokens | Time |
| --- | --- | --- |
| `assess_coverage` (fact check) | 1,250-1,650 | 18-46 s |
| `llm_feedback` (written feedback, needs the fact check) | ~300 | ~7 s |
| `communication_checklist` (ours, needs only the transcript) | ~700 | 10-25 s |

So the checklist call starts **in parallel** with the other two, and only its (instant) scoring waits for
the coverage. The wait is about fact check + feedback (~25 s in a real run), not the sum (~35 s). With
`"stream": true`, `/api/end` streams one event per finished step (`steps`, `step_done`, then `done` with the
results), which drives the progress bar in the React app (`frontend/src/session/ReportProgress.tsx`).
The biggest remaining cost is the fact check's long output (it writes every detail of every fact, said or
not); shortening that is a change to the team's `assess_coverage`.

1. `ask_checklist()` (ours) starts in a worker thread: **one** LLM call, `communication_checklist`,
   temperature 0. It sees the numbered transcript with the patient's **own emotion tags** and the jargon
   hits, but **not** the persona description, so it can't invent feelings the patient never showed.
2. Meanwhile: `coverage()` live estimate → `assess_coverage()` evidence check (team code).
3. `llm_feedback()` written feedback (team code).
4. `score_checklist()` (ours, code only) on the checklist answer, once the coverage is known:
   - checks evidence turns (section 3.1);
   - keeps an emotional moment only if it is on a non-neutral patient turn that a student turn followed,
     takes the emotion from the patient's tag, and keeps only cue phrases the patient really said;
   - adds the code-judged items and computes the group scores.
5. Everything is saved to `logs/results/`. If the checklist call fails, the rest of the results still
   come back and `feedback_note` says so.

`--fixed-feedback` replaces the LLM call with a placeholder (every LLM item `partly`, every emotional
turn not handled), so the whole code path runs without a key. Cost: one extra small call per finished
consultation, well under a cent on `gpt-4o-mini`.

---

## 5. Showing the scoring is reliable

The slide-9 challenge was to show the system works "beyond one lucky demo run". The plan copies the
paper's own method:

1. **Graded sample sessions.** The paper picked 5 videos ranging from excellent to deficient. We write
   3-5 scripted sessions for `asthma_daniel` (excellent / average / poor) in `feedback/samples/`.
2. **Validity check.** Coverage and every group score should rank the sessions in the expected order.
3. **Stability check.** Run the feedback call 5 times per session and report how often each checklist
   item gets the same rating. Low-agreement items get a sharper definition, the same way the paper
   recommends better rater training for unreliable items.
4. **Assessment spot-check.** Compare the coverage result against a hand-labelled version of one session.

---

## 6. Patient evaluation (separate, team code)

Checking the virtual patient itself (over-sharing, invented facts, contradictions, latency) is done by
`scripts/evaluate.py` and `scripts/replay_test.py`. Over-sharing keeps the student's credit (2.2) and only
flags the patient there.

---

## 7. Open decisions

1. Should hand-written cases (`asthma_daniel`, `chest_pain_marcus`) get `importance: key` facts?
2. Is the 75 % threshold for `responds_to_cues` right?
3. Do we show the 1-5 group scores to students, or only the checklist and comments? (The results screen
   doesn't show the `communication` block yet.)

Decided: oversharing keeps the student's credit. Volunteered facts were dropped (the patient never
speaks first).

---

**Reference:** Simmenroth-Nayda A, Heinemann S, Nolte C, Fischer T, Himmel W. *Psychometric properties of
the Calgary Cambridge guides to assess communication skills of undergraduate medical students.*
Int J Med Educ. 2014;5:212-218. doi:10.5116/ijme.5454.c665
