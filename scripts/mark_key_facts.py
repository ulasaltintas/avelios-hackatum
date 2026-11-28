"""Mark the key facts of case files that have none, carefully (accuracy over coverage).

A key fact is one a student should elicit in the history because it matters for the diagnosis: the main
complaint and its defining features, facts that tell this diagnosis apart from likely alternatives, red
flags, and decisive risk factors or exposures. The results screen scores history on key facts only.

How (two LLM calls per case, temperature 0, ids restricted to the case's own facts):
  1. pick:   choose 1-6 facts, each with a type and a reason. Filled-in default facts are never offered.
             When the diagnosis was inferred (not stated in the interview), only facts that matter whatever
             the exact diagnosis may be chosen.
  2. verify: a separate call re-judges each pick on its own; only confirmed picks are kept.
  Every case keeps at least one key fact: if nothing is confirmed, the main complaint is kept (labelled).

Each key fact gets "importance": "key" and a "key_reason"; the case gets "key_facts_marked" (script, model,
date). Then the key facts are summarised into 2-4 "key_points" (a short label each, grouping related key
facts, e.g. "Breathing: worse on deep breath, short of breath") - the list the results screen shows. This also
runs for cases that already had key facts but no key points. A review report goes to
reports/key_facts_<time>.md (+ .json).

Labels and duplicates (one more call, also on its own with --relabel): many auto-extracted facts are labelled
with a topic only ("onset of discomfort") or overlap ("acute onset chest discomfort"). Each key fact gets a
"key_label" written from the patient's actual answer ("Onset: a couple of hours"), which the results screen
shows; code keeps the old label if the new one has a number or time that is not in the case. A key fact that
says the same as another key fact stops being key ("key_duplicate_of"), and the key points are regrouped.

  python scripts/mark_key_facts.py --dry-run --limit 5     # show what it would choose, write nothing
  python scripts/mark_key_facts.py --ids RES0119 CAR0001   # just these cases
  python scripts/mark_key_facts.py                         # every case without key facts (~$0.01 each)
  python scripts/mark_key_facts.py --relabel --dry-run --ids PM57_day4_consultation01   # labels + duplicates
  python scripts/mark_key_facts.py --relabel                # every case without key labels yet
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from vip.config import ROOT, chat_cost, get_settings  # noqa: E402
from vip.openai_api import OpenAIClient, trace_context  # noqa: E402

CASE_DIRS = [ROOT / "cases", ROOT / "cases" / "generated",
             *(ROOT / "cases" / d for d in ("fareez", "primock57", "agentclinic"))]
REPORTS = ROOT / "reports"
KINDS = ["main_complaint", "discriminating", "red_flag", "risk_factor"]
MAX_KEY = 6

PICK_PROMPT = """You are a senior clinical examiner marking an OSCE history-taking station.
From the case facts below, choose the KEY facts: the ones a student taking this history must elicit
because they matter for the diagnosis. Allowed types:
- main_complaint: the presenting complaint and its defining features (onset, duration, character)
- discriminating: a feature that clearly tells this diagnosis apart from the likely alternatives
- red_flag: a danger sign the student must ask about
- risk_factor: a decisive risk factor or exposure for this diagnosis
Be strict: choose between 1 and 6 facts, and only facts you are confident about. Accuracy matters more
than coverage: if you are unsure about a fact, leave it out. Do NOT choose general background (job,
living situation, immunisations, routine negatives) unless it is decisive for this diagnosis.
For each choice give a one-sentence reason saying why it matters for THIS diagnosis."""

INFERRED_NOTE = """
The diagnosis below was INFERRED, not confirmed. Choose only facts that would be key whatever the exact
diagnosis is (the main complaint and its defining features, clear red flags)."""

VERIFY_PROMPT = """You are checking another examiner's choice of KEY facts for an OSCE history-taking station.
For each chosen fact, decide on its own whether a clinical examiner would clearly expect a student to
elicit it because it materially matters for this diagnosis (main complaint and its defining features, a
discriminating feature, a red flag, or a decisive risk factor). keep = true only if this is clearly so.
When in doubt, keep = false."""


GROUP_PROMPT = """You summarise the KEY facts of a simulated-patient case into a short list of key points for
a medical student's feedback. Group by topic: put facts about the same symptom, body system or theme into one
point (e.g. "pain worse on a deep breath" and "trouble breathing" -> "Breathing: pain on deep breath, short
of breath"; onset, character and location of a pain -> one point). Make 2-4 points (1 if there is only one
topic; never more points than facts). Each point: a short plain label of at most 8 words that summarises ONLY
its facts, and the ids of its facts. Every fact must be in exactly one point. Do not add information that is
not in the facts."""


def _group_schema(ids: list[str]) -> dict:
    return {"type": "object", "additionalProperties": False, "required": ["points"], "properties": {"points": {
        "type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["label", "fact_ids"],
            "properties": {"label": {"type": "string"},
                           "fact_ids": {"type": "array", "items": {"type": "string", "enum": ids}}}}}}}


def group(client: OpenAIClient, model: str, case: dict) -> tuple[list[dict], float]:
    """Summarise the case's key facts into key points. Code makes sure every key fact is in exactly one point."""
    key = [f for f in case["facts"] if f.get("importance") == "key"]
    if len(key) <= 1:
        return [{"label": (f.get("key_label") or f["clinical"]).rstrip("."), "fact_ids": [f["id"]]} for f in key], 0.0
    ids = [f["id"] for f in key]
    facts = "\n".join(f"- {f['id']} [{f['category']}] {f.get('key_label') or f['clinical']}" for f in key)
    with trace_context(case["case_id"], app="mark-key-facts", case=case["case_id"]):
        result, usage = client.chat_json(model, [
            {"role": "system", "content": GROUP_PROMPT},
            {"role": "user", "content": f"DIAGNOSIS: {case.get('diagnosis') or 'not given'}\n\nKEY FACTS\n{facts}"}],
            "key_points", _group_schema(ids), temperature=0)
    points, used = [], set()
    for point in result["points"]:
        fact_ids = [i for i in dict.fromkeys(point["fact_ids"]) if i in ids and i not in used]
        if fact_ids and point["label"].strip():
            points.append({"label": point["label"].strip().rstrip("."), "fact_ids": fact_ids})
            used.update(fact_ids)
    by_id = {f["id"]: f for f in key}
    points += [{"label": (by_id[i].get("key_label") or by_id[i]["clinical"]).rstrip("."), "fact_ids": [i]}
               for i in ids if i not in used]
    return points, chat_cost(model, usage)


LABEL_PROMPT = """You write the labels of the KEY facts of a simulated-patient case, for a medical student's
feedback screen. Each fact has a clinical label (sometimes only a topic, like "onset of discomfort") and the
patient's own answer from the case.
- label: a short plain label (at most 10 words) that states the ACTUAL finding, combining the clinical label
  and the patient's answer, as "Topic: finding" when that reads best ("Onset: a couple of hours ago",
  "Character: pressure, not pain", "Severity: 7/10", "Rash: upper back, since last night"), or just the
  finding ("Chest discomfort"). Keep every finding of the clinical label (location, side, timing) and add the
  answer's specifics, but leave out what ANOTHER key fact states (if another fact is about the onset, this
  label says "Chest discomfort", not "Chest discomfort: acute onset"): no two labels may overlap. Use ONLY
  information in that fact's own label and answer; never add details. Keep numbers exactly.
- same_as: the id of ANOTHER key fact if this fact's finding is already fully stated by that fact, i.e. a
  duplicate ("pain for just over a week" and "pain started about 8 days ago" are the same duration);
  otherwise "". A fact that only shares a topic is NOT a duplicate ("chest discomfort" and "onset of the
  discomfort: a couple of hours" are different findings). Of two duplicates, mark the less specific one."""


def _label_schema(ids: list[str]) -> dict:
    return {"type": "object", "additionalProperties": False, "required": ["facts"], "properties": {"facts": {
        "type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["id", "label", "same_as"],
            "properties": {"id": {"type": "string", "enum": ids}, "label": {"type": "string"},
                           "same_as": {"type": "string", "enum": ["", *ids]}}}}}}


_NUMBER_WORDS = set("""zero one two three four five six seven eight nine ten eleven twelve fifteen twenty thirty
forty fifty sixty seventy eighty ninety hundred half once twice couple few several second seconds minute minutes
hour hours day days week weeks month months year years""".split())


_DIGITS = {w: str(n) for n, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve".split())}
_DIGITS.update({"fifteen": "15", "twenty": "20", "thirty": "30", "forty": "40", "fifty": "50", "sixty": "60",
                "seventy": "70", "eighty": "80", "ninety": "90", "hundred": "100"})


def _quantities(text: str) -> set[str]:
    """Numbers and time words, with number words as digits ("seven out of ten" = "7/10"), plurals as singular."""
    words = re.findall(r"[a-z0-9]+", text.lower())
    return {_DIGITS.get(w, w).removesuffix("s") if not w.isdigit() else w
            for w in words if w.isdigit() or w in _NUMBER_WORDS}


def label_key_facts(client: OpenAIClient, model: str, case: dict) -> tuple[dict, list[dict], float]:
    """A label from the patient's actual answer for each key fact, and the key facts that duplicate another.
    Returns ({id: label}, [{id, same_as}], cost). Code keeps the old label if the new one has a number or time
    that is not in the fact's own label or answer, and never drops the last key fact."""
    key = [f for f in case["facts"] if f.get("importance") == "key"]
    if not key:
        return {}, [], 0.0
    ids = [f["id"] for f in key]
    facts = "\n".join(f"- {f['id']}: {f['clinical']} | patient's answer: \"{(f.get('lay') or '').strip()}\""
                      for f in key)
    with trace_context(case["case_id"], app="mark-key-facts", case=case["case_id"]):
        result, usage = client.chat_json(model, [
            {"role": "system", "content": LABEL_PROMPT},
            {"role": "user", "content": f"DIAGNOSIS: {case.get('diagnosis') or 'not given'}\n\nKEY FACTS\n{facts}"}],
            "key_fact_labels", _label_schema(ids), temperature=0)
    by_id = {f["id"]: f for f in key}
    labels, dropped = {}, []
    for item in result["facts"]:
        f = by_id.get(item["id"])
        label = item["label"].strip().rstrip(".")
        if f and label and len(label.split()) <= 14 and \
                _quantities(label) <= _quantities(f["clinical"] + " " + (f.get("lay") or "")):
            labels[f["id"]] = label[:1].upper() + label[1:]
    kept = set(ids)
    for item in result["facts"]:  # a duplicate of a fact that itself stays key; at least one key fact remains
        i, other = item["id"], item["same_as"]
        if other and other != i and other in kept and i in kept and len(kept) > 1:
            kept.discard(i)
            dropped.append({"id": i, "same_as": other})
    return labels, dropped, chat_cost(model, usage)


def _apply_labels(case: dict, labels: dict, dropped: list[dict]) -> None:
    same = {d["id"]: d["same_as"] for d in dropped}
    for f in case["facts"]:
        if f["id"] in same:
            f["importance"], f["key_duplicate_of"] = "supporting", same[f["id"]]
            f.pop("key_reason", None)
            f.pop("key_label", None)
        elif f["id"] in labels:
            f["key_label"] = labels[f["id"]]
    case["key_labels_done"] = time.strftime("%Y-%m-%d")


def needs_labels(case: dict) -> bool:
    return any(f.get("importance") == "key" for f in case.get("facts", [])) and not case.get("key_labels_done")


def _pick_schema(ids: list[str]) -> dict:
    return {"type": "object", "additionalProperties": False, "required": ["picks"], "properties": {"picks": {
        "type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["id", "kind", "reason"],
            "properties": {"id": {"type": "string", "enum": ids}, "kind": {"type": "string", "enum": KINDS},
                           "reason": {"type": "string"}}}}}}


def _verify_schema(ids: list[str]) -> dict:
    return {"type": "object", "additionalProperties": False, "required": ["checks"], "properties": {"checks": {
        "type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["id", "keep", "reason"],
            "properties": {"id": {"type": "string", "enum": ids}, "keep": {"type": "boolean"},
                           "reason": {"type": "string"}}}}}}


def candidates(case: dict) -> list[dict]:
    """Facts that may be key: never the filled-in defaults (marked generated by scripts/fill_missing.py)."""
    filled = set(case.get("generated", {}).get("history", []) or [])
    return [f for f in case["facts"] if not f.get("generated") and f["id"] not in filled]


def needs_marking(case: dict) -> bool:
    return bool(case.get("facts")) and not any(f.get("importance") == "key" for f in case["facts"])


def needs_points(case: dict) -> bool:
    return bool(case.get("facts")) and not case.get("key_points")


def _main_complaint(case: dict, cands: list[dict]) -> dict | None:
    return next((f for f in cands if f["category"] == "presenting complaint"), cands[0] if cands else None)


def mark(client: OpenAIClient, model: str, case: dict) -> dict:
    """Decide the key facts of one case. Returns {"keys": [{id, kind, reason}], "rejected": [...], "cost"}."""
    cands = candidates(case)
    ids = [f["id"] for f in cands]
    facts = "\n".join(f"- {f['id']} [{f['category']}] {f['clinical']}" for f in cands)
    inferred = case.get("diagnosis_source") == "inferred"
    header = (f"DIAGNOSIS ({'inferred' if inferred else 'stated'}): {case.get('diagnosis') or 'not given'}\n"
              f"PATIENT: {case['patient'].get('age')}, {case['patient'].get('gender')}\n\nCASE FACTS\n{facts}")
    cost = 0.0
    with trace_context(case["case_id"], app="mark-key-facts", case=case["case_id"]):
        picked, usage = client.chat_json(model, [
            {"role": "system", "content": PICK_PROMPT + (INFERRED_NOTE if inferred else "")},
            {"role": "user", "content": header}], "key_fact_picks", _pick_schema(ids), temperature=0)
        cost += chat_cost(model, usage)
        picks = list({p["id"]: p for p in picked["picks"] if p["id"] in ids}.values())[:MAX_KEY]
        kept, rejected = [], []
        if picks:
            chosen = "\n".join(f"- {p['id']} ({p['kind']}): {next(f['clinical'] for f in cands if f['id'] == p['id'])}"
                               f" | reason given: {p['reason']}" for p in picks)
            checked, usage = client.chat_json(model, [
                {"role": "system", "content": VERIFY_PROMPT},
                {"role": "user", "content": f"{header}\n\nCHOSEN AS KEY\n{chosen}"}],
                "key_fact_checks", _verify_schema([p["id"] for p in picks]), temperature=0)
            cost += chat_cost(model, usage)
            verdict = {c["id"]: c for c in checked["checks"]}
            for p in picks:
                (kept if verdict.get(p["id"], {}).get("keep") else rejected).append(
                    {**p, "check": verdict.get(p["id"], {}).get("reason", "not checked")})
    if not kept:  # every case keeps at least one key fact: the main complaint is always defensible
        main = next((p for p in picks if p["kind"] == "main_complaint"), None)
        fact = next((f for f in cands if main and f["id"] == main["id"]), None) or _main_complaint(case, cands)
        if fact:
            kept = [{"id": fact["id"], "kind": "main_complaint", "fallback": True,
                     "reason": "The main complaint (kept so that every case has at least one key fact)."}]
    return {"keys": kept, "rejected": rejected, "cost": cost}


def _apply_keys(case: dict, keys: list[dict], model: str) -> None:
    by_id = {k["id"]: k for k in keys}
    for f in case["facts"]:
        if f["id"] in by_id:
            f["importance"], f["key_reason"] = "key", by_id[f["id"]]["reason"]
    case["key_facts_marked"] = {"by": "scripts/mark_key_facts.py", "model": model,
                                "date": time.strftime("%Y-%m-%d"), "verified": not any(k.get("fallback") for k in keys)}


def _write(path: Path, case: dict) -> None:
    raw = path.read_text(encoding="utf-8")
    text = json.dumps(case, indent=2, ensure_ascii="\\u" in raw)  # keep the file's own escaping style
    path.write_text(text + ("\n" if raw.endswith("\n") else ""), encoding="utf-8")


def _report(rows: list[dict], model: str, dry: bool) -> Path:
    REPORTS.mkdir(exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    lines = [f"# Key facts marked ({'dry run, nothing written' if dry else 'written to the case files'})", "",
             f"Model: {model} · cases: {len(rows)} · fallbacks (main complaint only): "
             f"{sum(any(k.get('fallback') for k in r['keys']) for r in rows)} · cost: ${sum(r['cost'] for r in rows):.3f}", ""]
    for r in rows:
        lines.append(f"## {r['case_id']} · {r['diagnosis']} ({r['diagnosis_source']})")
        if r.get("points"):
            lines.append("Key points: " + " · ".join(f"**{p['label']}**" for p in r["points"]))
        for k in r["keys"]:
            lines.append(f"- **{r['clinical'][k['id']]}** ({k['kind']}{', fallback' if k.get('fallback') else ''}): {k['reason']}")
        for k in r["rejected"]:
            lines.append(f"- ~~{r['clinical'][k['id']]}~~ rejected by the check: {k['check']}")
        lines.append("")
    md = REPORTS / f"key_facts_{stamp}.md"
    md.write_text("\n".join(lines), encoding="utf-8")
    (REPORTS / f"key_facts_{stamp}.json").write_text(json.dumps(rows, indent=2, ensure_ascii=False), encoding="utf-8")
    return md


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--ids", nargs="*", help="only these case ids")
    ap.add_argument("--limit", type=int, help="at most this many cases")
    ap.add_argument("--dry-run", action="store_true", help="show the choices, write nothing to the case files")
    ap.add_argument("--model", default=None,
                    help="model for both calls (default: OPENAI_MODEL from .env, gpt-4o-mini; pass e.g. gpt-4.1 "
                         "only on purpose, it costs much more)")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--relabel", action="store_true",
                    help="label key facts from the patient's answer and remove duplicates, then regroup")
    args = ap.parse_args()

    settings = get_settings()
    if settings.mock:
        raise SystemExit("Needs OPENAI_API_KEY.")
    client = OpenAIClient(settings.api_key, settings.base_url)
    args.model = args.model or settings.chat_model  # the team's model from .env, like every other script
    todo = []
    for directory in CASE_DIRS:
        for path in sorted(directory.glob("*.json")):
            try:
                case = json.loads(path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            wanted = (needs_labels(case) or (args.ids and case.get("key_labels_done"))) if args.relabel \
                else (needs_marking(case) or needs_points(case))
            if "case_id" in case and wanted and (not args.ids or case["case_id"] in args.ids):
                todo.append((path, case))
    todo = todo[: args.limit] if args.limit else todo
    print(f"{len(todo)} case(s) {'to label' if args.relabel else 'without key facts or key points'}; model {args.model}; "
          f"{'dry run' if args.dry_run else 'writing'}")

    def run(item):
        path, case = item
        try:
            if args.relabel:
                before = {f["id"]: f["clinical"] for f in case["facts"] if f.get("importance") == "key"}
                labels, dropped, cost = label_key_facts(client, args.model, case)
                _apply_labels(case, labels, dropped)
                result = {"keys": [{"id": i, "kind": "label", "reason": f"{before[i]} -> {labels.get(i, '(kept)')}"}
                                   for i in before if i not in {d["id"] for d in dropped}],
                          "rejected": [{"id": d["id"], "check": f"duplicate of {d['same_as']}"} for d in dropped],
                          "cost": cost}
            elif needs_marking(case):
                result = mark(client, args.model, case)
                _apply_keys(case, result["keys"], args.model)
            else:  # key facts already there (from the case file): only summarise them
                result = {"keys": [{"id": f["id"], "kind": "existing", "reason": f.get("key_reason", "(already key)")}
                                   for f in case["facts"] if f.get("importance") == "key"], "rejected": [], "cost": 0.0}
            points, cost = group(client, args.model, case)
            case["key_points"] = points
            result["cost"] += cost
        except Exception as err:  # noqa: BLE001 - one bad case must not stop the batch
            print(f"  {case['case_id']}: FAILED ({err})")
            return None
        if not args.dry_run:
            _write(path, case)
        print(f"  {case['case_id']}: {len(result['keys'])} key facts -> {len(points)} points: "
              + " | ".join(p["label"] for p in points))
        return {"case_id": case["case_id"], "path": str(path.relative_to(ROOT)), "diagnosis": case.get("diagnosis"),
                "diagnosis_source": case.get("diagnosis_source", "stated"), **result, "points": points,
                "clinical": {f["id"]: f["clinical"] for f in case["facts"]}}

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        rows = [r for r in pool.map(run, todo) if r]
    rows.sort(key=lambda r: r["case_id"])
    md = _report(rows, args.model, args.dry_run)
    print(f"\nDone: {len(rows)} case(s), {sum(len(r['keys']) for r in rows)} key facts, "
          f"{sum(any(k.get('fallback') for k in r['keys']) for r in rows)} fallback(s), "
          f"${sum(r['cost'] for r in rows):.3f}. Review: {md.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
