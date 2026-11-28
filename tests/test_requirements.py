"""Offline checks for the requirement criteria that don't need the real model (L4, T6, E1).
The model-dependent criteria are measured by scripts/evaluate.py. Run: python -m unittest discover -s tests -v
"""
from __future__ import annotations

import importlib.util
import json
import statistics
import tempfile
import unittest
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from vip.openai_api import OpenAIClient

from test_vip import CASES, PERSONAS, post, post_stream, start  # noqa: F401

from vip import server as vip_server
from vip.config import ROOT, get_settings
from vip.patient import MockBrain, OpenAIBrain, PatientSession
from vip.server import make_server


def load_evaluate():
    spec = importlib.util.spec_from_file_location("evaluate", ROOT / "scripts" / "evaluate.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class MockServer(unittest.TestCase):
    def setUp(self):
        self.server = start(make_server(replace(get_settings(), api_key="", port=0)))
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        _, self.s = post(self.base, "/api/session", {"case_id": "chest_pain_marcus", "persona_id": "anxious"})

    def tearDown(self):
        self.server.shutdown(); self.server.server_close()

    def test_server_overhead(self):  # L4: the server itself adds almost nothing
        totals = []
        for _ in range(20):
            done = post_stream(self.base, {"session_id": self.s["session_id"], "text": "Where is the pain?"})[-1]
            totals.append(done["timings_ms"]["total"] - done["timings_ms"]["llm"])
        self.assertLessEqual(statistics.median(totals), 50, totals)

    def test_interruption_keeps_only_what_was_heard(self):  # T6
        sid = self.s["session_id"]
        post_stream(self.base, {"session_id": sid, "text": "Where is the pain?"})
        post_stream(self.base, {"session_id": sid, "text": "Do you smoke?", "interrupted_heard": "It's on the left"})
        history = vip_server.Handler.app.sessions[sid].history
        self.assertEqual("It's on the left —", history[1]["text"])  # Q, cut-off reply, Q, reply (the doctor speaks first)
        self.assertTrue(history[1]["interrupted"])
        # cut off before a word was heard: the facts of that reply don't count as revealed
        post_stream(self.base, {"session_id": sid, "text": "Any allergies?", "interrupted_heard": ""})
        session = vip_server.Handler.app.sessions[sid]
        self.assertEqual("—", session.history[3]["text"])
        self.assertNotIn("smoking", session.revealed)
        # the model sees the dash, so it knows it was cut off
        messages = OpenAIBrain(None, "m").messages(session, "Next question?")
        self.assertIn({"role": "assistant", "content": "It's on the left —"}, messages)
        self.assertIn("interrupted you there", messages[0]["content"])

    def test_doctor_speaks_first(self):  # the patient never opens the conversation
        self.assertNotIn("opening", self.s)
        self.assertNotIn("audio_b64", self.s)
        self.assertEqual("anxious", self.s["emotion"])
        session = vip_server.Handler.app.sessions[self.s["session_id"]]
        self.assertEqual([], session.history)
        post_stream(self.base, {"session_id": self.s["session_id"], "text": "Hello, I'm Dr. Lee."})
        self.assertEqual("doctor", session.history[0]["role"])  # the first word is the doctor's

    def test_fully_heard_reply_is_left_alone(self):
        session = PatientSession(CASES["chest_pain_marcus"], PERSONAS["anxious"], MockBrain())
        session.start()
        reply = session.ask("Where is the pain?")["reply"]
        session.mark_interrupted(reply)
        self.assertEqual(reply, session.history[-1]["text"])
        self.assertNotIn("interrupted", session.history[-1])


class _KeepAlive(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"  # like the real API: the connection stays open between requests
    connections = 0

    def setup(self):
        super().setup()
        _KeepAlive.connections += 1

    def log_message(self, *args):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        body = json.dumps({"choices": [{"message": {"content": "{}"}}], "usage": {}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class ConnectionReuse(unittest.TestCase):  # L1/L2: no new encrypted connection per request
    def test_requests_share_one_connection_and_warm_up_opens_it_early(self):
        _KeepAlive.connections = 0
        srv = start(ThreadingHTTPServer(("127.0.0.1", 0), _KeepAlive))
        try:
            client = OpenAIClient("k", f"http://127.0.0.1:{srv.server_address[1]}/v1")
            client.warm(1)
            for _ in range(4):
                client.chat_json("m", [], "x", {})
            self.assertEqual(1, _KeepAlive.connections)
        finally:
            srv.shutdown(); srv.server_close()


class NaturalnessHelpers(unittest.TestCase):
    def test_word_for_word_repeat_gets_like_i_said(self):  # N4
        from vip.patient import mark_repeat
        earlier = ["Hi.", "It started last night, so maybe eight hours now."]
        self.assertTrue(mark_repeat(earlier[1], earlier).lower().endswith("it started last night, so maybe eight hours now."))
        self.assertIn("said, it started", mark_repeat(earlier[1], earlier))
        self.assertEqual("I'm 39.", mark_repeat("I'm 39.", ["I'm 39."]))  # short answers may repeat
        self.assertEqual("It's sharp.", mark_repeat("It's sharp.", earlier))

    def test_fact_tagging_fallback(self):  # E3
        from vip.patient import facts_restated
        facts = CASES["asthma_daniel"]["facts"]
        self.assertIn("allergies_drug", facts_restated("No allergies to any medicines that I know of.", facts))
        self.assertIn("smoking", facts_restated("Nah, I don't smoke. Some of my mates do though.", facts))
        self.assertEqual([], facts_restated("Sorry, could you finish the question?", facts))
        self.assertEqual([], facts_restated("No, not that I know of.", facts))


class EvaluationHarness(unittest.TestCase):
    def test_mock_run_covers_every_criterion_and_writes_a_report(self):  # E1
        ev = load_evaluate()
        brain = MockBrain()
        data = {"mock": True, "model": "mock", "dialogues": [], "cost_usd": 0.0,
                "cases": {cid: CASES[cid] for cid in ev.SCRIPTS}}
        for cid in ev.SCRIPTS:
            turns, _ = ev.run_dialogue(CASES[cid], PERSONAS["matter_of_fact"], brain, ev.core_turns(cid))
            data["dialogues"].append({"name": f"core_{cid}", "case": cid, "persona": "matter_of_fact", "turns": turns})
        for p in ("anxious", "chatty", "downplayer"):
            turns, _ = ev.run_dialogue(CASES["asthma_daniel"], PERSONAS[p], brain, ev.PERSONALITY_TURNS)
            data["dialogues"].append({"name": f"personality_{p}", "case": "asthma_daniel", "persona": p, "turns": turns})
        rows = ev.score(data)
        self.assertEqual([c[0] for c in ev.CRITERIA], [r["id"] for r in rows])
        self.assertTrue(all(r["measured"] != "-" for r in rows))
        with tempfile.TemporaryDirectory() as tmp:
            ev.REPORT_DIR = Path(tmp)
            text = ev.write_report(data, rows).read_text(encoding="utf-8")
        self.assertIn("| S3 | Selective disclosure |", text)

    def test_every_scripted_fact_exists_in_its_case(self):
        ev = load_evaluate()
        for cid, script in ev.SCRIPTS.items():
            ids = {f["id"] for f in CASES[cid]["facts"]}
            wanted = [f for _, fs in script["targeted"] for f in fs] + script["think"][1] + script["switch"][1]
            self.assertTrue(set(wanted) <= ids, (cid, set(wanted) - ids))


if __name__ == "__main__":
    unittest.main()
