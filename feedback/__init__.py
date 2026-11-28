"""Everything that happens after the consultation: which facts came out (coverage.py), written feedback
(written.py), the communication checklist (checklist.py) and whether the student told the patient the right
diagnosis (diagnosis.py). See feedback/SCORING.md."""
from .checklist import ask_checklist, evaluate_session, score_checklist
from .diagnosis import judge_diagnosis
from .coverage import assess_coverage, assessment_from_revealed, coverage, evidence_ok, key_facts, quote_found
from .written import llm_feedback

__all__ = ["ask_checklist", "assess_coverage", "assessment_from_revealed", "coverage", "evidence_ok", "key_facts",
           "evaluate_session", "judge_diagnosis", "llm_feedback", "quote_found", "score_checklist",
           "MIN_STUDENT_TURNS"]

# Below this many student questions there is too little conversation to evaluate: no feedback is given.
MIN_STUDENT_TURNS = 3
