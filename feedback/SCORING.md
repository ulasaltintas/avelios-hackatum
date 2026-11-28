# Scoring design: session feedback

How the `feedback/` package turns a finished consultation into feedback for the student.

| Part | Where | Status |
| --- | --- | --- |
| Fact coverage, checked against the transcript (section 2) | `feedback/coverage.py` (team code, moved from `vip/feedback.py`) | Implemented |
| Written feedback (strengths, improvements, history write-up) | `feedback/written.py` (team code, moved) | Implemented |
| Communication checklist + code-computed scores (sections 3-4) | `feedback/checklist.py` | Implemented |
| Turn history in our format (`turn`, `t_start`/`t_end`, `facts_revealed`, `patient_emotion`...) | `feedback/history.py` | Implemented |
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
2. **At the end:** `assess_coverage()` makes one LLM call that splits each fact into its details
   ("non-smoker, 1-2 drinks a week" = 2 details) and says for each detail whether the patient said it,
   **with a quote**. Code then checks every quote against what the patient really said
   (`evidence_ok`, `quote_found`): an invented or off-topic quote doesn't count. The app calls it with
   `only_key=True`: only the **key facts** are checked (what the results screen and PDF show, ~4 per case
   instead of ~28), and the other facts keep the live estimate. Without the flag (the default, used by
   `scripts/replay_test.py`) every fact is checked.

   Each fact is sent with its **meaning** (the case's `lay` answer). 347 of the 2,041 key facts have a label
   that is only a topic ("onset of discomfort", "severity of discomfort"); without the answer ("a couple of
   hours", "seven out of ten") the model guessed. Example (Joe, chest pain): the onset quote was given to
   "acute onset chest discomfort", so "onset" showed ✗, and "it's just kind of there" counted as the 7/10
   severity, in 3 of 3 runs; with the meaning, both are right in 3 of 3. Two more code checks:
   - a detail with a number or time ("started three days ago", "7/10") needs a number or time in its quote
     ("I've had some cough lately" does not show when it started);
   - the quote matcher ignores a stray word matched far away (one extra "she" earlier in the line used to
     reject an almost exact quote).

   **What the screen shows for each key fact** is its `key_label`, written from the patient's answer by
   `scripts/mark_key_facts.py --relabel` (gpt-4.1): "Onset: a couple of hours ago", "Severity: 7/10" instead
   of "onset of discomfort", "severity of discomfort". Labels may not overlap ("Chest discomfort", not
   "Chest discomfort: acute onset" next to an onset fact), and code rejects a label with a number or time
   not in the case (26 of 2,032 kept their old text). Key facts that said the same thing ("duration of
   fever" and "onset of fever") were removed as duplicates (9; marked `key_duplicate_of`) and the key points
   regrouped.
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

## 3. Communication checklist: 12 Calgary-Cambridge points (implemented: `feedback/checklist.py`)

The Calgary-Cambridge guide is what German medical schools teach and assess with (the Göttingen study,
Simmenroth-Nayda et al. 2014, used its 28-item version with simulated patients). We keep its sections but
only the points that matter in a voice-only history, and give each one a clear yes/no rule, the way the
SEGUE framework does. Emotional cues are not scored separately; empathy (point 9) covers the core.

**Rules** (printed in the prompt and enforced in code):
- **once**: "yes" if the student did it at least once. A "yes" must cite a student turn.
- **throughout**: "no" if there was even one exception. A "no" must cite the turn where it happened.
- **n/a** only where a point allows it (point 6, when the patient never gave a vague answer).

| Section | # | Point | "Yes" means | Rule |
| --- | --- | --- | --- | --- |
| Initiating the session | 1 | Greeted and introduced yourself | Says hello **and** gives name and role | once |
| | 2 | Opened with an open question | "What brings you in today?" | once |
| | 3 | Asked about other problems | Asks if anything **else** is bothering them (not more about the same problem) | once |
| Gathering information | 4 | Open before closed questions | The main complaint starts open before specific questions | once |
| | 5 | Established the timeline | Asks when it started or how it changed | once |
| | 6 | Clarified vague answers | Follows up a vague patient answer; n/a if there was none | once |
| | 7 | Used plain language | No unexplained jargon in questions and explanations; **naming the diagnosis is fine** | throughout |
| Patient's perspective | 8 | Asked about ideas, concerns or expectations | What they think it is, what worries them, what they hope for | once |
| | 9 | Showed empathy | Names or validates a feeling at least once | once |
| Building the relationship | 10 | Respectful and non-judgemental | No dismissive or judging remark | throughout |
| Structure and closing | 11 | Summarised | Repeats the patient's information back (thanks is not a summary) | once |
| | 12 | Closed the consultation | **Both**: asks "anything else?" **and** says what happens next | once |

**Checks in code** (`_validate`, `score_checklist`):
- a "yes" (once) with no student turn cited becomes "no", with the comment "No clear example of this was
  found in your questions." (the model's unsupported comment is dropped);
- if the model quotes the student but forgets the turn number, the quote is looked up in the student's
  turns and counts as evidence only if it is really there;
- n/a on point 6 (no vague answer came up) counts as a pass, shown green with "In this conversation, the
  patient never gave a vague answer."; n/a on any other point falls back to the rule's default;
- point 7 is decided by code. `vip/jargon.py` finds jargon in three layers: a list of terms with no telltale
  word part (sputum, syncope, radiate), Greek and Latin word parts that catch unlisted terms (`-itis`,
  `-algia`, `-phagia`, `-megaly`, `dys-`, `tachy-`, `haem-`, `hyper-`/`hypo-` + a body root, ...), and an
  allow list of words with those parts that most people know (arthritis, diarrhoea, osteoporosis,
  diagnosis). Abbreviations (SOB, LOC, PMH) count in capitals only. The model adds its `jargon_terms`,
  which count only if the term really is in that student turn and looks medical (`looks_medical`: a
  medical root such as cardi-, gastr-, neur-), so everyday words it over-flags ("pastilles", "vitamins")
  never count. A term is fine if the student explained it ("any dysphagia, I mean trouble swallowing?"),
  seen by code from "I mean", "which means", "(" right after it, or by the model's `plain_words`, which
  must really be in that student turn or their next one. Terms in a diagnosis name (the case diagnosis,
  or what the student told the patient) are not jargon: naming the diagnosis is fine, using medical
  terms to ask or explain ("any dyspnoea?") is not. A model "no" that names no such term is overruled.
  Checked on the 15,836 lay patient answers: every term it finds there is real jargon.

**Score**: "yes" answers per section and in total, always out of 12 (e.g. **6 of 12**). No 1-5
numbers and no overall grade beyond that count.

**Accuracy notes from real runs** (sample conversation, `gpt-4o-mini`): before the definitions said what
does NOT count, the model accepted similar-sounding questions ("anything that makes it worse?" as asking
about other problems, "thanks, that's everything" as a summary). With the negative examples and "when in
doubt, answer no", the sample is graded as designed (6 of 12). Point 6 can still be generous when the
student only rephrases their own question.

## 4. Output and pipeline

### 4.1 Output

`/api/end` returns, and `logs/results/*.json` saves, a `communication` block next to the team's
`coverage` and `feedback`:

```json
"communication": {
  "turns": [{"turn": 1, "speaker": "student", "t_start": 0.0, "t_end": 6.0, "text": "...",
             "facts_revealed": [], "patient_emotion": null, "interrupted_by_student": false}],
  "checklist": [
    {"id": "greets_introduces", "label": "Greeted and introduced yourself", "group": "initiating",
     "rule": "once", "rating": "yes", "evidence_turns": [1], "comment": "You said, 'Hello, I'm Peter...'"},
    {"id": "plain_language", "label": "Used plain language", "group": "gathering", "rule": "throughout",
     "rating": "no", "evidence_turns": [7], "comment": "You used medical terms without explaining them: dyspnoea."}
  ],
  "sections": {"initiating": {"yes": 2, "applicable": 3}, "gathering": {"yes": 3, "applicable": 4}, "...": "..."},
  "total": {"yes": 6, "applicable": 12},
  "group_labels": {"initiating": "Initiating the session", "...": "..."},
  "jargon_used": ["dyspnoea", "nocturnal"],
  "cost_usd": 0.0005
}
```

### 4.2 Pipeline (`vip/server.py` `App._end`)

The three LLM calls are what makes the report slow; their time grows with how much they write
(`gpt-4o-mini`, measured in `logs/traces.jsonl`):

| Call | Output tokens | Time |
| --- | --- | --- |
| `assess_coverage` (fact check, key facts only) | ~150-300 | ~2-5 s (all facts: 1,250-1,650, 7-46 s) |
| `llm_feedback` (written feedback, runs last) | ~300 | ~7 s |
| `communication_checklist` (ours, needs only the transcript) | ~400 (12 points) | ~5-15 s |
| `diagnosis_check` (ours, needs only the transcript) | ~60 | ~2 s |

The checklist and the diagnosis check start **in parallel** with the fact check and normally finish before
it. The written feedback runs **last**, because it reads all three verified results (see below). The wait is
about the slowest parallel call (now usually the checklist, ~5-15 s) + feedback (~7 s), not the sum. With
`"stream": true`, `/api/end` streams one event per finished step (`steps`, `step_done`, then `done` with the
results), which drives the progress bar in the React app (`frontend/src/session/ReportProgress.tsx`).

Checking only the key facts used to be the biggest delay: the model wrote every detail of every fact, said
or not. Compared on 6 saved conversations (26 key facts, gpt-4o-mini): every key fact got the **same**
status with both versions (including a "partial"), and the check took 1.5-5 s instead of 2-20 s, at about
a quarter of the cost.

1. `ask_checklist()` and `judge_diagnosis()` (ours) start in worker threads, temperature 0, on the numbered
   transcript only (no persona description, no emotion tags).
2. Meanwhile: `coverage()` live estimate → `assess_coverage(only_key=True)` evidence check of the key
   facts, merged over the live estimate for the other facts.
3. `score_checklist()` (ours, code only): applies the rules and checks above and counts the "yes" answers.
4. `llm_feedback()` written feedback, given the verified results so it **agrees with the checklist**:
   - it sees the fact statuses, the PASSED / FAILED points with their comments, and the diagnosis verdict;
   - strengths come only from PASSED points, uncovered facts or a correct diagnosis; a FAILED point is never
     praised, not even partly;
   - improvements come mainly from FAILED points and missed key facts, each with a sentence to try next time;
   - "throughout" points (plain language, respectful) pass because nothing went wrong, so they are sent
     without a quote (otherwise the model "proved" plain language by quoting the diagnosis name);
     not-applicable points are not sent as strengths;
   - the case diagnosis is not named unless the student got it right (the results page hides it).
   Checked on a real case (Ali, empathy ✗): before, "You demonstrated empathy…"; after, in 3 of 3 runs,
   every strength was a ✓ point and every improvement a ✗ point.
5. Everything is saved to `logs/results/`. If a call fails, the rest of the results still come back and
   `feedback_note` says so.

`--fixed-feedback` replaces the LLM call with a placeholder (every point "yes", citing the first student
turn), so the whole code path runs without a key. Cost: one extra small call per finished
consultation, well under a cent on `gpt-4o-mini`.

---

### 4.3 Diagnosis check and minimum length

- **Did the student tell the patient the right diagnosis?** (`feedback/diagnosis.py`) One small LLM call, in
  parallel with the checklist, reads the transcript and the case diagnosis and answers: what the student told
  the patient (in their words), and a verdict: correct / partly / incorrect / not given. Questions ("Do you
  have asthma?") don't count. Code checks the evidence: what the student "said" must be in one of their turns,
  otherwise the verdict is "not given". Shown as the "Your diagnosis" card; the case diagnosis itself stays
  behind the reveal button.
- **Too little conversation:** with fewer than 3 student questions (`feedback.MIN_STUDENT_TURNS`) there is no
  evaluation and no LLM call: the results screen says "Too little conversation to give feedback" instead of
  showing scores, and the PDF has no feedback pages.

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
2. Score history on key facts only (with a check per history section) instead of all facts? Fareez cases
   need key facts marked first (see the disease reference in `reference/textbook_symptoms.json`).

Decided: oversharing keeps the student's credit. Volunteered facts were dropped (the patient never
speaks first). Communication uses the 12-point Calgary-Cambridge yes/no checklist; emotional cues are not
scored or shown separately.

---

**Reference:** Simmenroth-Nayda A, Heinemann S, Nolte C, Fischer T, Himmel W. *Psychometric properties of
the Calgary Cambridge guides to assess communication skills of undergraduate medical students.*
Int J Med Educ. 2014;5:212-218. doi:10.5116/ijme.5454.c665
