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
