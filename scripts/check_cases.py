"""Consistency check for the real-interview cases. Free: reads files only.

Finds details that contradict each other, e.g. a retired 30-year-old, a pregnant man, a 20-year-old with
grandchildren, a female patient called Oliver, a missing gender. Most come from values filled in by
fill_missing.py; some from the extraction itself.

  python scripts/check_cases.py             # report problems in all case folders
  python scripts/check_cases.py primock57   # one folder
Exit code 1 if anything is found, so it can run in tests.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from vip.cases import claims_diagnosis, diagnosis_known, mentions_diagnosis  # noqa: E402
from fill_missing import CASE_DIRS, NAMES, NOT_A_NAME, ROOT, _age_number  # noqa: E402

FEMALE_ONLY = re.compile(r"\b(pregnan\w*|my periods?|menstrua\w*|hysterectomy|miscarriage|menopaus\w*|"
                         r"breastfeed\w*|my (?:womb|uterus|ovaries))\b", re.IGNORECASE)
MALE_ONLY = re.compile(r"\b(my prostate|prostate (?:problem|issue|cancer|enlarge\w*)|erectile|testic\w*)\b",
                       re.IGNORECASE)
GRANDCHILD = re.compile(r"\bgrand(child|children|kid|kids|son|daughter)\b", re.IGNORECASE)


def _own_words(case: dict) -> str:
    """What the patient says about themselves (lay wording, without family history: "my uncle had prostate
    cancer" says nothing about the patient's sex)."""
    return " ".join(f["lay"] for f in case["facts"] if f["category"] != "family history")


def problems(case: dict) -> list[str]:
    p, found = case["patient"], []
    gender = str(p.get("gender") or "").lower()
    age = _age_number(p.get("age"))
    job = str(p.get("occupation") or "").lower()
    name = str(p.get("name") or "").strip()
    carer = str(case.get("speaker", "patient")).strip().lower() != "patient"

    if gender not in ("female", "male"):
        found.append(f"gender is {p.get('gender')!r}")
    if age is None:
        found.append(f"age is {p.get('age')!r}")
    if not name or NOT_A_NAME.match(name):
        found.append(f"name is {name!r}")
    for g, other in (("female", "male"), ("male", "female")):
        if gender == g and name.split(" ")[0] in NAMES[other]:
            found.append(f"{g} patient with the {other} name {name}")

    if not carer:  # these clues are about the speaker, so only check them when the patient speaks
        words = _own_words(case)
        if gender == "male" and FEMALE_ONLY.search(words):
            found.append(f"male, but: {FEMALE_ONLY.search(words).group(0)!r}")
        if gender == "female" and MALE_ONLY.search(words):
            found.append(f"female, but: {MALE_ONLY.search(words).group(0)!r}")
        if age is not None and age < 16 and re.search(r"\b(my (work|job|boss)|at work|from work)\b", words, re.I):
            found.append(f"aged {age} but talks about their work")
        if age is not None and age < 40 and GRANDCHILD.search(words):
            found.append(f"age {age} with grandchildren")
        if age is not None and age > 55 and re.search(r"\bpregnan", words, re.IGNORECASE) \
                and not re.search(r"\b(not|never|no)\b[^.]*pregnan", words, re.IGNORECASE):
            found.append(f"age {age} and pregnant")

    if age is not None:
        if "retired" in job and age < 50:
            found.append(f"retired at {age}")
        if re.search(r"\bpupil\b|school ?child", job) and age >= 19:
            found.append(f"school pupil aged {age}")
        if re.search(r"\b(university|college) student\b", job) and not 16 <= age <= 45:
            found.append(f"student aged {age}")
        if job and not re.search(r"pupil|student|retired|child|none|unemployed|preschool|nursery|toddler|"
                                 r"kindergarten|school|baby|home", job) and age < 16:
            found.append(f"works as {job!r} aged {age}")
        if age < 3 and job and "baby" not in job:
            found.append(f"occupation {job!r} for a {age}-year-old")
        if carer and re.search(r"\b(mother|father|mum|mom|dad|parent)\b", str(case.get("speaker")), re.IGNORECASE) \
                and age > 25:
            found.append(f"a parent speaks for a patient aged {age}")
    gen = {f.get("id"): f for f in case["facts"] if f.get("generated")}
    dx = case.get("diagnosis") or ""
    if dx and case.get("diagnosis_known"):  # known condition: named only in past illnesses and medicines
        for f in case["facts"]:
            if f["category"] not in ("past medical history", "medication", "family history", "negatives") \
                    and mentions_diagnosis(f["lay"], dx):
                found.append(f"'{f['id']}' ({f['category']}) names the known condition; it may only come up when "
                             "the doctor asks about medical history or medicines")
                break
    if dx and not diagnosis_known(case):  # an AI-written fact must not talk as if the patient has a diagnosis
        for f in case["facts"]:                # they were never told (real recordings are left alone)
            ai = f.get("added_by_ai") or f.get("generated") or str(case.get("case_id", "")).startswith("gen_")
            if ai and f["category"] not in ("family history", "negatives") and claims_diagnosis(f["lay"], dx):
                found.append(f"'{f['id']}' says the patient has {dx}, but the case never tells them so "
                             "(add it as a past illness if they know it)")
                break
    ai_written = str(case.get("source") or "") in ("teacher", "generated") or str(case.get("case_id", "")).startswith("gen_")
    for f in case["facts"]:  # an AI-written fact that contradicts itself (real patients may say both, and mean it)
        if (f.get("added_by_ai") or (ai_written and not str(case.get("source")) == "teacher")) and re.search(r"comes and goes|on and off|intermittent", f["lay"], re.I) and \
                re.search(r"\b(constant|all the time|never stops|continuous)", f["lay"], re.I) and \
                not re.search(r"not constant|isn't constant|wasn't constant", f["lay"], re.I):
            found.append(f"'{f['id']}' says both 'comes and goes' and 'constant'")
    if age is not None and age >= 16 and p.get("height_cm") and p.get("weight_kg"):  # body size vs the case's words
        bmi = p["weight_kg"] / (p["height_cm"] / 100) ** 2
        own = " ".join(f"{f['clinical']} {f['lay']}" for f in case["facts"]
                       if not f.get("generated") and f["category"] != "family history")
        if re.search(r"\bobes", own, re.I) and not re.search(r"\b(not|no) obes", own, re.I) and bmi < 30:
            found.append(f"obese, but BMI {bmi:.1f}")
        if re.search(r"overweight", own, re.I) and bmi < 25:
            found.append(f"overweight, but BMI {bmi:.1f}")
        if re.search(r"underweight|\bthin\b|malnourish|cachex", own, re.I) and bmi > 21:
            found.append(f"underweight, but BMI {bmi:.1f}")
        if re.search(r"left[- ]handed", own, re.I) and p.get("handedness") != "left":
            found.append("left-handed in the case, not in the profile")
    positive = " ".join(f["clinical"] for f in case["facts"] if not f.get("generated")
                        and f["category"] not in ("family history", "negatives")
                        and not re.match(r"\s*(no|not|never|denies|nil|none|without)\b", f["clinical"], re.I))
    ill = re.search(r"\b(diabet\w*|hypertension|high blood pressure|asthma|copd|epilep\w*|heart failure|"
                    r"atrial fibrillation|hypothyroid\w*|arthritis|kidney disease)\b", positive, re.I)
    if ill and gen.get("pmh_none_known", {}).get("lay", "").startswith("No, I've always"):
        found.append(f"'always healthy' added, but the case mentions {ill.group(0)}")
    if ill and gen.get("regular_medication", {}).get("clinical", "").startswith("No regular"):
        found.append(f"'no regular medication' added, but the case mentions {ill.group(0)}")
    if not carer and gender == "female" and re.search(r"\bmy wife\b", _own_words(case), re.I) \
            and not re.search(r"\bmy husband\b", _own_words(case), re.I) and "gender" in (case.get("generated") or {}):
        found.append("a female patient with a guessed gender talks about 'my wife'")
    if age is not None and age < 16:
        if not carer:
            found.append(f"a {age}-year-old speaks for themselves")
        carer_info = case.get("carer") or {}
        if not carer_info.get("name"):
            found.append("a child without a parent profile")
        lay = " ".join(f["lay"] for f in case["facts"])
        if carer_info.get("relation") == "mother" and re.search(r"\bmy wife\b", lay, re.I) or \
                carer_info.get("relation") == "father" and re.search(r"\bmy husband\b", lay, re.I):
            found.append(f"the {carer_info['relation']} talks about 'my wife/husband'")
    return found


def unused_child(case: dict) -> bool:
    """Children are used now (a parent answers), so every case is checked."""
    return False


def main() -> None:
    dirs = sys.argv[1:] or CASE_DIRS
    total, bad, children = 0, 0, 0
    for d in dirs:
        for path in sorted((ROOT / "cases" / d).glob("*.json")):
            case = json.loads(path.read_text(encoding="utf-8"))
            total += 1
            if unused_child(case) and not [i for i in problems(case) if i.startswith(("gender", "age is", "name"))]:
                children += 1
                continue
            issues = problems(case)
            if issues:
                bad += 1
                filled = ",".join(k for k, v in (case.get("generated") or {}).items() if v) or "-"
                print(f"{case['case_id']:<28} [filled: {filled}]  " + "; ".join(issues))
    print(f"\n{total} cases checked, {bad} with problems "
          f"({children} under 16 are not used by the app; only their name, age and gender were checked)")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
