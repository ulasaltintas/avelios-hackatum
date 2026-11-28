"""Detects medical jargon: terms a person without medical training would not know.

Three layers, all code (no LLM):
  1. JARGON: a list of terms that give no other clue (sputum, syncope, malaise, ...).
  2. Word parts: most jargon is built from Greek and Latin parts, so the endings and beginnings below catch
     thousands of words no list has (dysphagia, haematemesis, hepatomegaly, bronchiectasis, ...).
  3. COMMON: words with those parts that most people know (arthritis, diarrhoea, osteoporosis, diagnosis);
     they are never jargon.
looks_medical() is a looser test, only for terms an LLM already suspected: a word with a medical root
(cardi-, gastr-, neur-, ...) counts; everyday words the LLM over-flags ("pastilles", "vitamins") do not.
"""
from __future__ import annotations

import re

JARGON = [
    "dyspnoea", "dyspnea", "orthopnoea", "orthopnea", "tachycardia", "bradycardia",
    "syncope", "presyncope", "haemoptysis", "hemoptysis", "pleuritic", "exertional",
    "nocturnal", "paroxysmal", "myocardial", "infarction", "pericarditis", "pneumothorax",
    "embolism", "bronchospasm", "sputum", "erythema", "oedema", "edema",
    "pyrexia", "febrile", "afebrile", "idiopathic", "aetiology", "etiology", "diaphoresis",
    "cyanosis", "lymphadenopathy", "atopy", "atopic", "rhinitis", "angina", "ischaemic",
    "ischemic", "arrhythmia", "stenosis", "hypertension", "hyperlipidaemia", "hyperlipidemia",
    "dyslipidaemia", "dyslipidemia", "emesis", "malaise", "pulmonary",
    "gastrointestinal", "auscultation", "radiates to", "dysuria", "haematuria", "hematuria",
    "melaena", "melena", "anorexia", "pruritus", "vertigo", "paraesthesia", "paresthesia",
    # no telltale word part, so they need listing
    "radiate", "radiating", "claudication", "tinnitus", "photophobia", "aphasia", "ataxia", "atrophy",
    "productive cough", "coryza", "rigors", "prodrome", "exacerbate", "exacerbates", "exacerbated",
    "exacerbating", "exacerbation", "aortic", "hepatic", "renal", "thoracic", "intercostal", "epigastric",
    "retrosternal", "substernal", "postprandial", "nocturia", "polyuria", "polydipsia", "palpable",
    "bilateral", "unilateral", "acute onset", "contraindicated",
]
# Endings: the stem before them must be at least 2 letters ("aphasia" and "atrophy" are listed above).
_ENDINGS = (r"[a-z]{2,}(?:itis|osis|iasis|algia|aemia|emia|uria|pnoea|pnea|opathy|ectomy|otomy|ostomy|megaly"
            r"|plegia|paresis|rrhoea|rrhea|rrhagia|ptysis|phagia|phasia|kinesia|ectasis|plasia|trophy)")
_BEGINNINGS = (r"(?:dys[a-z]{4,}|tachy[a-z]+|brady[a-z]+|(?:haem|hemat|hemo|hemorrh)[a-z]+"
               r"|(?:hyper|hypo)(?:tens|glyc|thyr|kal|natr|calc|lipid|troph|plas|aesthes|esthes|vol|xi|ton|reflex"
               r"|perfus|phos|mag)[a-z]*)")
# Abbreviations, matched in capitals only ("sob" is a word; "SOB?" is shortness of breath).
ABBREVIATIONS = ["SOB", "SOBOE", "PND", "LOC", "PMH", "TIA", "CVA", "MI", "NSAID", "NSAIDs", "PRN", "OTC", "HPI"]
# Known to most people, though they look medical. Diagnosis names are allowed separately (feedback/checklist.py).
COMMON = {
    "arthritis", "osteoarthritis", "appendicitis", "tonsillitis", "bronchitis", "meningitis", "hepatitis",
    "conjunctivitis", "gastritis", "gastroenteritis", "sinusitis", "laryngitis", "cystitis", "dermatitis",
    "tendonitis", "tendinitis", "colitis", "mastitis", "diagnosis", "diagnoses", "prognosis", "hypnosis",
    "osmosis", "symbiosis", "metamorphosis", "psychosis", "neurosis", "thrombosis", "tuberculosis",
    "osteoporosis", "scoliosis", "cirrhosis", "endometriosis", "fibrosis", "halitosis", "psoriasis",
    "nostalgia", "fibromyalgia", "academia", "anaemia", "anemia", "leukaemia", "leukemia", "homeopathy",
    "osteopathy", "naturopathy", "telepathy", "psychopathy", "vasectomy", "hysterectomy", "mastectomy",
    "appendectomy", "appendicectomy", "tonsillectomy", "colostomy", "lobotomy", "dichotomy", "diarrhoea",
    "diarrhea", "gonorrhoea", "gonorrhea", "paraplegia", "quadriplegia", "dysfunction", "dysfunctional",
    "dyslexia", "dyslexic", "dystopia", "dystopian", "dyspraxia", "haemorrhage", "hemorrhage",
    "haemorrhoids", "hemorrhoids", "haemophilia", "hemophilia", "haemoglobin", "hemoglobin",
}
_WORD = re.compile(
    r"\b(" + "|".join(re.escape(t) for t in sorted(JARGON, key=len, reverse=True))
    + r"|" + _ENDINGS + r"|" + _BEGINNINGS + r")\b", re.IGNORECASE)
_ABBREVIATION = re.compile(r"\b(" + "|".join(sorted(ABBREVIATIONS, key=len, reverse=True)) + r")\b")
# Roots that mark a word as medical. Only used on terms an LLM flagged, never to scan text on its own.
_ROOTS = re.compile(
    r"(cardi|pneum|pulmon|gastr|hepat|nephr|neur|derm|oste|arthr|thorac|thromb|angi|bronch|laryng|pharyng"
    r"|rhin|ophthalm|phleb|cephal|crani|febr|pyrex|syncop|emesis|prurit|haem|hem[oa]|aort|lymph|myel"
    r"|scler|stenos|ectas|dys|ischa?em|oedem|edem|embol|infarct|palpat|auscult)",
    re.IGNORECASE)


def find_jargon(text: str) -> list[str]:
    """The jargon terms in the text, lowercase (abbreviations as written), sorted."""
    text = (text or "").replace("’", "'")
    found = {m.group(1).lower() for m in _WORD.finditer(text)} - COMMON
    return sorted(found | {m.group(1) for m in _ABBREVIATION.finditer(text)})


def looks_medical(term: str) -> bool:
    """For a term an LLM called jargon: does it really look like a medical term? Anything find_jargon finds,
    or a word with a medical root that isn't a known everyday word or a specialist's title ("neurologist")."""
    if find_jargon(term):
        return True
    words = [w for w in re.findall(r"[a-z]+", term.lower()) if w not in COMMON and not w.endswith("ologist")]
    return any(_ROOTS.search(w) for w in words)
