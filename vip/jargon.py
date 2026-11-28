"""Detects medical jargon a lay patient should not use."""
from __future__ import annotations

import re

# Terms a typical patient would not say. Common disease names people know
# (asthma, diabetes, eczema, heart attack) are deliberately NOT listed.
JARGON = [
    "dyspnoea", "dyspnea", "orthopnoea", "orthopnea", "tachycardia", "bradycardia",
    "syncope", "presyncope", "haemoptysis", "hemoptysis", "pleuritic", "exertional",
    "nocturnal", "paroxysmal", "myocardial", "infarction", "pericarditis", "pneumothorax",
    "embolism", "exacerbation", "bronchospasm", "sputum", "erythema", "oedema", "edema",
    "pyrexia", "febrile", "afebrile", "idiopathic", "aetiology", "etiology", "diaphoresis",
    "cyanosis", "lymphadenopathy", "atopy", "atopic", "rhinitis", "angina", "ischaemic",
    "ischemic", "arrhythmia", "stenosis", "hypertension", "hyperlipidaemia", "hyperlipidemia",
    "dyslipidaemia", "dyslipidemia", "emesis", "malaise", "cardiac", "pulmonary",
    "gastrointestinal", "auscultation", "radiates to", "dysuria", "haematuria", "hematuria",
    "melaena", "melena", "anorexia", "pruritus", "vertigo", "paraesthesia", "paresthesia",
]
_PATTERN = re.compile(r"\b(" + "|".join(re.escape(t) for t in JARGON) + r")\b", re.IGNORECASE)


def find_jargon(text: str) -> list[str]:
    return sorted({m.group(1).lower() for m in _PATTERN.finditer(text or "")})
