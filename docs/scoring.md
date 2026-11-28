# Scoring design: session feedback

How `session_log.py` turns a practice conversation into feedback for the student.

| Part                                                                                        | Status                                                           |
| ------------------------------------------------------------------------------------------- | ---------------------------------------------------------------- |
| Turn history + per-turn labels (`facts_revealed`, `patient_emotion`, `emotional_cue`) | Implemented                                                      |
| History coverage (section 2)                                                                | Implemented, incl. volunteered facts; other refinements in 2.5 are proposed |
| Communication checklist + code-computed scores (sections 3-4)                               | **Proposed**: today the LLM gives five 1-5 scores directly |
| Patient-behaviour evaluation (section 6)                                                    | Out of scope here; data is ready for it                          |

---

## 1. What we evaluate, and what we don't

There are three separate questions. This doc covers A and B.

|                              | Question                                                                                | Method                                                       |
| ---------------------------- | --------------------------------------------------------------------------------------- | ------------------------------------------------------------ |
| **A. History content** | Which facts of the case did the student find out?                                       | **Code**: compare labelled turns against the case file |
| **B. Communication**   | *How* did the student run the interview?                                              | **LLM fills a checklist, code computes the scores**    |
| C. Patient quality           | Did our virtual patient behave correctly (no invented facts, revealed only when asked)? | Separate evaluation (section 6)                              |

**Design rule:** code computes every score. The LLM only does what code can't: label turns and answer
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

> **A fact is covered when the patient actually says it, fully or in part and in any wording, in at
> least one patient turn of the conversation.**

How this is detected:

1. After every patient turn, a small background LLM call (`_annotate`) reads the student's last question
   and the patient's reply. It returns `facts_revealed`: the fact IDs that this reply conveys.
2. Its output is limited by a strict JSON schema to **this case's fact IDs**, so it cannot invent
   facts. Unknown IDs are also filtered out in code.
3. `coverage()` takes the union of `facts_revealed` over all turns. A fact is covered if any turn
   contains it. Repeating a fact doesn't count twice.

**Volunteered facts (implemented).** Facts revealed in patient turns *before the student's first turn*
(in practice, the opening line) are marked `volunteered`. They are removed from both the found count
**and** the total, so they neither help nor hurt the score. Real patients volunteer their main complaint
too, and finding out why they came isn't the skill being tested. Without this, every student loses the
same 1-2 facts for nothing. Volunteered facts are still listed in the report, so the student sees what the
patient told them.

Case authors: the opening line should only hint at the complaint. Keep details that the student should
dig for (duration, character, triggers) as separate facts, so they stay in the score.

Facts the patient **overshares later**, without being asked, still count as found for the student: the
patient did reveal them. They are flagged separately as a patient-behaviour issue (section 6).

We measure what the **patient revealed**, not what the student asked. That is intentional:

| Situation                                                                        | Covered?                                             | Why                                                                                                                      |
| -------------------------------------------------------------------------------- | ---------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------ |
| Student: "Anything make it worse?" Patient: "Cycling, and cold mornings."        | `triggers_exercise` yes, `triggers_cold_air` yes | Both conveyed                                                                                                            |
| Student asks about pets; patient: "My girlfriend got a cat, it's worse at hers." | `triggers_cat` yes                                 | Conveyed                                                                                                                 |
| Student never asks about pets                                                    | `triggers_cat` **no**                        | The downplayer never volunteers it. Finding it is the skill                                                              |
| Student: "Any medication?" Patient (downplayer): "Nothing special."              | `medication` **no**                          | The student asked, but didn't follow up. The borrowed inhaler is only found by probing, which is the intended difficulty |
| Student: "Any fever?" Patient: "Not now."                                        | `no_fever` **yes**                           | Pertinent negatives are facts too (category "negatives")                                                                 |
| Patient: "I wake up coughing at night"                                           | `night_symptoms` yes (maybe `cough` partly)      | Partial reveals count                                                                                                    |
| Opening line, before any question: "I've been having trouble breathing lately."  | `chief_complaint` **volunteered**                    | Listed for the student, but left out of both the count and the total                                                    |
| Student asks about fever; patient adds unprompted: "...and my mum has asthma."   | `no_fever` yes, `family_history` yes                 | Oversharing still counts for the student; flagged as a patient issue (section 6)                                        |

### 2.3 Output

```json
"coverage": {
  "elicited": 9, "total": 25, "percent": 36,
  "volunteered": ["chief_complaint"],
  "by_category": {
    "presenting complaint": {"elicited": ["onset", "triggers_exercise", "..."], "missed": ["triggers_cat", "..."],
                             "volunteered": ["chief_complaint"]},
    "medication": {"elicited": [], "missed": ["medication"], "volunteered": []}
  }
}
```

`total` is the number of case facts minus the volunteered ones (26 − 1 = 25 here).

`session.symptoms` lists the clinical text of the covered *presenting complaint* facts. That's the list of
symptoms the student found out.

### 2.4 Worked example

`samples/asthma_daniel_session.txt` is designed so that `chief_complaint` is volunteered in the opening
line and about 9 of the remaining 25 facts are covered, including onset, exercise and cold-air triggers, night symptoms, smoking, occupation impact, concern, no fever and
family history. The missed facts should include the cat trigger, medication (the borrowed inhaler),
childhood history, eczema, hay fever, drug allergies, alcohol and expectation. Running
`python session_log.py --simulate < samples/asthma_daniel_session.txt` and checking against this list is
our quick test that coverage works.

### 2.5 Known weaknesses and proposed fixes

| Weakness                                                                                                              | Proposed fix                                                                                                                                                        |
| --------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **The opening line gets credit.** The patient's greeting can reveal the main complaint before any question.     | **Decided:** mark those facts `volunteered` and remove them from both the count and the total (section 2.2). They stay listed in the report.                    |
| **Every fact weighs the same.** "No operations" counts as much as "borrowed a blue inhaler".                    | Add an optional `"key": true` flag to case facts and report key facts separately: `key: 7/12`. If no facts are flagged, every fact counts as key.               |
| **Partial reveals count as full.** "Trouble breathing" partly reveals `chief_complaint` (3 weeks, whistling). | Accept this for now (lenient). Later the labeller could return `partial` vs `full`, and partial would earn half credit.                                         |
| **Labeller mistakes.** The LLM can miss a fact or over-label one.                                               | Temperature 0, strict ID enum, and the stability check in section 5. The patient's own fact list is the reference, so mistakes can be spotted by eye in the report. |
| **Patient over-sharing.** If our patient leaks a fact unasked, the student is credited.                          | **Decided:** keep the credit, since the patient did reveal it. Flag it separately as a patient-behaviour issue (section 6), detectable from the same labels.        |

---

## 3. Communication checklist (proposed)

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
Otherwise it is downgraded to `not_done`.

### 3.2 Items

Method: **LLM** = judged by the feedback call; **code** = computed from the data we already collect.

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
| `understandable_language` | Uses easily understood questions    | code + LLM | No jargon; a hit on the jargon list ("dyspnoea", "nocturnal"...) caps the item at `partly` unless the student explains the term |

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

## 4. From checklist to scores (proposed)

All of this is plain code, so the same checklist always gives the same scores.

```
group_score = 1 + 4 × mean(values of the group's items, ignoring n_a)    → 1.0 … 5.0, one decimal
              null if every item in the group is n_a
```

What the student sees:

| Score                                                                                                                                                | Source              |
| ---------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------- |
| **History coverage** `38 %` (and key facts `7/12` once flagged)                                                                            | Section 2           |
| **Emotional cues handled** `1/3`                                                                                                             | `emotion_moments` |
| **Opening**, **Gathering information**, **Patient perspective**, **Relationship**, **Structure and closing**, each 1-5 | Checklist           |

**There is deliberately no overall score.** The paper warns that summing C-CG items into one number
is misleading because the scales don't form one coherent concept. Its factor analysis found separate
dimensions (patient orientation, structure, formal aspects, opening). The groups above follow the C-CG
sections. Structure and closing are merged because they load on the same factor in the paper.

### 4.1 Proposed `performance_eval` shape

```json
"performance_eval": {
  "coverage": { "...": "section 2.3" },
  "checklist": [
    {"id": "introduces_self_role", "group": "opening", "rating": "done", "evidence_turns": [2],
     "comment": "You gave your name and role."},
    {"id": "responds_to_cues", "group": "patient_perspective", "rating": "not_done", "evidence_turns": [],
     "comment": "Computed: 0 of 1 emotional cues handled."}
  ],
  "scores": {
    "opening": 3.7, "gathering_information": 3.3, "patient_perspective": 1.7,
    "relationship": 4.3, "structure_closing": 1.8
  },
  "emotion_moments": [
    {"turn": 15, "patient_emotion": "worried", "handled": false,
     "comment": "\"I can't afford to be off the bike\": you moved on to fever."}
  ],
  "strengths": ["..."],
  "improvements": ["..."],
  "feedback": "..."
}
```

### 4.2 Pipeline

1. **During the session**: one labelling call per patient turn (implemented).
2. **At the end**:
   1. Code computes coverage, the jargon hits and the code-judged items.
   2. **One** feedback LLM call returns the LLM-judged checklist items, the `emotion_moments` judgements and
      the written feedback. It gets the facts code has already worked out (coverage, missed facts) so its
      comments are consistent with them.
   3. Code validates the evidence, merges in the code-judged items and computes the group scores.
3. `--fixed-feedback` returns a fixed result in the same shape, with no LLM call.

Cost stays at about one labelling call per patient turn plus one feedback call on `gpt-4o-mini`, so under a
cent per session.

---

## 5. Showing the scoring is reliable

The slide-9 challenge was to show the system works "beyond one lucky demo run". The plan copies the
paper's own method:

1. **Graded sample sessions.** The paper picked 5 videos ranging from excellent to deficient. We write
   3-5 scripted sessions for `asthma_daniel` (excellent / average / poor) in `samples/`.
2. **Validity check.** Coverage and every group score should rank the sessions in the expected order.
3. **Stability check.** Run the feedback call 5 times per session and report how often each checklist
   item gets the same rating. Low-agreement items get a sharper definition, the same way the paper
   recommends better rater training for unreliable items.
4. **Labeller spot-check.** Compare `facts_revealed` against a hand-labelled version of one session.

---

## 6. Patient evaluation (separate, data already available)

The same turn labels let us check the virtual patient, not the student:

- **Over-sharing:** facts revealed in a turn whose question didn't ask for them. The student keeps the
  credit (2.2); this only flags the patient.
- **Invented facts:** patient turns that claim symptoms or history but have no `facts_revealed`. These are
  candidates for a human or LLM check.
- **Consistency:** the same fact revealed with different details at different turns.

This belongs to the patient-engine evaluation and is listed here so the two efforts reuse one data format.

---

## 7. Open decisions

1. Should we flag key facts in case files, and who flags them for generated cases?
2. Is the 75 % threshold for `responds_to_cues` right?
3. Do we show the 1-5 group scores to students, or only the checklist and comments?

Decided: opening-line facts are `volunteered` and left out of the score (2.2); oversharing keeps the
student's credit and is flagged as a patient issue (2.5, 6).

---

**Reference:** Simmenroth-Nayda A, Heinemann S, Nolte C, Fischer T, Himmel W. *Psychometric properties of
the Calgary Cambridge guides to assess communication skills of undergraduate medical students.*
Int J Med Educ. 2014;5:212-218. doi:10.5116/ijme.5454.c665
