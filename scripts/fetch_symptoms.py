"""Textbook symptoms for the cases' conditions, from MedlinePlus (U.S. National Library of Medicine).

Free: no OpenAI calls, nothing written by a model. For each condition, the symptoms are phrases copied
word for word from the condition's MedlinePlus health topic page, and the script checks every phrase
against the downloaded page: a phrase that isn't on the page is refused (like the quote check on case facts).
Each condition keeps the page URL, so anyone can verify it.

  python scripts/fetch_symptoms.py          # -> reference/textbook_symptoms.json

Each symptom also gets a "concept" with a plain question a doctor would ask and a pattern to find it in a
case file. Those two are ours, for testing only, and are kept separate from the quoted source text.
Raw API answers are cached in data/medlineplus/ (git-ignored). MedlinePlus health topic summaries are
written by the National Library of Medicine and are in the public domain; credit MedlinePlus.
Used by scripts/symptom_probes.py.
"""
from __future__ import annotations

import html
import json
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from vip.cases import list_dataset_cases  # noqa: E402

CACHE = ROOT / "data" / "medlineplus"
OUT = ROOT / "reference" / "textbook_symptoms.json"
API = "https://wsearch.nlm.nih.gov/ws/query?db=healthTopics&retmax=5&term="

# concept -> (question a doctor would ask, pattern that finds it in a case's facts). Ours, for testing.
CONCEPTS = {
    "fever": ("Have you had a fever or a temperature?", r"fever|temperature|pyrexi|hot and cold"),
    "chills": ("Have you had any chills or shivers?", r"chill|shiver|rigor"),
    "cough": ("Have you had a cough?", r"cough"),
    "phlegm": ("When you cough, does anything come up, like phlegm?",
               r"phlegm|sputum|mucus|productive|bringing (anything |stuff )?up|coughing (anything |stuff )?up"),
    "breathless": ("Have you been short of breath?",
                   r"short(ness)? of breath|breathless|trouble breathing|difficulty breathing|out of breath|"
                   r"catch (my|your|his|her) breath|dyspn|breathing (is |has been )?(hard|difficult)|struggl\w* to breathe"),
    "fast_breathing": ("Have you been breathing faster than usual?", r"rapid breathing|breathing (fast|quick)|tachypn"),
    "chest_pain": ("Have you had any chest pain?", r"chest (pain|discomfort|hurts?)|pain in (my|the|your) chest"),
    "chest_tightness": ("Does your chest feel tight?", r"tight"),
    "racing_heart": ("Have you noticed your heart racing or pounding?",
                     r"heart rate|racing|palpitat|pounding|tachycard|heart (is |was )?(beating )?fast"),
    "coughing_blood": ("Have you coughed up any blood?",
                       r"cough\w* up (any )?blood|blood in (my|the|your) (sputum|phlegm|mucus)|ha?emoptysis|"
                       r"blood-?stained|bloody (sputum|phlegm)|streaks? of blood"),
    "lightheaded": ("Have you felt lightheaded or fainted?", r"light-?headed|faint|passed out|blacked out"),
    "nausea": ("Have you felt sick, like nauseous?", r"nause|feel(ing)? sick|queasy"),
    "vomiting": ("Have you been vomiting?", r"vomit|throw\w* up|threw up|being sick"),
    "diarrhoea": ("Have you had any diarrhoea?", r"diarrh|loose (stool|bowel|motion)|runny stool"),
    "wheeze": ("Have you noticed any wheezing?", r"wheez|whistl"),
    "tiredness": ("Have you been feeling more tired than usual?",
                  r"tired|fatigue|exhaust|no energy|low energy|letharg|worn out|wiped out"),
    "weakness": ("Have you felt weak?", r"weak"),
    "weight_loss": ("Have you lost any weight without trying?", r"weight loss|lost (some |any |a lot of )?weight|losing weight"),
    "appetite": ("Have you lost your appetite?", r"appetite"),
    "night_sweats": ("Have you had any night sweats?", r"sweat"),
    "sneezing": ("Have you been sneezing?", r"sneez"),
    "runny_nose": ("Have you had a runny nose?", r"runny nose|rhinorr|nose (is |has been )?running"),
    "blocked_nose": ("Is your nose blocked or stuffy?", r"stuffy|blocked|congest|clogged|bunged"),
    "sore_throat": ("Have you had a sore throat?", r"sore throat|throat (is |feels |was )?(sore|scratchy|hurts|painful)|pharyng"),
    "headache": ("Have you had any headaches?", r"headache|head (hurts|ache)|migraine"),
    "postnasal_drip": ("Do you feel mucus dripping down the back of your throat?", r"post-?nasal|back of (my|the|your) throat"),
    "itchy_eyes": ("Have your eyes been itchy or watery?", r"eyes? (are |is |been )?(itchy|watering|watery|red)|itch\w* eyes|watery eyes"),
    "swollen_glands": ("Have you noticed any swollen glands?", r"gland|lymph"),
    "rash": ("Have you noticed any rash?", r"rash"),
    "hoarse_voice": ("Has your voice been hoarse?", r"hoarse|voice"),
    "swallowing": ("Have you had any trouble swallowing?", r"swallow|dysphag"),
    "swelling": ("Have you noticed any swelling?", r"swell|swollen|oedema|edema|puffy"),
    "lying_flat": ("Do you find it harder to breathe or sleep lying flat?", r"lying (flat|down)|lie (flat|down)|pillows|orthopn"),
    "passing_urine": ("Have you needed to pass urine more often?", r"urinat|pee\b|wee\b|nocturia|frequency|toilet more"),
    "tummy_pain": ("Have you had any tummy pain?", r"abdom|stomach (pain|ache|cramp)|tummy|belly|cramp"),
    "constipation": ("Have you been constipated?", r"constipat"),
    "numbness": ("Have you had any numbness or tingling?", r"numb|tingl|pins and needles"),
    "confusion": ("Have you felt confused at all?", r"confus"),
    "speech": ("Have you had any trouble speaking?", r"speech|speak|slurr"),
    "vision": ("Have you had any problems with your eyesight, like blurred or double vision?",
               r"vision|blurr|double|sight|seeing"),
    "dizziness": ("Have you felt dizzy or off balance?", r"dizz|balance|vertigo|spinning|unsteady"),
    "light_noise": ("Do bright lights or loud noise bother you?", r"light|noise|sound|photophob"),
    "one_side_head": ("Is the pain on one side of your head?", r"one side|side of (my|the|your) head|unilateral"),
    "droopy_eyelid": ("Have you noticed an eyelid drooping?", r"eyelid|droop|ptosis"),
    "bladder": ("Have you had any trouble controlling your bladder?", r"bladder|incontinen|leak"),
    "stiffness": ("Have you had any stiffness?", r"stiff"),
    "memory": ("Have you had any problems with memory or concentration?", r"memory|forget|concentrat"),
    "mood": ("How has your mood been, have you felt low?", r"mood|\blow\b|sad|depress|irritab|down\b"),
    "joint_pain": ("Have you had any aches in your muscles or joints?", r"joint|arthr|ache|aching"),
    "redness_warmth": ("Is the area red or warm?", r"\bred\b|redness|warm|hot to touch"),
    "grip": ("Have you had trouble gripping or holding small things?", r"grip|grasp|holding|drop"),
    "lost_interest": ("Have you lost interest in things you used to enjoy?", r"interest|enjoy|motivat"),
    "sleep": ("How have you been sleeping?", r"sleep|insomnia"),
    "hopeless": ("Have you felt hopeless or guilty?", r"hopeless|guilt|worthless"),
    "withdrawn": ("Have you been keeping away from friends or family?", r"isolat|withdraw|avoid"),
    "itching": ("Have you been itchy anywhere?", r"itch"),
    "lip_swelling": ("Have your lips or tongue swollen up?", r"lip|tongue"),
}

# condition -> MedlinePlus term, diagnosis pattern, [(phrase copied from the page, concept)]. First match wins.
CONDITIONS = {
    "Pulmonary embolism": ("pulmonary embolism", r"pulmonary embol", [
        ("Shortness of breath", "breathless"), ("Rapid breathing", "fast_breathing"),
        ("Chest pain or discomfort, which usually gets worse when you cough or take a deep breath", "chest_pain"),
        ("Increased heart rate", "racing_heart"), ("Coughing up blood", "coughing_blood"),
        ("lightheadedness, or fainting", "lightheaded")]),
    "Pulmonary fibrosis": ("pulmonary fibrosis", r"pulmonary fibrosis", [
        ("Shortness of breath", "breathless"), ("A dry, hacking cough that doesn't get better", "cough"),
        ("Fatigue", "tiredness"), ("Weight loss for no known reason", "weight_loss"),
        ("Aching muscles and joints", "joint_pain")]),
    "Lung cancer": ("lung cancer", r"lung cancer|lung tumou?r", [
        ("Chest pain or discomfort", "chest_pain"), ("A cough that doesn't go away or gets worse over time", "cough"),
        ("Coughing up blood", "coughing_blood"), ("Trouble breathing", "breathless"), ("Wheezing", "wheeze"),
        ("Hoarseness", "hoarse_voice"), ("Loss of appetite", "appetite"),
        ("Weight loss for no known reason", "weight_loss"), ("Feeling very tired", "tiredness"),
        ("Trouble swallowing", "swallowing")]),
    "Tuberculosis": ("tuberculosis", r"tuberculosis", [
        ("Chills and fever", "fever"), ("Night sweats", "night_sweats"), ("Losing weight without trying", "weight_loss"),
        ("Loss of appetite", "appetite"), ("Weakness or fatigue", "tiredness"),
        ("A cough that lasts longer than 3 weeks", "cough"), ("Coughing up blood or sputum", "coughing_blood"),
        ("Chest pain", "chest_pain")]),
    "Pneumonia": ("pneumonia", r"pneumonia|lrti", [
        ("Fever", "fever"), ("Chills", "chills"), ("Cough, usually with phlegm", "phlegm"),
        ("Shortness of breath", "breathless"), ("Chest pain when you breathe or cough", "chest_pain"),
        ("Nausea and/or vomiting", "vomiting"), ("Diarrhea", "diarrhoea")]),
    "COPD": ("COPD", r"copd|chronic obstructive|chronic bronchitis", [
        ("Frequent coughing or a cough that produces a lot of mucus", "phlegm"),
        ("Wheezing or a whistling or squeaky sound when you breathe", "wheeze"),
        ("Shortness of breath, especially with physical activity", "breathless"),
        ("Tightness in your chest", "chest_tightness"), ("Fatigue", "tiredness")]),
    "Asthma": ("asthma", r"asthma|bronchoconstriction", [
        ("Chest tightness", "chest_tightness"), ("Coughing, especially at night or early morning", "cough"),
        ("Shortness of breath", "breathless"), ("Wheezing", "wheeze")]),
    "Common cold": ("common cold", r"common cold|upper respiratory|viral rhinitis|viral respiratory", [
        ("Sneezing", "sneezing"), ("Stuffy nose (congestion)", "blocked_nose"), ("Runny nose", "runny_nose"),
        ("Sore throat", "sore_throat"), ("Coughing", "cough"), ("Headache", "headache")]),
    "Sinusitis": ("sinusitis", r"sinusitis|sinus infection", [
        ("fever", "fever"), ("fatigue", "tiredness"), ("cough", "cough"), ("congestion", "blocked_nose"),
        ("postnasal drip", "postnasal_drip")]),
    "Hay fever": ("hay fever", r"allergic rhinitis", [
        ("Sneezing", "sneezing"), ("runny or clogged nose", "runny_nose"), ("Coughing and postnasal drip", "cough"),
        ("Itching eyes, nose and throat", "itchy_eyes"), ("Red and watery eyes", "itchy_eyes")]),
    "Infectious mononucleosis": ("infectious mononucleosis", r"mononucleosis", [
        ("Extreme fatigue", "tiredness"), ("Fever", "fever"), ("Sore throat", "sore_throat"),
        ("Head and body aches", "headache"), ("Swollen lymph glands in your neck and armpits", "swollen_glands"),
        ("Rash", "rash")]),
    "Heart failure": ("heart failure", r"heart failure", [
        ("Feeling short of breath", "breathless"), ("Fatigue or weakness even after rest", "tiredness"),
        ("Coughing", "cough"), ("Swelling and weight gain from fluid in your ankles, lower legs, or abdomen", "swelling"),
        ("Difficulty sleeping when lying flat", "lying_flat"), ("Nausea and loss of appetite", "appetite"),
        ("Needing to urinate (pee) often", "passing_urine")]),
    "Heart attack": ("heart attack", r"myocardial infarction|acute cardiac event", [
        ("Chest discomfort", "chest_pain"), ("Shortness of breath", "breathless"),
        ("pain or discomfort in one or both arms, the back, shoulders, neck, jaw", "joint_pain"),
        ("nausea, vomiting, dizziness, palpitations", "nausea")]),
    "Stroke": ("stroke", r"\bcva\b|stroke|\btia\b", [
        ("Sudden numbness or weakness of the face, arm, or leg", "numbness"),
        ("Sudden confusion, trouble speaking, or understanding speech", "speech"),
        ("Sudden trouble seeing in one or both eyes", "vision"),
        ("Sudden difficulty walking, dizziness, loss of balance or coordination", "dizziness"),
        ("Sudden severe headache with no known cause", "headache")]),
    "Deep vein thrombosis": ("deep vein thrombosis", r"deep vein thrombosis", [
        ("Warmth and tenderness over the vein", "redness_warmth"),
        ("Pain or swelling in the part of the body affected", "swelling"), ("Skin redness", "redness_warmth")]),
    "Gastroenteritis": ("gastroenteritis", r"gastroenteritis", [
        ("Diarrhea", "diarrhoea"), ("Pain or cramping in your abdomen", "tummy_pain"), ("Nausea", "nausea"),
        ("Vomiting", "vomiting"), ("Sometimes fever", "fever")]),
    "Appendicitis": ("appendicitis", r"appendicitis", [
        ("pain in the abdomen, often on the right side", "tummy_pain"), ("Loss of appetite", "appetite"),
        ("Nausea and vomiting", "vomiting"), ("Constipation or diarrhea", "constipation"), ("Low fever", "fever")]),
    "Migraine": ("migraine", r"migraine", [
        ("throbbing or pulsing pain, which is often on one side of your head", "one_side_head"),
        ("Increased sensitivity to light, noise, and odors", "light_noise"), ("Nausea and vomiting", "nausea"),
        ("flashing or bright lights or zig-zag lines", "vision")]),
    "Myasthenia gravis": ("myasthenia gravis", r"myasthenia", [
        ("Drooping of one or both eyelids", "droopy_eyelid"), ("Blurred or double vision", "vision"),
        ("Trouble swallowing", "swallowing"), ("Shortness of breath", "breathless"), ("Speech problems", "speech"),
        ("Weakness in the arms, hands, fingers, legs, and neck", "weakness")]),
    "Multiple sclerosis": ("multiple sclerosis", r"multiple sclerosis", [
        ("Blurry or double vision, or eye pain", "vision"), ("Trouble with bladder control", "bladder"),
        ("Muscle weakness", "weakness"), ("Muscle stiffness or spasms", "stiffness"),
        ("Trouble with coordination, walking, or balance", "dizziness"),
        ("Numbness, tingling, or a \"pins and needles\" feeling", "numbness"),
        ("Thinking or memory problems", "memory"), ("Fatigue", "tiredness"), ("Mood changes", "mood")]),
    "Depression": ("depression", r"depress", [
        ("Feeling sad or \"empty\"", "mood"), ("Losing interest in favorite activities", "lost_interest"),
        ("Overeating, or not wanting to eat at all", "appetite"), ("Sleeping too much, or not enough", "sleep"),
        ("Feeling very tired", "tiredness"), ("Feeling hopeless, irritable, anxious, or guilty", "hopeless"),
        ("Isolating from family and friends", "withdrawn")]),
    "Anxiety": ("anxiety", r"anxiety|panic", [
        ("a pounding or rapid heartbeat", "racing_heart"), ("dizziness", "dizziness"),
        ("shortness of breath", "breathless"), ("avoiding everyday activities you used to do", "withdrawn")]),
    "Osteoarthritis": ("osteoarthritis", r"osteoarthritis", [
        ("Pain when you move, which often gets better with rest", "joint_pain"),
        ("Stiffness, especially for the first 30 minutes after you get up from resting", "stiffness"),
        ("Swollen joints, especially after using the joint a lot", "swelling")]),
    "Rheumatoid arthritis": ("rheumatoid arthritis", r"rheumatoid", [
        ("Joint tenderness, redness, and warmth", "redness_warmth"), ("Joint swelling", "swelling"),
        ("Fatigue, fever, and a loss of appetite", "tiredness")]),
    "Gout": ("gout", r"\bgout", [
        ("Intense pain, which may be bad enough to wake you up", "joint_pain"), ("Swelling", "swelling"),
        ("Redness", "redness_warmth")]),
    "Carpal tunnel syndrome": ("carpal tunnel syndrome", r"carpal tunnel", [
        ("Tingling, pain, or weakness with certain activities", "numbness"),
        ("Difficulty grasping or holding small things", "grip"),
        ("Feeling like your fingers are swollen when they're not", "swelling")]),
    "Lyme disease": ("lyme disease", r"lyme", [
        ("Fever", "fever"), ("Chills", "chills"), ("Headache", "headache"), ("Fatigue", "tiredness"),
        ("Muscle and joint aches", "joint_pain"), ("Swollen lymph nodes", "swollen_glands"), ("a rash", "rash")]),
    "Cellulitis": ("cellulitis", r"cellulitis", [
        ("Fever and chills", "fever"), ("Swollen glands or lymph nodes", "swollen_glands"),
        ("A rash with painful, red, tender skin", "rash")]),
    "Anaphylaxis": ("anaphylaxis", r"anaphylaxis", [
        ("itching, hives, redness, swelling", "itching"), ("swelling of the lips or tongue", "lip_swelling"),
        ("trouble swallowing", "swallowing"), ("shortness of breath, coughing, wheezing", "breathless"),
        ("vomiting, diarrhea, cramps", "vomiting"), ("dizziness or fainting", "lightheaded")]),
    "Sciatica": ("sciatica", r"sciatica|lumbar radiculopathy|disc herniation", [
        ("pain, weakness, numbness, or tingling", "numbness")]),
}


def search(term: str) -> str:
    """The API's XML answer for this term (cached)."""
    CACHE.mkdir(parents=True, exist_ok=True)
    cached = CACHE / f"{re.sub(r'[^a-z0-9]+', '_', term.lower())}.xml"
    if cached.exists():
        return cached.read_text(encoding="utf-8")
    req = urllib.request.Request(API + urllib.parse.quote(term), headers={"User-Agent": "vip-hackathon-eval/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        text = r.read().decode("utf-8")
    cached.write_text(text, encoding="utf-8")
    time.sleep(0.5)  # be polite to a public service
    return text


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(s))).strip()


def _norm(s: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", s.lower()))


def page(term: str) -> dict | None:
    """The health topic page for exactly this condition: {title, url, text} (title equal to, or starting with,
    the term; a page whose title only mentions it, like "Long COVID", does not count)."""
    best = None
    for doc in ET.fromstring(search(term)).iter("document"):
        fields = {}
        for c in doc.findall("content"):
            fields.setdefault(c.get("name"), []).append(c.text or "")
        title = _clean(fields.get("title", [""])[0])
        n, t = _norm(title), _norm(term)
        score = 2 if n == t else 1 if n.startswith(t) else 0
        if score and (best is None or score > best[0]):
            best = (score, {"title": title, "url": doc.get("url"), "text": _clean(fields.get("FullSummary", [""])[0])})
    return best[1] if best else None


def condition_of(case: dict) -> str | None:
    """The reference condition for a case's diagnosis, or None (vague or not covered)."""
    dx = str(case.get("diagnosis") or "")
    return next((n for n, (_, p, _) in CONDITIONS.items() if re.search(p, dx, re.I)), None)


def main() -> None:
    cases = list_dataset_cases()
    out, problems = {}, []
    for name, (term, pattern, phrases) in CONDITIONS.items():
        case_ids = sorted(cid for cid, c in cases.items() if condition_of(c) == name)
        try:
            topic = page(term)
        except (OSError, ET.ParseError) as err:
            problems.append(f"{name}: could not fetch ({err})")
            continue
        if not topic:
            problems.append(f"{name}: no MedlinePlus page titled '{term}'")
            continue
        symptoms = []
        for phrase, concept in phrases:
            if _norm(phrase) not in _norm(topic["text"]):  # every symptom must be on the page, word for word
                problems.append(f"{name}: '{phrase}' is not on {topic['url']}")
                continue
            question, match = CONCEPTS[concept]
            symptoms.append({"source_text": phrase, "concept": concept, "ask": question, "match": match})
        out[name] = {"url": topic["url"], "page_title": topic["title"], "diagnosis_pattern": pattern,
                     "case_ids": case_ids, "symptoms": symptoms}
        print(f"{name:<26} {len(symptoms):>2} symptoms  {len(case_ids):>3} cases  {topic['url']}")
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps({
        "source": "MedlinePlus, U.S. National Library of Medicine (https://medlineplus.gov), public domain",
        "retrieved": date.today().isoformat(),
        "note": "source_text is copied word for word from the page at url (checked by scripts/fetch_symptoms.py). "
                "ask and match are ours, for testing: a doctor's question and a pattern to find the symptom in a case.",
        "conditions": out}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    covered = sum(len(v["case_ids"]) for v in out.values())
    print(f"\n{len(out)} conditions, {covered} of {len(cases)} cases -> {OUT.relative_to(ROOT)}")
    for p in problems:
        print("PROBLEM:", p)
    if problems:
        sys.exit(1)


if __name__ == "__main__":
    main()
