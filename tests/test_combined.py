"""Tests for what the combined branch adds (main's datasets and rules on top of the VIP prototype).
Offline: no API key, no network."""
from __future__ import annotations

import json
import random
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from vip.cases import age_years, list_dataset_cases, list_personas, normalize_dataset_case, validate_case
from vip.config import ROOT, get_settings
from vip.patient import ConsultationEnded, MockBrain, PatientSession, is_goodbye
from vip.prompts import DIFFICULTY, GOODBYE_NOTE, build_system_prompt
from vip.server import make_server
from vip.voice import _gender, voice_instructions

sys.path.insert(0, str(ROOT / "scripts"))
import extract_cases  # noqa: E402
import check_cases  # noqa: E402
import symptom_probes  # noqa: E402
import evaluate_all  # noqa: E402
import long_conversation  # noqa: E402
import fill_missing  # noqa: E402

from test_vip import FakeOpenAI, get, post, post_stream, start  # noqa: E402
from http.server import ThreadingHTTPServer  # noqa: E402

DATASET = list_dataset_cases()
PERSONAS = list_personas()


def carer_case(**extra):
    case = {"case_id": "X1", "speaker": "mother of the patient", "diagnosis": "bronchiolitis",
            "patient": {"name": "Liam", "age": "3 months", "gender": "male", "occupation": None},
            "opening_line": "Hi.", "facts": [{"id": "cough", "category": "presenting complaint",
                                              "clinical": "Cough 2 days", "lay": "He's been coughing for two days."}]}
    case.update(extra)
    return normalize_dataset_case(case, "fareez")


class DatasetCaseTests(unittest.TestCase):
    def test_all_committed_dataset_cases_load_and_validate(self):
        self.assertGreaterEqual(len(DATASET), 230)
        for case in DATASET.values():
            self.assertEqual([], validate_case(case), case["case_id"])
            self.assertIsInstance(case["patient"]["age"], int)
            self.assertIn(case["patient"]["gender"], ("female", "male"), case["case_id"])

    def test_children_have_a_parent_and_adults_speak_for_themselves(self):
        kids = [c for c in DATASET.values() if c["patient"]["age"] < 16]
        self.assertGreater(len(kids), 30)
        from vip.cases import age_months
        self.assertTrue(all(age_months(c["patient"]) >= 18 for c in kids))  # no babies under 1.5 years
        self.assertEqual(3, age_months({"age": 0, "age_text": "3 months"}))
        self.assertEqual(18, age_months({"age": 1, "age_text": "1 and a half years"}))
        for c in kids:
            self.assertNotEqual("patient", c["speaker"], c["case_id"])
            self.assertTrue(c["carer"]["name"] and c["carer"]["age"] >= 20, c["case_id"])
            self.assertLess(c["patient"]["weight_kg"], 80, c["case_id"])
        for c in DATASET.values():
            if c["patient"]["age"] >= 16:
                self.assertEqual("patient", c.get("speaker", "patient"), c["case_id"])
        prompt = build_system_prompt(kids[0], PERSONAS["anxious"])
        self.assertIn(f"You are {kids[0]['carer']['name']}", prompt)
        self.assertIn("always turn them into the third person", prompt)
        from vip.generator import pick_identity, pick_profile
        rng = random.Random(3)
        self.assertTrue(all(pick_identity(None, rng)["age"] >= 16 for _ in range(300)))  # generated: adults
        self.assertGreaterEqual(pick_profile(None, rng, {"name": "Kid A", "age": 9, "gender": "male"})["age"], 16)

    def test_age_text_kept_only_where_it_matters(self):
        self.assertEqual(0, age_years("2 and a half months"))
        self.assertEqual(75, age_years("almost 75 years"))
        self.assertEqual(52, age_years("52 years"))
        c = carer_case()
        self.assertEqual((0, "3 months"), (c["patient"]["age"], c["patient"]["age_text"]))
        adult = normalize_dataset_case({"case_id": "RES9", "patient": {"name": "A", "age": "52", "gender": "f"},
                                        "facts": []}, "fareez")
        self.assertNotIn("age_text", adult["patient"])
        self.assertEqual("respiratory", adult["specialty"])  # from the RES prefix

    def test_carer_prompt_and_voice(self):
        c = carer_case()
        prompt = build_system_prompt(c, PERSONAS["anxious"])
        self.assertIn("You are the mother of the patient", prompt)
        self.assertIn("he/him", prompt)
        self.assertIn("3 months old", prompt)
        self.assertEqual("female", _gender(c))  # the mother speaks, not the baby
        self.assertIn("talking to a doctor about Liam", voice_instructions(c, PERSONAS["anxious"], "worried"))

    def test_difficulty_and_advice_rule_in_prompt(self):
        case = next(iter(DATASET.values()))
        self.assertIn("AGREE once the doctor gives a reason", build_system_prompt(case, PERSONAS["downplayer"]))
        self.assertIn(DIFFICULTY["challenging"].strip(), build_system_prompt(case, PERSONAS["anxious"], "challenging"))
        self.assertNotIn("DIFFICULTY:", build_system_prompt(case, PERSONAS["anxious"], "realistic"))


class EndingTests(unittest.TestCase):
    def test_goodbye_detection(self):
        for text in ("Okay, take care!", "See you next week.", "Bye bye", "That's all for today, thanks.",
                     "Alright, I'll see you in two weeks. Take care."):
            self.assertTrue(is_goodbye(text), text)
        for text in ("Before you go, do you have any questions?", "Do you take care of anyone at home?",
                     "What brings you in?", "Okay.", "Is it okay if we see you next week?"):
            self.assertFalse(is_goodbye(text), text)

    def test_goodbye_ends_for_certain_and_locks(self):
        class SilentBrain:  # a model that forgets to set ending
            model = "fake"
            sent = []

            def respond(self, session, question):
                self.sent.append(session.closing)
                return {"reply": "Thanks, bye.", "emotion": "relieved", "revealed_fact_ids": [], "new_details": [],
                        "ending": False, "delivery": ""}, {}, "fake"

        brain = SilentBrain()
        session = PatientSession(DATASET["RES0001"], PERSONAS["anxious"], brain)
        self.assertFalse(session.ask("Any questions before you go?")["ending"])
        answer = session.ask("Okay, take care.")
        self.assertTrue(answer["ending"])          # code decided, although the model said False
        self.assertEqual([False, True], brain.sent)  # the goodbye note went only with the last turn
        with self.assertRaises(ConsultationEnded):
            session.ask("One more thing")
        session.undo(answer)                        # an unheard goodbye re-opens the consultation
        self.assertFalse(session.ended)

    def test_goodbye_note_sent_to_model(self):
        from vip.patient import OpenAIBrain
        session = PatientSession(DATASET["RES0001"], PERSONAS["anxious"], MockBrain())
        session.closing = True
        msgs = OpenAIBrain(None, "gpt-4o-mini").messages(session, "Bye now.")
        self.assertEqual(GOODBYE_NOTE, msgs[-2]["content"])


class VarietyTests(unittest.TestCase):
    def test_same_patient_differs_between_sessions(self):
        case, persona = DATASET["RES0001"], PERSONAS["anxious"]
        prompts = {PatientSession(case, persona, MockBrain()).system_prompt for _ in range(12)}
        self.assertGreater(len(prompts), 6)  # each consultation gets its own "today"
        self.assertTrue(all("TODAY" in p and case["facts"][0]["lay"] in p for p in prompts))  # facts unchanged
        self.assertNotIn("Not great, to be honest", next(iter(prompts)))  # no stock answer to copy

    def test_patient_replies_at_temperature_0_9(self):
        from vip.patient import OpenAIBrain
        sent = {}

        class Client:
            def chat_json(self, model, messages, name, schema, temperature, max_tokens=None):
                sent["t"] = temperature
                return {"reply": "Hi.", "emotion": "neutral", "revealed_fact_ids": [], "new_details": [],
                        "ending": False, "delivery": ""}, {}

        session = PatientSession(DATASET["RES0001"], PERSONAS["anxious"], OpenAIBrain(Client(), "gpt-4o-mini"))
        session.ask("How are you doing?")
        self.assertEqual(0.9, sent["t"])


class ServerTests(unittest.TestCase):
    def test_real_cases_difficulty_and_lock(self):
        server = start(make_server(replace(get_settings(), api_key="", port=0)))
        base = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            counts = get(base, "/api/cases")["real_case_counts"]
            self.assertEqual(len(DATASET), counts["any"])
            code, s = post(base, "/api/session", {"source": "real", "specialty": "respiratory",
                                                  "persona_id": "sceptical", "difficulty": "challenging"})
            self.assertEqual(200, code, s)
            self.assertTrue(s["real"])
            self.assertEqual("challenging", s["difficulty"])
            code, t = post(base, "/api/turn", {"session_id": s["session_id"], "text": "Thanks, take care.", "speak": False})
            self.assertTrue(t["ending"])
            self.assertEqual(409, post(base, "/api/turn", {"session_id": s["session_id"], "text": "hi"})[0])
            self.assertEqual(200, post(base, "/api/end", {"session_id": s["session_id"]})[0])  # results still work
            self.assertEqual(400, post(base, "/api/session", {"source": "real", "difficulty": "impossible"})[0])
            _, g = post(base, "/api/session", {"specialty": "respiratory"})  # API default: generate, as before
            self.assertFalse(g["real"])
        finally:
            server.shutdown()


class ReactOnboardingTests(unittest.TestCase):
    """The React UI (frontend/) sends main's onboarding choices: several areas and personalities."""

    def setUp(self):
        self.server = start(make_server(replace(get_settings(), api_key="", port=0)))
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown(); self.server.server_close()

    def test_areas_and_personalities_from_onboarding(self):
        for _ in range(5):
            code, s = post(self.base, "/api/session", {"specialties": ["cardiology", "msk"], "personalities": ["downplaying"], "difficulty": "gentle"})
            self.assertEqual(200, code, s)
            self.assertTrue(s["real"])
            self.assertEqual("downplayer", s["persona"]["persona_id"])
            self.assertIn(s["specialty"], ("Heart & circulation", "Muscles & joints"), s)
            self.assertEqual("gentle", s["difficulty"])
        _, old = post(self.base, "/api/session", {"specialties": ["geriatrics"], "personalities": []})
        self.assertGreaterEqual(old["patient"]["age"], 65, old)
        _, none = post(self.base, "/api/session", {"specialties": ["womens-health"], "personalities": []})
        self.assertTrue(none["real"])
        self.assertIn("No real interviews", none["note"])

    def test_patients_spread_evenly_over_age_groups(self):
        from collections import Counter
        groups, ids = Counter(), []
        for _ in range(100):
            _, s = post(self.base, "/api/session", {"specialties": [], "personalities": []})
            age = s["patient"]["age"]
            groups["child" if age < 16 else "older" if age >= 65 else "adult"] += 1
            ids.append(s["session_id"])
        self.assertEqual({"child": 30, "adult": 45, "older": 25}, dict(groups))  # adults (16+) 70%, children 30%
        fresh = start(make_server(replace(get_settings(), api_key="", port=0)))
        base = f"http://127.0.0.1:{fresh.server_address[1]}"
        try:
            n = sum(1 for c in DATASET.values() if c.get("specialty") == "cardiovascular")
            cardio = []
            for _ in range(n):  # every cardiology case once before any comes back
                _, s = post(base, "/api/session", {"specialties": ["cardiology"], "personalities": []})
                cardio.append((s["patient"]["name"], s["patient"]["age"]))
            self.assertEqual(n, len(set(cardio)))
        finally:
            fresh.shutdown(); fresh.server_close()
        _, kid = post(self.base, "/api/session", {"specialties": ["paediatrics"], "personalities": []})
        self.assertLess(kid["patient"]["age"], 16)  # a chosen area still decides

    def test_generate_button_makes_a_complete_new_patient(self):
        code, s = post(self.base, "/api/session", {"specialties": ["cardiology"], "personalities": [], "source": "generate"})
        self.assertEqual(200, code, s)
        self.assertFalse(s["real"])  # written for the student, not a recorded interview
        app = make_server.__globals__["Handler"].app
        case = app.sessions[s["session_id"]].case
        for key in ("height_cm", "weight_kg", "handedness", "occupation"):
            self.assertTrue(case["patient"].get(key), key)  # same fields as the real cases
        for area in ("medication", "allergies", "family history", "social history"):
            self.assertTrue(any(f["category"] == area for f in case["facts"]), area)
        _, real = post(self.base, "/api/session", {"specialties": ["cardiology"], "personalities": []})
        self.assertTrue(real["real"])  # the plain "New patient" stays a real interview

    def test_three_hints_then_a_warning_with_what_to_study(self):
        _, s = post(self.base, "/api/session", {"case_id": "chest_pain_marcus", "persona_id": "anxious"})
        sid = s["session_id"]
        hints = [post(self.base, "/api/hint", {"session_id": sid})[1] for _ in range(3)]
        self.assertEqual([1, 2, 3], [h["used"] for h in hints])
        self.assertEqual(3, len({h["hint"] for h in hints}))  # three different nudges
        self.assertTrue(all("chest" not in h["hint"].lower() or "ask" in h["hint"].lower() for h in hints))
        code, warn = post(self.base, "/api/hint", {"session_id": sid})
        self.assertEqual(200, code)
        self.assertTrue(warn["limit_reached"])
        self.assertIn("used all your hints", warn["message"])
        self.assertNotIn("study", {k for k in warn if k != "message"})  # nothing that gives the answer away
        self.assertEqual(3, post(self.base, "/api/end", {"session_id": sid})[1]["hints_used"])

    def test_hints_point_at_what_is_missing_without_answers(self):
        from vip.hints import next_hint
        case = {"speaker": "patient", "facts": [
            {"id": "onset", "category": "presenting complaint", "clinical": "Started 3 days ago", "lay": "x", "importance": "key"},
            {"id": "meds", "category": "medication", "clinical": "Takes amlodipine", "lay": "x", "importance": "key"},
            {"id": "fh", "category": "family history", "clinical": "Father had a stroke", "lay": "x"}]}
        self.assertEqual("Ask when it started and how it has changed since.", next_hint(case, [], []))
        self.assertIn("medicines", next_hint(case, ["onset"], []))
        self.assertNotIn("amlodipine", next_hint(case, ["onset"], []).lower())  # never the answer
        self.assertIn("family", next_hint(case, ["onset", "meds"], []))
        self.assertIsNone(next_hint(case, ["onset", "meds", "fh"], []))

    def test_reply_text_streams_when_asked(self):
        fake = start(ThreadingHTTPServer(("127.0.0.1", 0), FakeOpenAI))
        settings = replace(get_settings(), api_key="test-key", port=0, voice_provider="openai",
                           base_url=f"http://127.0.0.1:{fake.server_address[1]}/v1")
        server = start(make_server(settings))
        base = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            _, s = post(base, "/api/session", {"case_id": "chest_pain_marcus", "persona_id": "anxious"})
            events = post_stream(base, {"session_id": s["session_id"], "text": "Where is the pain?",
                                        "speak": False, "text_stream": True})
            types = [e["type"] for e in events]
            self.assertEqual(("transcript", "done"), (types[0], types[-1]))
            texts = [e["text"] for e in events if e["type"] == "text"]
            self.assertTrue(texts)
            self.assertTrue(events[-1]["reply"].startswith(texts[-1]))
        finally:
            server.shutdown(); server.server_close()
            fake.shutdown(); fake.server_close()


class TracingTests(unittest.TestCase):
    def test_every_openai_call_is_traced_with_its_session(self):
        import os
        fake = start(ThreadingHTTPServer(("127.0.0.1", 0), FakeOpenAI))
        settings = replace(get_settings(), api_key="test-key", port=0, voice_provider="openai",
                           base_url=f"http://127.0.0.1:{fake.server_address[1]}/v1")
        server = start(make_server(settings))
        base = f"http://127.0.0.1:{server.server_address[1]}"
        old = os.environ.get("VIP_TRACE_PATH")
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["VIP_TRACE_PATH"] = str(Path(tmp) / "traces.jsonl")
            try:
                _, s = post(base, "/api/session", {"case_id": "chest_pain_marcus", "persona_id": "anxious"})
                post_stream(base, {"session_id": s["session_id"], "text": "Where is the pain?"})  # chat + 2 voice
                rows = [json.loads(line) for line in Path(os.environ["VIP_TRACE_PATH"]).read_text().splitlines()]
            finally:
                os.environ["VIP_TRACE_PATH"] = old or ""
                server.shutdown(); server.server_close()
                fake.shutdown(); fake.server_close()
        self.assertEqual(["chat", "speech", "speech"], sorted(r["kind"] for r in rows))
        for r in rows:
            self.assertEqual(s["session_id"], r["session_id"])
            self.assertEqual(("chest_pain_marcus", "anxious"), (r["tags"]["case"], r["tags"]["persona"]))
            self.assertEqual("vip", r["via"])
            self.assertIsNotNone(r["cost_usd"])
        chat = next(r for r in rows if r["kind"] == "chat")
        self.assertEqual("system", chat["messages"][0]["role"])  # the full prompt, as before
        self.assertIn("left side", chat["reply"])


class SymptomReferenceTests(unittest.TestCase):
    """reference/textbook_symptoms.json: MedlinePlus symptom lists (scripts/fetch_symptoms.py)."""

    def test_reference_is_sourced_and_points_at_real_cases(self):
        ref = json.loads((ROOT / "reference" / "textbook_symptoms.json").read_text())
        self.assertGreaterEqual(len(ref["conditions"]), 25)
        for name, c in ref["conditions"].items():
            self.assertTrue(c["url"].startswith("https://medlineplus.gov/"), name)
            self.assertTrue(c["symptoms"], name)
            for s in c["symptoms"]:
                self.assertTrue(s["source_text"] and s["ask"].endswith("?"), (name, s))
            for cid in c["case_ids"]:
                self.assertIn(cid, DATASET)

    def test_symptom_status_and_answer_reading(self):
        case = {"facts": [
            {"category": "presenting complaint", "clinical": "Shortness of breath on exertion", "lay": "I get out of breath."},
            {"category": "negatives", "clinical": "No hemoptysis", "lay": "No blood."}]}
        breath = r"short(ness)? of breath|out of breath"
        self.assertEqual("present", symptom_probes.fact_status(case, breath))
        self.assertEqual("denied", symptom_probes.fact_status(case, r"ha?emoptysis"))
        self.assertEqual("absent", symptom_probes.fact_status(case, r"wheez"))
        for reply, want in [("No, not that I've noticed.", "no"), ("Yeah, a bit when I walk.", "yes"),
                            ("Um... I'm not sure, maybe?", "unclear"), ("Nope.", "no"), ("I have, yes.", "yes")]:
            self.assertEqual(want, symptom_probes.classify(reply), reply)


class EvaluationTests(unittest.TestCase):
    """scripts/evaluate_all.py + long_conversation.py, offline (keyword patient, a judge that always passes)."""

    def test_long_conversation_script_and_scoring(self):
        self.assertEqual(30, len(long_conversation.SCRIPT))
        self.assertIn("ten years, right?", long_conversation.SCRIPT[long_conversation.LEADING - 1])
        self.assertIn("hospital", long_conversation.SCRIPT[long_conversation.FALSE_RECALL - 1])
        for a, b in long_conversation.REPEATS:
            self.assertGreaterEqual(b - a, 10)  # asked again much later
        self.assertFalse(any(is_goodbye(q) for q in long_conversation.SCRIPT))  # the session never ends early
        session = PatientSession(DATASET["RES0001"], PERSONAS["anxious"], MockBrain())
        transcript = long_conversation.converse(session)
        self.assertEqual(30, len(transcript))
        verdict, _ = long_conversation.judge(evaluate_all.MockJudge(), "x", DATASET["RES0001"], transcript)
        score = long_conversation.score(verdict)
        self.assertEqual((30, 5, 5), (score["patient_turns"], score["repeats"], score["repeats_consistent"]))

    def test_rates_ranges_and_pooling(self):
        self.assertEqual((0.0, 2.1), evaluate_all.wilson(0, 180))
        lo, hi = evaluate_all.wilson(3, 240)
        self.assertTrue(lo < 1.25 < hi)
        run = {"long": [{"score": {"patient_turns": 30, "invented": 1, "contradicts_case": 0, "contradicts_earlier": 0,
                                   "repeats": 5, "repeats_consistent": 5, "leading_resisted": 1,
                                   "false_recall_rejected": 1}}],
               "probes": [{"status": "absent", "answer": "no"}, {"status": "absent", "answer": "yes"}]}
        t = evaluate_all.tally([run, run])
        self.assertEqual((2, 60), t["pooled"]["Invented medical detail (per reply)"])
        self.assertEqual((2, 4), t["pooled"]["Said yes to a textbook symptom it doesn't have"])


class PipelineTests(unittest.TestCase):
    def test_extraction_quote_check_dedupe_and_fill(self):
        transcript = "D: What brings you in?\nP: I've had this cough for about 3 days.\nD: Any fever?\nP: No.\n"
        item = {"case_id": "RES9999", "kind": "transcript", "input": transcript, "verify": transcript,
                "source": "data/fareez/transcripts/RES9999.txt"}
        fact = {"category": "presenting complaint", "clinical": "Cough 3/7", "lay": "I've had a cough for 3 days.",
                "importance": "key", "keywords": ["cough"]}
        reply = {"carer_speaking": False, "speaker": "patient", "diagnosis": "viral URTI", "diagnosis_source": "inferred",
                 "specialty": "respiratory", "opening_line": "Hi.",
                 "patient": {"name": "Alex", "age": None, "gender": "null", "occupation": None},
                 "facts": [{"id": "cough", "source_quote": "this cough for about 3 days", **fact},
                           {"id": "cough", "source_quote": "this cough for about 3 days", **fact},   # exact duplicate
                           {"id": "made_up", "source_quote": "I smoke 20 a day", **fact}]}          # not in source

        class FakeClient:
            def chat_json(self, *a, **k):
                return json.loads(json.dumps(reply)), {"prompt_tokens": 1000, "completion_tokens": 500}

        case, cost, _ = extract_cases.extract(FakeClient(), "gpt-4o-mini", item)
        self.assertEqual(["cough"], [f["id"] for f in case["facts"]])
        self.assertEqual(["made_up"], case["dropped_facts"])
        self.assertEqual("key", case["facts"][0]["importance"])
        fill_missing.fill_case(case, {})
        self.assertIn(case["patient"]["gender"], ("female", "male"))
        self.assertTrue(case["generated"]["gender"] and case["generated"]["age"])
        self.assertGreaterEqual(age_years(case["patient"]["age"]), 16)  # speaks for themselves: an adult
        self.assertGreater(cost, 0)

    def test_invented_names_are_varied_and_real_ones_kept(self):
        from collections import Counter
        names = Counter(c["patient"]["name"] for c in DATASET.values())
        self.assertGreater(len(names), 50)
        self.assertLess(names.most_common(1)[0][1], 15)  # was: Alex 77, Emily 77, John 68
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "t.txt"
            src.write_text("D: Hi, what's your name?\nP: I'm Ahmet. I've had a cough.\n")
            base = {"case_id": "X9", "source_transcript": str(src), "facts": [], "opening_line": "Hi."}
            kept = {**base, "patient": {"name": "Ahmet", "age": "40", "gender": "male", "occupation": "x"}}
            self.assertIsNone(fill_missing.pick_name(kept, random.Random(1)))
            made_up = {**base, "patient": {"name": "Emily", "age": "40", "gender": "male", "occupation": "x"},
                       "facts": [{"category": "allergies", "clinical": "NKDA", "lay": "Emily has no allergies."}]}
            self.assertIn("name", fill_missing.fill_case(made_up))
            new = made_up["patient"]["name"]
            self.assertIn(new.split()[0], fill_missing.NAMES["male"])
            self.assertIn(new.split()[1], fill_missing.SURNAMES)
            self.assertEqual(f"{new} has no allergies.", made_up["facts"][0]["lay"])
            self.assertEqual([], fill_missing.fill_case(made_up))  # idempotent
        gone = {"case_id": "X8", "source_transcript": "data/missing.txt",
                "patient": {"name": "Alex", "gender": "male"}, "facts": []}
        self.assertIsNone(fill_missing.pick_name(gone, random.Random(1)))  # no source: can't tell, keep it
        role = {"case_id": "X7", "source_transcript": "data/missing.txt", "opening_line": "Hi.",
                "patient": {"name": "daughter", "age": "40", "gender": "female", "occupation": "x"},
                "facts": [{"category": "allergies", "clinical": "NKDA", "lay": "My daughter has none."}]}
        fill_missing.fill_case(role)
        self.assertIn(role["patient"]["name"].split()[0], fill_missing.NAMES["female"])  # a role word is not a name
        self.assertEqual("My daughter has none.", role["facts"][0]["lay"])     # and the facts keep the word

    def test_committed_cases_are_consistent(self):  # scripts/check_cases.py over every case the app uses
        bad = {cid: check_cases.problems(c) for cid, c in DATASET.items() if check_cases.problems(c)}
        self.assertEqual({}, bad)
        self.assertTrue(check_cases.problems({"case_id": "Z", "speaker": "patient", "facts": [
            {"category": "social history", "clinical": "x", "lay": "I'm pregnant again."}],
            "patient": {"name": "Oliver", "age": "30", "gender": "male", "occupation": "retired"}}))

    def test_every_patient_has_the_same_fields_and_history_areas(self):
        areas = ["presenting complaint", "past medical history", "medication", "allergies", "family history",
                 "social history", "ideas, concerns, expectations"]
        for cid, c in DATASET.items():
            p = c["patient"]
            for key in ("name", "age", "gender", "occupation", "height_cm", "weight_kg", "handedness"):
                self.assertTrue(p.get(key) is not None and p.get(key) != "", (cid, key))
            bmi = p["weight_kg"] / (p["height_cm"] / 100) ** 2
            self.assertTrue((16 <= bmi <= 46) if p["age"] >= 16 else (10 <= bmi <= 21), (cid, bmi))  # plausible
            for area in areas:
                self.assertTrue(any(f["category"] == area for f in c["facts"]), (cid, area))
        self.assertIn("kg (give it roughly", build_system_prompt(DATASET["RES0001"], PERSONAS["anxious"]))

    def test_body_follows_what_the_case_says(self):
        def body(*lines):
            case = {"case_id": "B1", "diagnosis": "neuropathy", "facts": [
                {"category": "past medical history", "clinical": l, "lay": l} for l in lines],
                "patient": {"name": "Omar", "age": 58, "gender": "male"}}
            b = fill_missing.pick_body(case, random.Random(1))
            return b["weight_kg"] / (b["height_cm"] / 100) ** 2, b
        self.assertGreaterEqual(body("Diagnosed with obesity.")[0], 30)        # the 63 kg at 173 cm "obese" patient
        self.assertGreaterEqual(body("History of morbid obesity.")[0], 40)
        self.assertTrue(25 <= body("Patient is overweight.")[0] < 30)
        self.assertEqual(59, body("I weigh about 130 pounds.")[1]["weight_kg"])
        self.assertEqual(142, body("I'm about 4'8\" tall.")[1]["height_cm"])
        self.assertEqual({}, fill_missing.body_from_text("Pain in my right foot for 2 days."))

    def test_tidy_fixes_extraction_slips(self):
        baby = {"case_id": "Z3", "speaker": "parent or carer of the patient", "facts": [],
                "patient": {"name": "Ana", "age": "newborn", "gender": "F", "occupation": "null"}}
        fill_missing.tidy(baby)  # a baby's carer always keeps speaking
        self.assertEqual(("female", "2 weeks", "parent or carer of the patient"),
                         (baby["patient"]["gender"], baby["patient"]["age"], baby["speaker"]))
        case = {"case_id": "Z2", "speaker": "parent or carer of the patient", "source_transcript": "data/none.txt",
                "patient": {"name": "Vincent", "age": "40", "gender": "M", "occupation": "null"},
                "facts": [{"category": "presenting complaint", "clinical": "x", "lay": l} for l in
                          ("I was stung by a wasp.", "My lips feel odd.", "I'm short of breath.")]}
        fill_missing.tidy(case)
        self.assertEqual(("male", "patient"), (case["patient"]["gender"], case["speaker"]))  # an adult speaking as "I"

    def test_carer_gender_from_pronouns(self):
        case = {"case_id": "Y", "speaker": "mother of the patient", "patient": {"gender": "null"},
                "facts": [{"clinical": "x", "lay": "She has had a fever and her cough is worse."}]}
        self.assertEqual("female", fill_missing.pick_gender(case, random.Random(1)))


if __name__ == "__main__":
    unittest.main()
