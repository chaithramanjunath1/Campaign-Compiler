"""Trap Factory: plant a known problem in an in-memory copy of the data and check the reaction.
Usage: python3 code/evaluation/traps.py"""
import copy
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent.data import Store, latest  # noqa: E402
from agent.engine import decide, request_kind  # noqa: E402

FUTURE = "2099-01-01"


def mutate(base, change):
    store = copy.copy(base)
    store.tables = {k: [dict(r) for r in v] for k, v in base.tables.items()}
    store.scopes = {s["scope_id"]: s for s in store.tables["case_scopes"]}
    change(store)
    store.scopes = {s["scope_id"]: s for s in store.tables["case_scopes"]}
    store.index()
    return store


def signature(d):
    return sorted((a["candidate"]["ad_id"], a["candidate"]["scope_id"], a["amount"]) for a in d["allocations"])


def reports(store, req, cand, table, field, value):
    ids = [r for r in cand["refs"] if r.startswith("delivery")]
    key, name = ("event", "success_event") if table == "outcome_reports" else ("metric", "secondary_metric")
    for did in ids:
        row = latest([r for r in store.tables[table] if r["delivery_id"] == did and r[key] == req[name]],
                     req["as_of"])
        if row:
            yield did, row


def future_report(store, req, c):
    for _, row in list(reports(store, req, c, "secondary_reports", None, None)):
        bad = row["denominator"] if req["secondary_operator"] == "<=" else 0
        store.tables["secondary_reports"].append(
            dict(row, numerator=bad, reported_on=FUTURE, report_id=row["report_id"] + "x"))


def pending_metric(store, req, c):
    for _, row in list(reports(store, req, c, "secondary_reports", None, None)):
        for r in store.tables["secondary_reports"]:
            if r["report_id"] == row["report_id"]:
                r.update(numerator=None, settles_on=FUTURE)


def breaks_limit(store, req, c):
    for _, row in list(reports(store, req, c, "secondary_reports", None, None)):
        for r in store.tables["secondary_reports"]:
            if r["report_id"] == row["report_id"]:
                r["numerator"] = r["denominator"] if req["secondary_operator"] == "<=" else 0


def zero_denominator(store, req, c):
    for _, row in list(reports(store, req, c, "secondary_reports", None, None)):
        for r in store.tables["secondary_reports"]:
            if r["report_id"] == row["report_id"]:
                r.update(numerator=0, denominator=0)


def ineligible(store, req, c):
    for s in store.tables["case_scopes"]:
        if s["scope_id"] == c["scope_id"]:
            s.update(eligible=0, max_spend_usd=None)


def zero_cap(store, req, c):
    store.tables["ad_limits"].append({
        "limit_id": "ad-limit_zz", "scope_id": c["scope_id"], "ad_id": c["ad_id"], "max_spend_usd": 0.0,
        "remaining_capacity": None, "effective_on": req["as_of"], "reported_on": req["as_of"],
        "reason": "planted zero cap"})


TRAPS = [
    ("Report published after the cutoff", future_report, "unchanged"),
    ("Secondary metric still pending", pending_metric, "dropped"),
    ("Winner breaks the protected limit", breaks_limit, "dropped"),
    ("Zero-size review cohort", zero_denominator, "dropped"),
    ("Placement becomes ineligible", ineligible, "dropped"),
    ("Ad capped at $0", zero_cap, "dropped"),
]


def main():
    base = Store()
    requests = [r for r in base.requests() if request_kind(r["question"]) == "rollout"]
    decisions = [(r, decide(base, r)) for r in requests]
    funded = [(r, d) for r, d in decisions if d["allocations"]]
    results = []
    for name, change, expect in TRAPS:
        caught, failures = 0, []
        for req, before in funded:
            target = before["allocations"][0]["candidate"]
            after = decide(mutate(base, lambda s: change(s, req, target)), req)
            if expect == "unchanged":
                ok = signature(after) == signature(before)
            else:
                ok = not any(x[0] == target["ad_id"] and x[1] == target["scope_id"] for x in signature(after))
            caught += ok
            if not ok:
                failures.append(req["case_id"])
        results.append({"trap": name, "expected": expect, "passed": caught, "total": len(funded),
                        "failures": failures[:10]})
        print(f"{name:40s} {caught}/{len(funded)}")
    out = Path(__file__).parent
    (out / "traps.json").write_text(json.dumps(results, indent=1))
    (out / "traps.md").write_text("\n".join(
        ["# Trap Factory results", "",
         "Each trap is planted in an in-memory copy of the data, against the first funded ad of every "
         "rollout request that books money. Block and fixed-option requests are not covered.", "",
         "| trap | passed | cases |", "| --- | --- | --- |"]
        + [f"| {r['trap']} | {r['passed']} | {r['total']} |" for r in results]
        + ["", "Note on the pending-metric trap: case_642 keeps its funding by design. That request states the "
               "audit bounds itself, so a pending report is resolved to the stated worst case, which still "
               "meets the limit. The trap's expectation does not apply to it."]) + "\n")


if __name__ == "__main__":
    main()
