"""Run the agent over every scored request.  Usage: python3 code/main.py"""
import csv
import json
import time
from pathlib import Path

from agent.data import Store
from agent.engine import decide
from agent.writer import plan

ROOT = Path(__file__).resolve().parents[1]
COLUMNS = ["case_id", "allocations_json", "unallocated_budget_usd", "decision_metrics_json",
           "creative_recommendations_json", "comparisons_json", "evidence_refs_json", "rationale"]


def trace(req, d):
    return {
        "case_id": req["case_id"], "as_of": req["as_of"], "request_kind": d["kind"],
        "steps": ["load evidence published by as_of", "resolve eligibility and caps",
                  "pool outcomes and secondary counts", "apply limit and rank", "allocate"],
        "candidates": [{"ad": c["ad_id"], "scope": c["scope_id"], "status": c["status"],
                        "reason": c["reason"], "refs": c["refs"]} for c in d["candidates"]],
        "allocations": [{"ad": a["candidate"]["ad_id"], "scope": a["candidate"]["scope_id"],
                         "usd": a["amount"]} for a in d["allocations"]],
        "unallocated": d["unallocated"]}


def main():
    start = time.time()
    store = Store()
    requests = store.requests()
    traces = ROOT / "code" / "traces"
    traces.mkdir(exist_ok=True)
    rows, failed = [], []
    with open(traces / "scored_runs.jsonl", "w", encoding="utf-8") as log:
        for req in requests:
            try:
                decision = decide(store, req)
                rows.append(plan(store, req, decision))
                log.write(json.dumps(trace(req, decision)) + "\n")
            except Exception as error:  # one bad row must not stop the run; it is reported
                failed.append((req["case_id"], repr(error)))
                rows.append({"case_id": req["case_id"], "allocations_json": "[]",
                             "unallocated_budget_usd": req["budget_usd"], "decision_metrics_json": "[]",
                             "creative_recommendations_json": "[]", "comparisons_json": "[]",
                             "evidence_refs_json": "[]", "rationale": "Processing failed; nothing booked."})
    with open(ROOT / "output.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print(f"{len(rows)} plans written, {len(failed)} failed, {time.time() - start:.1f}s")
    for case, error in failed:
        print(case, error)


if __name__ == "__main__":
    main()
