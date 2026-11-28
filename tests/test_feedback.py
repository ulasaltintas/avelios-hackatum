"""Offline tests for the feedback/ package (communication checklist, history conversion, CLI script parser).

Run from the repo root:  python -m unittest discover -s tests -v
"""
from __future__ import annotations

import io
import unittest

from feedback.__main__ import parse_script
from feedback.checklist import ITEMS, LLM_ITEMS, evaluate_session, group_scores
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
COVERAGE = {"categories": [{"category": "ideas, concerns, expectations",
                            "found": [{"id": "concern"}], "partial": [], "missed": [{"id": "expectation"}]}]}


class FakeClient:
    """Stands in for vip.openai_api.OpenAIClient: returns a canned checklist answer."""

    def __init__(self, items=None, moments=None):
        self.answer = {"items": items or {i: {"rating": "done", "evidence_turns": [1], "comment": "ok"}
                                          for i, *_ in LLM_ITEMS},
                       "emotion_moments": moments or []}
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
        self.assertEqual([], turns[1]["emotional_cue"])

    def test_old_history_without_timestamps(self):
        turns = to_turns([{"role": "doctor", "text": "Hi"}, {"role": "patient", "text": "Hello"}])
        self.assertEqual((None, None), (turns[0]["t_start"], turns[0]["t_end"]))


class ScoreTests(unittest.TestCase):
    def test_group_scores(self):
        checklist = [{"group": "opening", "rating": r} for r in ("done", "partly", "not_done", "n_a")]
        checklist += [{"group": "relationship", "rating": "n_a"}]
        scores = group_scores(checklist)
        self.assertEqual(3.0, scores["opening"])  # 1 + 4 * mean(1, 0.5, 0); n_a left out
        self.assertIsNone(scores["relationship"])  # every item n_a
        self.assertIsNone(scores["structure_closing"])  # no items at all

    def test_22_items_and_llm_items(self):
        self.assertEqual(22, len(ITEMS))
        self.assertEqual({"explores_ideas_concerns", "responds_to_cues"},
                         {i for i, _, method, _ in ITEMS if method == "code"})

    def test_results_carry_labels_for_the_screen(self):
        result = evaluate_session(None, None, HISTORY, COVERAGE, fixed=True)
        self.assertTrue(all(c["label"] for c in result["checklist"]))
        self.assertEqual("Opening", result["group_labels"]["opening"])


class ChecklistTests(unittest.TestCase):
    def test_one_strict_call_without_persona_text(self):
        client = FakeClient()
        result = evaluate_session(client, "gpt-4o-mini", HISTORY, COVERAGE)
        self.assertEqual(1, len(client.calls))
        call = client.calls[0]
        self.assertEqual("communication_checklist", call["name"])
        self.assertEqual(sorted(i for i, *_ in LLM_ITEMS), sorted(call["schema"]["properties"]["items"]["required"]))
        prompt = call["messages"][1]["content"]
        self.assertIn("[2] PATIENT: It's probably nothing", prompt)
        self.assertIn("(emotion: embarrassed)", prompt)
        self.assertIn("dyspnoea, nocturnal", prompt)  # the jargon hits are passed on
        self.assertGreater(result["cost_usd"], 0)
        self.assertNotIn("fixed", result)

    def test_evidence_must_be_a_student_turn(self):
        items = {i: {"rating": "done", "evidence_turns": [1], "comment": "ok"} for i, *_ in LLM_ITEMS}
        items["greets_patient"] = {"rating": "done", "evidence_turns": [], "comment": "hi"}
        items["signposting"] = {"rating": "partly", "evidence_turns": [2, 99], "comment": "x"}  # patient / unknown
        items["facilitates"] = {"rating": "not_done", "evidence_turns": [3], "comment": "x"}
        items["establishes_dates"] = {"rating": "done", "evidence_turns": [5, 5, 2], "comment": "x"}
        result = by_id(evaluate_session(FakeClient(items), "m", HISTORY, COVERAGE))
        self.assertEqual("not_done", result["greets_patient"]["rating"])
        self.assertIn("Not counted: no example", result["greets_patient"]["comment"])
        self.assertEqual("not_done", result["signposting"]["rating"])
        self.assertEqual([], result["facilitates"]["evidence_turns"])  # not_done keeps no evidence
        self.assertEqual([5], result["establishes_dates"]["evidence_turns"])  # deduplicated, patient turn dropped

    def test_emotion_moments_are_checked(self):
        moments = [
            {"turn": 2, "handled": False, "cues": ["probably nothing", "invented words"], "comment": "a"},
            {"turn": 2, "handled": True, "cues": [], "comment": "duplicate"},
            {"turn": 4, "handled": True, "cues": ["can't afford to miss work"], "comment": "b"},
            {"turn": 6, "handled": False, "cues": [], "comment": "neutral turn"},
            {"turn": 3, "handled": False, "cues": [], "comment": "student turn"},
        ]
        result = evaluate_session(FakeClient(moments=moments), "m", HISTORY, COVERAGE)
        kept = result["emotion_moments"]
        self.assertEqual([2, 4], [m["turn"] for m in kept])
        self.assertEqual("embarrassed", kept[0]["patient_emotion"])  # the patient's own tag
        self.assertEqual(["probably nothing"], kept[0]["cues"])  # invented cue dropped
        self.assertEqual(["probably nothing"], result["turns"][1]["emotional_cue"])  # written into the turn
        self.assertEqual({"handled": 1, "raised": 2}, result["cues"])
        cues = by_id(result)["responds_to_cues"]
        self.assertEqual("partly", cues["rating"])  # 1 of 2 < 75 %
        self.assertEqual([5], cues["evidence_turns"])  # the student turn after the handled moment

    def test_moment_on_the_last_patient_turn_is_dropped(self):
        history = HISTORY[:4]  # ends on the worried patient turn: the student never got to answer it
        result = evaluate_session(FakeClient(moments=[{"turn": 4, "handled": False, "cues": [], "comment": ""}]),
                                  "m", history, COVERAGE)
        self.assertEqual([], result["emotion_moments"])

    def test_code_judged_items(self):
        result = by_id(evaluate_session(FakeClient(), "m", HISTORY, COVERAGE))
        self.assertEqual("partly", result["understandable_language"]["rating"])  # jargon caps "done"
        self.assertIn("dyspnoea, nocturnal", result["understandable_language"]["comment"])
        self.assertEqual("partly", result["explores_ideas_concerns"]["rating"])  # 1 of 2 ICE facts found
        self.assertEqual("done", result["listens_attentively"]["rating"])  # 1 cut-off is below the cap
        self.assertEqual("n_a", result["responds_to_cues"]["rating"])  # no moments returned

    def test_many_interruptions_cap_listening(self):
        history = []
        for n in range(3):
            history += [{"role": "doctor", "text": f"Question {n}?"},
                        {"role": "patient", "text": "Well —", "emotion": "neutral", "interrupted": True}]
        history.append({"role": "doctor", "text": "Okay."})
        item = by_id(evaluate_session(FakeClient(), "m", history))["listens_attentively"]
        self.assertEqual("partly", item["rating"])
        self.assertIn("cut the patient off 3 times", item["comment"])

    def test_ice_item_without_ice_facts(self):
        self.assertEqual("n_a", by_id(evaluate_session(FakeClient(), "m", HISTORY, None))["explores_ideas_concerns"]["rating"])

    def test_fixed_needs_no_client(self):
        result = evaluate_session(None, None, HISTORY, COVERAGE, fixed=True)
        self.assertTrue(result["fixed"])
        self.assertEqual(0.0, result["cost_usd"])
        self.assertEqual("partly", by_id(result)["greets_patient"]["rating"])
        self.assertEqual([2, 4], [m["turn"] for m in result["emotion_moments"]])  # emotional turns, not handled
        self.assertEqual("not_done", by_id(result)["responds_to_cues"]["rating"])

    def test_no_student_turns_makes_no_call(self):
        client = FakeClient()
        result = evaluate_session(client, "m", [{"role": "patient", "text": "Hello?", "emotion": "anxious"}])
        self.assertEqual([], client.calls)
        self.assertTrue(all(c["rating"] == "n_a" for c in result["checklist"] if c["method"] != "code"))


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
