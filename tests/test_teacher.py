"""Patient Constructor (vip/teacher.py): teacher prompt -> draft with checks -> publish -> students. Offline."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from vip import teacher
from vip.cases import list_personas
from vip.config import ROOT, get_settings
from vip.prompts import build_system_prompt
from vip.server import make_server

sys.path.insert(0, str(Path(__file__).parent))
from test_vip import get, post, start  # noqa: E402

PROMPT = ("58-year-old bus driver, crushing chest pain on the stairs since this morning. Smokes 20 a day for "
          "30 years. Father had a heart attack at 55. Hides that he stopped his statins. Downplays everything.")


def fact(fid, cat, clinical, lay, key=False, hidden=False, mine=True):
    return {"id": fid, "category": cat, "clinical": clinical, "lay": lay, "importance": "key" if key else "supporting",
            "hidden": hidden, "from_teacher": mine}


REPLY = {
    "patient": {"name": "Frank Miller", "age": 58, "gender": "male", "occupation": "bus driver"},
    "diagnosis": "unstable angina", "diagnosis_known": False, "specialty": "cardiovascular", "personality": "downplayer",
    "facts": [
        fact("chest_pain", "presenting complaint", "Crushing chest pain on stairs since this morning",
             "My chest feels crushed on the stairs, since this morning.", key=True),
        fact("radiation", "presenting complaint", "Radiates to left arm", "It goes into my left arm.", mine=False),
        fact("smoking", "social history", "Smokes 20/day for 30 years", "Twenty a day, thirty years."),
        fact("fh_mi", "family history", "Father MI at 55", "My dad had a heart attack at 55."),
        fact("stopped_statins", "medication", "Stopped his statins", "I stopped my cholesterol tablets.", hidden=True),
    ],
    "teacher_details": [
        {"detail": "crushing chest pain on the stairs since this morning", "fact_ids": ["chest_pain"]},
        {"detail": "Smokes 20 a day for 30 years", "fact_ids": ["smoking"]},
        {"detail": "Father had a heart attack at 55", "fact_ids": ["fh_mi"]},
        {"detail": "Hides that he stopped his statins", "fact_ids": ["stopped_statins"]},
        {"detail": "Father had a heart attack", "fact_ids": []},  # lost on purpose: must be reported
    ],
    "diagnosis_fit": {"ok": True, "note": ""},
}


class FakeClient:
    def __init__(self):
        self.asks = []

    def warm(self, connections=2):  # the server opens connections before the first turn
        pass

    def chat_json(self, model, messages, name, schema, temperature=0.7, max_tokens=None):
        self.asks.append(messages[-1]["content"])
        return json.loads(json.dumps(REPLY)), {"prompt_tokens": 2000, "completion_tokens": 1500}


class ConstructorTests(unittest.TestCase):
    def test_draft_marks_sources_hidden_facts_and_checks(self):
        case, checks, cost = teacher.draft(FakeClient(), "gpt-4o-mini", PROMPT, {"name": "Frank Miller"})
        by_id = {f["id"]: f for f in case["facts"]}
        self.assertNotIn("added_by_ai", by_id["smoking"])           # from the teacher
        self.assertTrue(by_id["radiation"]["added_by_ai"])           # the AI's addition, shown as such
        self.assertTrue(by_id["stopped_statins"]["hidden"])
        self.assertEqual("downplayer", case["personality"])
        # the teacher's facts block the neutral defaults (no "non-smoker", no "no regular medication")
        self.assertNotIn("non_smoker", by_id)
        self.assertNotIn("regular_medication", by_id)
        self.assertTrue(any(f["category"] == "allergies" for f in case["facts"]))  # gaps filled
        self.assertTrue(case["patient"]["height_cm"] and case["patient"]["weight_kg"])
        texts = [c["text"] for c in checks if not c["ok"]]
        self.assertTrue(any("Father had a heart attack" in t for t in texts), checks)  # a lost detail is reported
        self.assertGreater(cost, 0)

    def test_unrealistic_drafts_are_flagged(self):
        class Dramatic(FakeClient):
            def chat_json(self, *a, **k):
                r, u = super().chat_json(*a, **k)
                r["realism"] = {"ok": False, "note": "crushing pain that began an hour ago is an emergency"}
                r["facts"].append(fact("timing", "presenting complaint", "Comes and goes, constant",
                                       "It comes and goes, but it's constant.", mine=False))
                return r, u
        _, checks, _ = teacher.draft(Dramatic(), "gpt-4o-mini", PROMPT)
        warnings = " ".join(c["text"] for c in checks if not c["ok"])
        self.assertIn("May not be realistic: crushing pain that began an hour ago", warnings)
        self.assertIn("says both 'comes and goes' and 'constant'", warnings)
        self.assertIn("ordinary, lifelike values", teacher.INSTRUCTIONS)  # unspecified details: no drama

    def test_the_diagnosis_is_never_given_away(self):
        prompt = "48-year-old man diagnosed with type 2 diabetes, very thirsty for weeks. Takes ramipril."

        class Writer(FakeClient):
            def __init__(self, extra):
                super().__init__()
                self.extra = extra

            def chat_json(self, *a, **k):
                r, u = super().chat_json(*a, **k)
                r.update(diagnosis="type 2 diabetes", diagnosis_known=True, teacher_details=[])
                r["facts"] = [fact("thirst", "presenting complaint", "Very thirsty for weeks", "I'm thirsty all the time.")]
                r["facts"] += self.extra
                return r, u
        clean, checks, _ = teacher.draft(Writer([]), "gpt-4o-mini", prompt)
        self.assertFalse(clean["diagnosis_known"])  # never known, whatever the model says
        self.assertTrue(all(c["ok"] for c in checks if "diagnosis" in c["text"]), checks)
        self.assertIn("Hidden diagnosis: the patient never names type 2 diabetes", " ".join(c["text"] for c in checks))
        system = build_system_prompt(clean, list_personas()["anxious"])
        self.assertIn("You do not know your diagnosis and never guess one.", system)
        # a draft that gives it away is flagged, either as a past illness or as "my diabetes" (Michael Weber's bug)
        _, checks, _ = teacher.draft(Writer([fact("t2dm", "past medical history", "Type 2 diabetes",
                                                  "I have type 2 diabetes.")]), "gpt-4o-mini", prompt)
        self.assertIn("A past illness gives away the diagnosis", " ".join(c["text"] for c in checks if not c["ok"]))
        _, checks, _ = teacher.draft(Writer([fact("worry", "ideas, concerns, expectations", "Worried diabetes is worse",
                                                  "I'm worried my diabetes is getting worse.", mine=False)]),
                                     "gpt-4o-mini", prompt)
        self.assertIn("says the patient has type 2 diabetes", " ".join(c["text"] for c in checks if not c["ok"]))

    def test_known_condition_mode_reveals_it_only_when_asked(self):
        prompt = "32-year-old woman diagnosed with asthma, more wheezy and breathless for a week since a cold."

        class Writer(FakeClient):
            def __init__(self, concern):
                super().__init__()
                self.concern = concern

            def chat_json(self, *a, **k):
                r, u = super().chat_json(*a, **k)
                r.update(diagnosis="asthma", teacher_details=[])
                r["facts"] = [fact("wheeze", "presenting complaint", "More wheezy for a week", "I've been more wheezy for a week."),
                              fact("pmh_asthma", "past medical history", "Asthma for 10 years", "I have asthma, for about ten years."),
                              fact("worry", "ideas, concerns, expectations", "Worried", self.concern, mine=False)]
                return r, u
        client = Writer("I'm worried it's getting worse.")
        case, checks, _ = teacher.draft(client, "gpt-4o-mini", prompt, {"diagnosis_mode": "known"})
        self.assertIn("MODE: KNOWN CONDITION GOT WORSE", client.asks[-1])
        self.assertTrue(case["diagnosis_known"])
        self.assertIn("Known condition: the patient knows they have asthma", " ".join(c["text"] for c in checks if c["ok"]))
        system = build_system_prompt(case, list_personas()["anxious"])
        self.assertIn("Mention it ONLY when the doctor asks about your medical history", system)
        self.assertNotIn("You do not know your diagnosis", system)
        # named outside the history (here in her worries): flagged, it would come out before the doctor asks
        _, checks, _ = teacher.draft(Writer("I'm worried, especially since I have asthma."), "gpt-4o-mini", prompt,
                                     {"diagnosis_mode": "known"})
        self.assertIn("names the known condition", " ".join(c["text"] for c in checks if not c["ok"]))
        # the default stays hidden
        client = Writer("I'm worried.")
        case, _, _ = teacher.draft(client, "gpt-4o-mini", prompt)
        self.assertIn("MODE: HIDDEN DIAGNOSIS", client.asks[-1])
        self.assertFalse(case["diagnosis_known"])

    def test_profile_details_are_not_reported_missing(self):
        case = {"patient": {"name": "Frank Miller", "age": 58, "gender": "male", "occupation": "bus driver"},
                "diagnosis": "unstable angina", "facts": []}
        details = [{"detail": d, "fact_ids": []} for d in
                   ("Anxious personality", "58-year-old bus driver", "Diagnosis: unstable angina", "Downplays everything",
                    "smokes 20 a day")]
        prompt = "58-year-old bus driver, smokes 20 a day. Anxious personality. Downplays everything. Diagnosis: unstable angina"
        text = teacher.checks(case, prompt, details, {"ok": True}, [])[0]["text"]
        self.assertEqual("Not found in the case: smokes 20 a day", text)  # only the real missing fact

    def test_source_labels_are_decided_in_code(self):
        self.assertTrue(teacher.from_teacher({"clinical": "Smokes daily", "lay": "I smoke every day."}, PROMPT.replace("20 a day for 30 years", "daily")))
        self.assertFalse(teacher.from_teacher({"clinical": "Smokes daily", "lay": "About a pack a day."}, "smokes daily"))
        self.assertTrue(teacher.from_teacher({"clinical": "Smokes 20/day for 30 years", "lay": "Twenty a day, thirty years."}, PROMPT))
        self.assertFalse(teacher.from_teacher({"clinical": "Radiates to the left arm", "lay": "It goes into my arm."}, PROMPT))

    def test_hidden_fact_reaches_the_patient(self):
        case, _, _ = teacher.draft(FakeClient(), "gpt-4o-mini", PROMPT)
        prompt = build_system_prompt(case, list_personas()["downplayer"])
        self.assertIn("I stopped my cholesterol tablets.\"  (HIDDEN", prompt)
        self.assertIn("Facts marked HIDDEN are things you'd rather not admit", prompt)

    def test_regenerate_sends_previous_case_and_changes(self):
        client = FakeClient()
        first, _, _ = teacher.draft(client, "gpt-4o-mini", PROMPT)
        again, _, _ = teacher.draft(client, "gpt-4o-mini", PROMPT, None, first, "make him 65")
        self.assertIn("make him 65", client.asks[-1])
        self.assertIn("YOUR PREVIOUS CASE", client.asks[-1])
        self.assertEqual(first["case_id"], again["case_id"])  # same patient, revised

    def test_publish_and_students_can_start_it(self):
        server = start(make_server(replace(get_settings(), api_key="", port=0)))
        base = f"http://127.0.0.1:{server.server_address[1]}"
        app = make_server.__globals__["Handler"].app
        with tempfile.TemporaryDirectory() as tmp:
            old_dir, teacher.TEACHER_DIR = teacher.TEACHER_DIR, Path(tmp)
            try:
                self.assertEqual(400, post(base, "/api/teacher/draft", {"prompt": PROMPT})[0])  # mock: needs a key
                app.client = FakeClient()
                code, d = post(base, "/api/teacher/draft", {"prompt": PROMPT, "difficulty": "challenging"})
                self.assertEqual(200, code, d)
                self.assertEqual("unstable angina", d["case"]["diagnosis"])  # the teacher sees it
                code, pub = post(base, "/api/teacher/publish", {"draft_id": d["draft_id"]})
                self.assertEqual(200, code, pub)
                self.assertTrue((Path(tmp) / f"{pub['case_id']}.json").exists())
                listed = get(base, "/api/teacher/cases")["cases"]
                self.assertIn(pub["case_id"], [c["case_id"] for c in listed])
                code, s = post(base, "/api/session", {"case_id": pub["case_id"], "specialties": []})
                self.assertEqual(200, code, s)
                self.assertEqual("Frank Miller", s["patient"]["name"])
                self.assertEqual("downplayer", s["persona"]["persona_id"])   # the teacher's personality
                self.assertEqual("challenging", s["difficulty"])
                self.assertNotIn("diagnosis", json.dumps(s).lower().replace("specialty", ""))  # hidden from students
                names = {post(base, "/api/session", {"specialties": ["cardiology"], "personalities": []})[1]
                         ["patient"]["name"] for _ in range(40)}
                self.assertIn("Frank Miller", names)  # part of the normal pool, in its own area
            finally:
                teacher.TEACHER_DIR = old_dir
                server.shutdown(); server.server_close()


if __name__ == "__main__":
    unittest.main()
