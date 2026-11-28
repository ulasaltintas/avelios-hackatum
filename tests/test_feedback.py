"""Offline tests for the feedback/ package (12-point communication checklist, history conversion, CLI parser).

Run from the repo root:  python -m unittest discover -s tests -v
"""
from __future__ import annotations

import io
import unittest

from feedback.__main__ import parse_script
from feedback.checklist import GROUPS, ITEMS, evaluate_session, section_counts
from feedback.history import to_turns

# Student turns are 1, 3, 5; patient turns 2, 4, 6.
HISTORY = [
    {"role": "doctor", "text": "Hi, I'm Sam, a medical student. What brings you in?", "at": 0.0},
    {"role": "patient", "text": "It's probably nothing, my chest is a bit tight.", "emotion": "embarrassed",
     "revealed": ["chief_complaint"], "at": 4.0},
    {"role": "doctor", "text": "Any nocturnal dyspnoea?", "at": 9.5},
    {"role": "patient", "text": "Honestly I can't afford to miss work —", "emotion": "worried", "revealed": [],
     "interrupted": True, "at": 12.0},
    {"role": "doctor", "text": "That sounds stressful. Tell me more about work.", "at": 15.0},
    {"role": "patient", "text": "I drive a van all day.", "emotion": "neutral", "revealed": ["job"], "at": 18.0},
]
IDS = [item[0] for item in ITEMS]


def answer(**overrides):
    """Every point "yes" citing student turn 1 (throughout points: "yes", nothing cited), then overrides."""
    items = {item_id: {"rating": "yes", "evidence_turns": [1] if rule == "once" else [], "comment": "ok"}
             for item_id, _, _, rule, _, _ in ITEMS}
    items.update(overrides)
    return items


class FakeClient:
    """Stands in for vip.openai_api.OpenAIClient: returns a canned checklist answer."""

    def __init__(self, items=None):
        self.answer = {"items": items or answer()}
        self.calls = []

    def chat_json(self, model, messages, name, schema, temperature=0.7, max_tokens=None):
        self.calls.append({"model": model, "messages": messages, "name": name, "schema": schema})
        return self.answer, {"prompt_tokens": 1000, "completion_tokens": 100}


def by_id(result):
    return {c["id"]: c for c in result["checklist"]}


class HistoryTests(unittest.TestCase):
    def test_to_turns(self):
        turns = to_turns(HISTORY)
        self.assertEqual([1, 2, 3, 4, 5, 6], [t["turn"] for t in turns])
        self.assertEqual(["student", "patient"] * 3, [t["speaker"] for t in turns])
        self.assertEqual((4.0, 9.5), (turns[1]["t_start"], turns[1]["t_end"]))  # t_end = next entry's time
        self.assertEqual(18.0, turns[-1]["t_end"])  # the last turn ends when it starts
        self.assertEqual(["chief_complaint"], turns[1]["facts_revealed"])
        self.assertEqual("embarrassed", turns[1]["patient_emotion"])
        self.assertIsNone(turns[0]["patient_emotion"])
        self.assertTrue(turns[3]["interrupted_by_student"])
        self.assertNotIn("emotional_cue", turns[1])

    def test_old_history_without_timestamps(self):
        turns = to_turns([{"role": "doctor", "text": "Hi"}, {"role": "patient", "text": "Hello"}])
        self.assertEqual((None, None), (turns[0]["t_start"], turns[0]["t_end"]))


class StructureTests(unittest.TestCase):
    def test_twelve_points_in_five_sections(self):
        self.assertEqual(12, len(ITEMS))
        self.assertEqual(set(GROUPS), {item[1] for item in ITEMS})
        self.assertEqual({"plain_language", "respectful"}, {i for i, _, _, rule, _, _ in ITEMS if rule == "throughout"})
        self.assertEqual({"clarifies"}, {i for i, *_, na in ITEMS if na})

    def test_section_counts_leave_out_n_a(self):
        checklist = [{"group": "gathering", "rating": r} for r in ("yes", "no", "n_a")]
        counts = section_counts(checklist)
        self.assertEqual({"yes": 1, "applicable": 2}, counts["gathering"])
        self.assertEqual({"yes": 0, "applicable": 0}, counts["closing"])

    def test_results_carry_labels_and_totals(self):
        result = evaluate_session(None, None, HISTORY, fixed=True)
        self.assertTrue(all(c["label"] for c in result["checklist"]))
        self.assertEqual("Initiating the session", result["group_labels"]["initiating"])
        self.assertEqual(sum(s["applicable"] for s in result["sections"].values()), result["total"]["applicable"])
        self.assertNotIn("emotion_moments", result)
        self.assertNotIn("cues", result)


class ChecklistTests(unittest.TestCase):
    def test_one_strict_call_without_emotions(self):
        client = FakeClient()
        result = evaluate_session(client, "gpt-4o-mini", HISTORY)
        self.assertEqual(1, len(client.calls))
        call = client.calls[0]
        self.assertEqual("communication_checklist", call["name"])
        self.assertEqual(sorted(IDS), sorted(call["schema"]["properties"]["items"]["required"]))
        self.assertNotIn("emotion_moments", call["schema"]["properties"])
        prompt = call["messages"][1]["content"]
        self.assertIn("[2] PATIENT: It's probably nothing", prompt)
        self.assertNotIn("emotion", prompt)  # no emotion tags in the transcript
        self.assertIn("[THROUGHOUT]", call["messages"][0]["content"])
        self.assertGreater(result["cost_usd"], 0)
        self.assertNotIn("fixed", result)

    def test_once_yes_needs_a_student_turn(self):
        items = answer(greets_introduces={"rating": "yes", "evidence_turns": [], "comment": "hi"},
                       timeline={"rating": "yes", "evidence_turns": [2, 99], "comment": "x"},  # patient / unknown
                       empathy={"rating": "yes", "evidence_turns": [5, 5, 2], "comment": "x"},
                       summarises={"rating": "no", "evidence_turns": [3], "comment": "x"})
        result = by_id(evaluate_session(FakeClient(items), "m", HISTORY))
        self.assertEqual("no", result["greets_introduces"]["rating"])
        self.assertEqual("No clear example of this was found in your questions.", result["greets_introduces"]["comment"])
        self.assertEqual("no", result["timeline"]["rating"])
        self.assertEqual([5], result["empathy"]["evidence_turns"])  # deduplicated, patient turn dropped
        self.assertEqual([], result["summarises"]["evidence_turns"])  # a "no" on a once point cites nothing

    def test_a_real_quote_counts_as_evidence(self):
        items = answer(empathy={"rating": "yes", "evidence_turns": [], "comment": "You said, 'That sounds stressful.'"},
                       timeline={"rating": "yes", "evidence_turns": [], "comment": "You said, 'When did it all start?'"})
        result = by_id(evaluate_session(FakeClient(items), "m", HISTORY))
        self.assertEqual(("yes", [5]), (result["empathy"]["rating"], result["empathy"]["evidence_turns"]))
        self.assertEqual("no", result["timeline"]["rating"])  # invented quote: not in any student turn

    def test_throughout_no_needs_a_student_turn(self):
        items = answer(respectful={"rating": "no", "evidence_turns": [], "comment": "judging"})
        self.assertEqual("yes", by_id(evaluate_session(FakeClient(items), "m", HISTORY))["respectful"]["rating"])
        items = answer(respectful={"rating": "no", "evidence_turns": [3], "comment": "judging"})
        item = by_id(evaluate_session(FakeClient(items), "m", HISTORY))["respectful"]
        self.assertEqual(("no", [3]), (item["rating"], item["evidence_turns"]))

    def test_n_a_only_where_allowed(self):
        items = answer(clarifies={"rating": "n_a", "evidence_turns": [], "comment": ""},
                       empathy={"rating": "n_a", "evidence_turns": [], "comment": ""},
                       respectful={"rating": "n_a", "evidence_turns": [], "comment": ""})
        result = by_id(evaluate_session(FakeClient(items), "m", HISTORY))
        self.assertEqual("no", result["empathy"]["rating"])  # once point: n/a isn't allowed -> no
        self.assertEqual("yes", result["respectful"]["rating"])  # throughout point: n/a -> no exception -> yes

    def test_no_vague_answer_is_a_green_pass(self):
        history = [{"role": "doctor", "text": "What brings you in?"},
                   {"role": "patient", "text": "My chest hurts when I climb stairs.", "emotion": "neutral"},
                   {"role": "doctor", "text": "Since when?"}]
        items = answer(clarifies={"rating": "n_a", "evidence_turns": [], "comment": ""})
        item = by_id(evaluate_session(FakeClient(items), "m", history))["clarifies"]
        self.assertEqual("yes", item["rating"])  # didn't come up: a pass, shown green
        self.assertIn("never gave a vague answer", item["comment"])

    def test_a_missed_vague_answer_is_not_a_free_pass(self):
        # turn 2: "It's probably nothing, my chest is a bit tight." -- the model wrongly says "never came up"
        items = answer(clarifies={"rating": "n_a", "evidence_turns": [], "comment": ""})
        item = by_id(evaluate_session(FakeClient(items), "m", HISTORY))["clarifies"]
        self.assertEqual("no", item["rating"])
        self.assertIn("turn 2: 'a bit'", item["comment"])

    def test_jargon_list_overrules_the_model(self):
        result = evaluate_session(FakeClient(), "m", HISTORY)
        item = by_id(result)["plain_language"]
        self.assertEqual(("no", [3]), (item["rating"], item["evidence_turns"]))
        self.assertIn("dyspnoea, nocturnal", item["comment"])
        self.assertEqual(["dyspnoea", "nocturnal"], result["jargon_used"])

    def test_naming_the_diagnosis_is_not_jargon(self):
        history = [{"role": "doctor", "text": "What brings you in?"},
                   {"role": "patient", "text": "Chest pain when I walk.", "emotion": "worried"},
                   {"role": "doctor", "text": "I think this is angina, so we'll do some tests."}]
        item = by_id(evaluate_session(FakeClient(), "m", history, diagnosis_names=["Stable angina", None]))["plain_language"]
        self.assertEqual("yes", item["rating"])  # "angina" is the diagnosis's name
        asked = history + [{"role": "patient", "text": "Okay.", "emotion": "neutral"},
                           {"role": "doctor", "text": "Does the pain radiate? Any dyspnoea?"}]
        result = evaluate_session(FakeClient(), "m", asked, diagnosis_names=["Stable angina", "angina"])
        item = by_id(result)["plain_language"]
        self.assertEqual(("no", [5]), (item["rating"], item["evidence_turns"]))  # asking with jargon still counts
        self.assertEqual(["dyspnoea", "radiate"], result["jargon_used"])

    def test_model_objecting_only_to_the_diagnosis_name_is_overruled(self):
        history = [{"role": "doctor", "text": "What brings you in?"},
                   {"role": "patient", "text": "High blood pressure in his arm.", "emotion": "worried"},
                   {"role": "doctor", "text": "I think he has coarctation of the aorta."}]
        names = ["Coarctation of the aorta", "Coarctation of the aorta"]
        only_name = answer(plain_language={"rating": "no", "evidence_turns": [3],
                                           "comment": "You used the term 'Coarctation of the aorta' without explanation."})
        item = by_id(evaluate_session(FakeClient(only_name), "m", history, diagnosis_names=names))["plain_language"]
        self.assertEqual("yes", item["rating"])
        other = history + [{"role": "patient", "text": "Oh.", "emotion": "worried"},
                           {"role": "doctor", "text": "The aortic gradient explains the blood pressure."}]
        item = by_id(evaluate_session(FakeClient(only_name), "m", other, diagnosis_names=names))["plain_language"]
        self.assertEqual(("no", [5]), (item["rating"], item["evidence_turns"]))  # a different term still counts

    def test_model_terms_count_only_if_they_look_medical(self):
        history = [{"role": "doctor", "text": "Have you tried pastilles or vitamins?"},
                   {"role": "patient", "text": "Yes, lozenges.", "emotion": "neutral"},
                   {"role": "doctor", "text": "Any odd sensations, any formication?"}]
        client = FakeClient(answer(plain_language={"rating": "no", "evidence_turns": [1],
                                                   "comment": "You used 'pastilles'."}))
        client.answer["jargon_terms"] = [{"turn": 1, "term": "pastilles", "plain_words": ""},
                                         {"turn": 1, "term": "vitamins", "plain_words": ""}]
        item = by_id(evaluate_session(client, "m", history[:1]))["plain_language"]
        self.assertEqual(("yes", "You used plain language."), (item["rating"], item["comment"]))
        # a term code doesn't know, flagged by the model, that has a medical root: counts
        client.answer["jargon_terms"] = [{"turn": 3, "term": "neuropathic pain", "plain_words": ""}]
        history[2]["text"] = "Is it neuropathic pain?"
        result = evaluate_session(client, "m", history)
        self.assertEqual(["neuropathic pain"], result["jargon_used"])
        # a quote that isn't in that student turn doesn't count
        client.answer["jargon_terms"] = [{"turn": 1, "term": "neuropathic pain", "plain_words": ""}]
        self.assertEqual([], evaluate_session(client, "m", history[:1])["jargon_used"])

    def test_word_parts_catch_unlisted_jargon(self):
        history = [{"role": "doctor", "text": "Any dysphagia or haematemesis? Any SOB?"}]
        result = evaluate_session(FakeClient(), "m", history)
        self.assertEqual(["SOB", "dysphagia", "haematemesis"], result["jargon_used"])
        history = [{"role": "doctor", "text": "Any arthritis, asthma or diarrhoea? Did you sob?"}]
        self.assertEqual([], evaluate_session(FakeClient(), "m", history)["jargon_used"])

    def test_an_explained_term_is_fine(self):
        history = [{"role": "doctor", "text": "Any dysphagia, I mean trouble swallowing? Any dyspnoea?"}]
        client = FakeClient()
        client.answer["jargon_terms"] = [{"turn": 1, "term": "dysphagia", "plain_words": "trouble swallowing"},
                                         {"turn": 1, "term": "dyspnoea", "plain_words": ""}]
        result = evaluate_session(client, "m", history)
        self.assertEqual(["dyspnoea"], result["jargon_used"])
        # an explanation the student never said doesn't count
        client.answer["jargon_terms"][1]["plain_words"] = "getting out of breath"
        self.assertEqual(["dyspnoea"], evaluate_session(client, "m", history)["jargon_used"])
        # explained in the student's next turn
        history += [{"role": "patient", "text": "Any what?", "emotion": "neutral"},
                    {"role": "doctor", "text": "Sorry, getting out of breath."}]
        item = by_id(evaluate_session(client, "m", history))["plain_language"]
        self.assertEqual("yes", item["rating"])
        self.assertIn("explained the medical terms you used (dysphagia, dyspnoea)", item["comment"])
        # code alone sees "I mean" / "which means" right after the term, without the model's help
        history = [{"role": "doctor", "text": "Any dysphagia, I mean trouble swallowing? Any SOB (short of breath)?"}]
        self.assertEqual([], evaluate_session(FakeClient(), "m", history)["jargon_used"])

    def test_counts(self):
        result = evaluate_session(FakeClient(), "m", HISTORY)  # everything yes except plain language
        self.assertEqual({"yes": 11, "applicable": 12}, result["total"])
        self.assertEqual({"yes": 3, "applicable": 4}, result["sections"]["gathering"])

    def test_fixed_needs_no_client(self):
        result = evaluate_session(None, None, HISTORY, fixed=True)
        self.assertTrue(result["fixed"])
        self.assertEqual(0.0, result["cost_usd"])
        self.assertEqual("yes", by_id(result)["greets_introduces"]["rating"])

    def test_no_student_turns_makes_no_call(self):
        client = FakeClient()
        result = evaluate_session(client, "m", [{"role": "patient", "text": "Hello?", "emotion": "anxious"}])
        self.assertEqual([], client.calls)
        self.assertTrue(all(c["rating"] == "n_a" for c in result["checklist"]))
        self.assertEqual(0, result["total"]["applicable"])


class ScriptTests(unittest.TestCase):
    def test_parse_script(self):
        script = io.StringIO("# comment\n\nS: Hello?\nP(worried): I'm scared.\nP(grumpy): Hm.\nnonsense\nP: Fine.\n")
        history = parse_script(script)
        self.assertEqual(["doctor", "patient", "patient", "patient"], [e["role"] for e in history])
        self.assertEqual(["worried", "neutral", "neutral"], [e["emotion"] for e in history[1:]])  # unknown -> neutral
        self.assertEqual(sorted(e["at"] for e in history), [e["at"] for e in history])
        self.assertEqual(0.0, history[0]["at"])


if __name__ == "__main__":
    unittest.main()


class KeyPointTests(unittest.TestCase):
    CASE = {"facts": [
        {"id": "onset", "category": "presenting complaint", "clinical": "Pain started last night.", "importance": "key"},
        {"id": "deep_breath", "category": "presenting complaint", "clinical": "Worse on a deep breath.", "importance": "key"},
        {"id": "breathless", "category": "presenting complaint", "clinical": "Short of breath.", "importance": "key"},
        {"id": "father_mi", "category": "family history", "clinical": "Father had a heart attack.", "importance": "key"},
        {"id": "job", "category": "social history", "clinical": "Works as a teacher."},
    ], "key_points": [
        {"label": "Breathing: pain on deep breath, short of breath", "fact_ids": ["deep_breath", "breathless"]},
        {"label": "Onset of the pain", "fact_ids": ["onset"]},
    ]}

    def test_points_group_facts_and_take_their_status(self):
        from feedback import coverage
        points = {p["label"]: p for p in coverage(self.CASE, ["onset", "deep_breath"])["key_points"]}
        self.assertEqual("partial", points["Breathing: pain on deep breath, short of breath"]["status"])
        self.assertEqual(["Short of breath."], points["Breathing: pain on deep breath, short of breath"]["missing"])
        breathing = points["Breathing: pain on deep breath, short of breath"]
        self.assertEqual((1, 2), (breathing["found"], breathing["total"]))
        self.assertEqual(["covered", "not_covered"], [f["status"] for f in breathing["facts"]])
        self.assertEqual("covered", points["Onset of the pain"]["status"])
        # a key fact that no saved point mentions becomes its own point; non-key facts never do
        self.assertEqual("not_covered", points["Father had a heart attack."]["status"])
        self.assertEqual(3, len(points))

    def test_without_saved_points_each_key_fact_is_a_point(self):
        from feedback import coverage
        case = {"facts": self.CASE["facts"]}
        self.assertEqual(4, len(coverage(case, [])["key_points"]))


class DiagnosisTests(unittest.TestCase):
    TALK = [
        {"role": "doctor", "text": "What brings you in?"},
        {"role": "patient", "text": "I can't stop wheezing.", "emotion": "worried"},
        {"role": "doctor", "text": "Do you have asthma?"},
        {"role": "patient", "text": "Not that I know of.", "emotion": "neutral"},
        {"role": "doctor", "text": "I think this sounds like asthma, so we'll try an inhaler.", "emotion": None},
    ]

    class Client:
        def __init__(self, answer):
            self.answer, self.calls = answer, []

        def chat_json(self, model, messages, name, schema, temperature=0.7, max_tokens=None):
            self.calls.append(name)
            return self.answer, {"prompt_tokens": 500, "completion_tokens": 50}

    def judge(self, answer, diagnosis="Asthma"):
        from feedback import judge_diagnosis
        return judge_diagnosis(self.Client(answer), "m", diagnosis, self.TALK)

    def test_correct_with_evidence(self):
        result = self.judge({"evidence_turns": [5], "stated": "asthma", "verdict": "correct", "explanation": "you named it."})
        self.assertEqual(("correct", [5]), (result["verdict"], result["evidence_turns"]))
        self.assertEqual("You named it.", result["explanation"])

    def test_forgotten_turn_is_found_from_the_words(self):
        result = self.judge({"evidence_turns": [], "stated": "sounds like asthma", "verdict": "correct", "explanation": "x"})
        self.assertEqual([5], result["evidence_turns"])

    def test_invented_diagnosis_does_not_count(self):
        result = self.judge({"evidence_turns": [], "stated": "a chest infection", "verdict": "partly", "explanation": "x"})
        self.assertEqual(("not_stated", ""), (result["verdict"], result["stated"]))

    def test_a_question_cited_as_evidence_still_needs_a_stated_diagnosis(self):
        result = self.judge({"evidence_turns": [3], "stated": "", "verdict": "correct", "explanation": "x"})
        self.assertEqual("not_stated", result["verdict"])

    def test_no_case_diagnosis_no_check(self):
        self.assertIsNone(self.judge({}, diagnosis=None))

    def test_minimum_conversation_length(self):
        from feedback import MIN_STUDENT_TURNS
        self.assertEqual(3, MIN_STUDENT_TURNS)


class WrittenFeedbackTests(unittest.TestCase):
    """The written feedback must agree with the verified checklist and diagnosis verdict."""

    CASE = {"diagnosis": "Asthma", "facts": [
        {"id": "f1", "category": "presenting", "clinical": "Wheeze at night", "importance": "key"}]}

    def prompt(self, **kwargs):
        from feedback import llm_feedback
        client = FakeClient()
        client.answer = {"strengths": [], "improvements": []}
        llm_feedback(client, "m", self.CASE, DiagnosisTests.TALK, **kwargs)
        system, user = (m["content"] for m in client.calls[0]["messages"])
        return system, user

    def test_checklist_and_verdict_are_in_the_prompt(self):
        checklist = evaluate_session(FakeClient(answer(empathy={"rating": "no", "evidence_turns": [],
                                                                "comment": "You did not respond to her worry."})),
                                     "m", DiagnosisTests.TALK)
        verdict = {"verdict": "partly", "stated": "a chest problem", "evidence_turns": [5]}
        system, user = self.prompt(checklist=checklist, diagnosis_check=verdict)
        failed = user.split("FAILED:")[1].split("\n\n")[0]
        self.assertIn("Showed empathy: You did not respond to her worry.", failed)
        self.assertNotIn("Showed empathy", user.split("PASSED:")[1].split("FAILED:")[0])
        self.assertIn("Never praise a FAILED point", system)
        self.assertIn('"a chest problem": only PARTLY right', user)
        self.assertIn("Do not name the case diagnosis unless the verdict is CORRECT", system)

    def test_without_results_the_prompt_is_unchanged(self):
        system, user = self.prompt()
        self.assertNotIn("checklist", system.lower())
        self.assertNotIn("Communication checklist", user)


class KeyOnlyCoverageTests(unittest.TestCase):
    """assess_coverage(only_key=True): only the key facts are sent and checked; the rest stay live."""

    CASE = {"case_id": "c", "facts": [
        {"id": "k1", "category": "presenting", "clinical": "Wheeze at night", "importance": "key"},
        {"id": "s1", "category": "social", "clinical": "Has a cat", "importance": "supporting"}]}
    TALK = [{"role": "doctor", "text": "When is it worse?"}, {"role": "patient", "text": "I wheeze at night."}]

    def run_check(self, only_key):
        from feedback import assess_coverage
        client = FakeClient()
        client.answer = {"facts": [
            {"id": "k1", "details": [{"detail": "wheeze at night", "said": True, "evidence": "I wheeze at night"}]},
            {"id": "s1", "details": [{"detail": "has a cat", "said": True, "evidence": "I wheeze at night"}]}]}
        assessment, _ = assess_coverage(client, "m", self.CASE, self.TALK, only_key=only_key)
        return assessment, client.calls[0]["messages"][1]["content"]

    def test_only_key_facts_are_sent_and_returned(self):
        assessment, prompt = self.run_check(only_key=True)
        self.assertIn("k1: Wheeze at night", prompt)
        self.assertNotIn("Has a cat", prompt)
        self.assertEqual({"k1"}, set(assessment))
        self.assertEqual("covered", assessment["k1"]["status"])

    def test_default_still_checks_every_fact(self):  # the team's scripts (replay_test.py) are unchanged
        assessment, prompt = self.run_check(only_key=False)
        self.assertIn("Has a cat", prompt)
        self.assertEqual({"k1", "s1"}, set(assessment))


class EvidenceCheckTests(unittest.TestCase):
    def test_a_stray_word_far_away_does_not_spoil_a_close_quote(self):
        from feedback import quote_found
        line = "Just, she becomes pale sometimes and has episodes where she gets a bit blue."
        self.assertTrue(quote_found("she has episodes where she gets a bit blue", [line]))
        self.assertFalse(quote_found("she has episodes where she gets a bit blue three days", [line]))

    def test_a_number_or_duration_needs_one_in_the_quote(self):
        from feedback import assess_coverage
        case = {"case_id": "c", "facts": [
            {"id": "onset", "category": "presenting", "clinical": "Cough started three days ago", "importance": "key",
             "lay": "It started three days ago."}]}
        talk = [{"role": "doctor", "text": "What brings you in?"}, {"role": "patient", "text": "I've had some cough lately."}]
        client = FakeClient()
        client.answer = {"facts": [{"id": "onset", "details": [
            {"detail": "cough started three days ago", "said": True, "evidence": "I've had some cough lately."}]}]}
        assessment, _ = assess_coverage(client, "m", case, talk, only_key=True)
        self.assertEqual("not_covered", assessment["onset"]["status"])
        self.assertIn('meaning: "It started three days ago."', client.calls[0]["messages"][1]["content"])


class TrySayingTests(unittest.TestCase):
    def test_one_example_per_improvement_without_quotes(self):
        from feedback import llm_feedback
        client = FakeClient()
        client.answer = {"strengths": ["s"], "improvements": ["a", "b", "c"], "try_saying": ['"What worries you most?"']}
        out = llm_feedback(client, "m", WrittenFeedbackTests.CASE, DiagnosisTests.TALK)["feedback"]
        self.assertEqual(["What worries you most?", "", ""], out["try_saying"])
        self.assertIn("try_saying", client.calls[0]["messages"][0]["content"])

    def test_the_example_is_not_repeated_in_the_improvement(self):
        from feedback.written import without_example
        text = "You didn't ask what the patient thinks. Next time, try asking, 'What do you think might be causing this?'."
        self.assertEqual("You didn't ask what the patient thinks.",
                         without_example(text, "What do you think might be causing this?"))
        self.assertEqual(text, without_example(text, ""))
        only = "Try asking, 'What worries you most?'"
        self.assertEqual(only, without_example(only, "What worries you most?"))  # never left empty

    def test_quotes_with_apostrophes_or_several_sentences_are_removed(self):
        from feedback.written import without_example
        hi = "Hi, I'm Alex, one of the medical students. How can I help you today?"
        text = f"You didn't greet the patient. Next time, start with something like, '{hi}'. It builds rapport."
        self.assertEqual("You didn't greet the patient. It builds rapport.", without_example(text, hi))
        cough = "Can you describe the cough? Is it dry, or are you bringing up any mucus?"
        text = f"You missed the cough's features. Next time, you could ask, “{cough}”"
        self.assertEqual("You missed the cough's features.", without_example(text, cough))
        other = "You didn't ask about the patient's worries. Next time, ask: 'What worries you?'"
        self.assertEqual(other, without_example(other, "Have you noticed any changes in your breathing?"))
