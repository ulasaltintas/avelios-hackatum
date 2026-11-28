"""How much of the OpenAI budget has been spent, from the local logs. Free: reads files only.

  python scripts/spend.py              # against the default $30 budget
  python scripts/spend.py --budget 50

Counts, without double-counting:
  - consultations: logs/results/*.json (whole consultation incl. generation, voice and feedback)
  - turns of consultations that were never ended: logs/turns.jsonl
  - case extraction: logs/extract.jsonl (scripts/extract_cases.py)
  - evaluation runs: reports/eval_*.json (note: reports committed by teammates are included too)
  - the old text/web app and old extraction: logs/traces.jsonl entries without "via": "vip" (tracing.py);
    entries the VIP server writes there are the same calls as above, so they are not added again
Costs are estimates from list prices in vip/config.py; the OpenAI dashboard is the real bill.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from vip.config import ROOT  # noqa: E402


def _jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue  # a half-written line must not stop the summary
    return rows


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--budget", type=float, default=30.0)
    args = ap.parse_args()

    results = []
    for path in sorted((ROOT / "logs" / "results").glob("*.json")):
        try:
            results.append(json.loads(path.read_text(encoding="utf-8")))
        except ValueError:
            continue
    ended = {r.get("session_id") for r in results}
    consultations = sum(r.get("session_cost_usd") or 0 for r in results)

    turns = _jsonl(ROOT / "logs" / "turns.jsonl")
    open_turns = [t for t in turns if t.get("session") not in ended]
    open_cost = sum(t.get("cost_usd") or 0 for t in open_turns)

    extract = _jsonl(ROOT / "logs" / "extract.jsonl")
    extract_cost = sum(e.get("cost_usd") or 0 for e in extract)

    reports = []
    for path in sorted((ROOT / "reports").glob("eval_*.json")):
        try:
            reports.append((path.name, json.loads(path.read_text(encoding="utf-8")).get("cost_usd") or 0))
        except ValueError:
            continue
    eval_cost = sum(c for _, c in reports)

    traces = [t for t in _jsonl(ROOT / "logs" / "traces.jsonl") if t.get("via") != "vip"]
    traces_cost = sum(t.get("cost_usd") or 0 for t in traces)

    total = consultations + open_cost + extract_cost + eval_cost + traces_cost
    print(f"Consultations ended:     {len(results):4}   ${consultations:.4f}")
    print(f"Turns, not ended:        {len(open_turns):4}   ${open_cost:.4f}")
    print(f"Case extraction calls:   {len(extract):4}   ${extract_cost:.4f}")
    print(f"Evaluation reports:      {len(reports):4}   ${eval_cost:.4f}")
    print(f"Old app traces:          {len(traces):4}   ${traces_cost:.4f}")
    print(f"Total:                          ${total:.4f} of ${args.budget:.0f}  ({100 * total / args.budget:.2f}%)")

    waits = [t["timings_ms"].get("first_audio") or t["timings_ms"].get("total") for t in turns
             if isinstance(t.get("timings_ms"), dict) and (t["timings_ms"].get("first_audio") or t["timings_ms"].get("total"))]
    if waits:
        waits.sort()
        print(f"\nStudent's wait per turn (s): median {statistics.median(waits) / 1000:.2f}, "
              f"p90 {waits[int(0.9 * (len(waits) - 1))] / 1000:.2f}  ({len(waits)} turns)")


if __name__ == "__main__":
    main()
