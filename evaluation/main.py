"""Independent checks on output.csv. Reads the databases with its own SQL and imports
nothing from agent/, so a bug in the engine is not repeated here.
Usage: python3 code/evaluation/main.py"""
import csv
import json
import re
import sqlite3
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "dataset"
HEADER = ["case_id", "allocations_json", "unallocated_budget_usd", "decision_metrics_json",
          "creative_recommendations_json", "comparisons_json", "evidence_refs_json", "rationale"]


def database():
    con = sqlite3.connect(":memory:")
    for name in ("case_scopes", "ad_limits", "ads", "delivery_report", "outcome_reports",
                 "secondary_reports", "ab_tests", "video_segment_metrics"):
        src = sqlite3.connect(DATA / f"{name}.sqlite")
        for (sql,) in src.execute("select sql from sqlite_master where type='table'"):
            con.execute(sql)
        for (table,) in src.execute("select name from sqlite_master where type='table'"):
            rows = src.execute(f"select * from {table}").fetchall()
            if rows:
                con.executemany(f"insert into {table} values ({','.join('?' * len(rows[0]))})", rows)
        src.close()
    return con


def known_ids(con):
    ids = set()
    for table, column in (("case_scopes", "scope_id"), ("ad_limits", "limit_id"), ("ads", "ad_id"),
                          ("delivery_report", "delivery_id"), ("outcome_reports", "report_id"),
                          ("secondary_reports", "report_id"), ("ab_tests", "comparison_id"),
                          ("video_segment_metrics", "segment_report_id")):
        ids |= {r[0] for r in con.execute(f"select {column} from {table}")}
    return ids


def published_after(con, source, as_of):
    for table, column in (("ad_limits", "limit_id"), ("outcome_reports", "report_id"),
                          ("secondary_reports", "report_id"), ("video_segment_metrics", "segment_report_id"),
                          ("ab_tests", "comparison_id")):
        if con.execute(f"select 1 from {table} where {column}=? and reported_on>?", (source, as_of)).fetchone():
            return True
    return bool(con.execute("select 1 from delivery_report where delivery_id=? and delivery_date>?",
                            (source, as_of)).fetchone())


def rate_of(con, req, scope, ad):
    num = den = 0
    for (did,) in con.execute("select delivery_id from delivery_report where scope_id=? and ad_id=? "
                              "and delivery_date<=?", (scope, ad, req["as_of"])):
        row = con.execute("select numerator,denominator from secondary_reports where delivery_id=? and "
                          "metric=? and reported_on<=? order by reported_on desc, report_id desc limit 1",
                          (did, req["secondary_metric"], req["as_of"])).fetchone()
        if not row or row[0] is None or not row[1]:
            return None
        num, den = num + row[0], den + row[1]
    return (num, den) if den else None


def worst_of(req):
    known = re.search(r"records (\d+) misroutes? among the (\d+) adjudicated", req["question"])
    cohort = re.search(r"fixed (\d+)-checkout cohort", req["question"])
    if not known or not cohort:
        return None
    return int(known[1]) + int(cohort[1]) - int(known[2]), int(cohort[1])


def check(con, ids, req, row):
    errors = {"evidence": [], "reasoning": [], "decision": []}
    try:
        cells = {k: json.loads(row[k]) for k in HEADER if k.endswith("_json")}
    except ValueError as e:
        errors["reasoning"].append(f"invalid JSON: {e}")
        return errors
    budget = float(req["budget_usd"])
    allocations = cells["allocations_json"]
    spent = sum(a["allocation_usd"] for a in allocations)
    if abs(spent + float(row["unallocated_budget_usd"]) - budget) > 0.01:
        errors["decision"].append("allocations plus unallocated do not equal the budget")
    if spent > budget + 0.01:
        errors["decision"].append("over budget")
    block = "complete block" in req["question"] or "full-budget alternatives" in req["question"]
    if block and len(allocations) > 1:
        errors["decision"].append("more than one block booked")
    per_scope = Counter()
    for a in allocations:
        ad, scope, usd = a["ad_variant_id"], a["scope"]["scope_id"], a["allocation_usd"]
        per_scope[scope] += usd
        info = con.execute("select case_id,eligible,max_spend_usd from case_scopes where scope_id=?",
                           (scope,)).fetchone()
        if not info or info[0] != req["case_id"] or not info[1]:
            errors["decision"].append(f"{scope} is not an eligible scope of this case")
            continue
        limit = con.execute("select max_spend_usd from ad_limits where scope_id=? and ad_id=? and reported_on<=? "
                            "and effective_on<=? order by effective_on desc, reported_on desc, limit_id desc limit 1",
                            (scope, ad, req["as_of"], req["as_of"])).fetchone()
        if limit and limit[0] is not None and usd > limit[0] + 0.01:
            errors["decision"].append(f"{ad} exceeds its ad limit in {scope}")
        if block and (not limit or abs(usd - (limit[0] or 0)) > 0.01):
            errors["decision"].append("block not booked at its signed price")
        if "fixed booking options" not in req["question"]:
            counts = rate_of(con, req, scope, ad) or worst_of(req)
            if counts is None:
                errors["decision"].append(f"{ad} funded without a settled secondary metric")
            else:
                value, lim = 100 * counts[0] / counts[1], float(req["secondary_limit_pct"])
                ok = value <= lim + 1e-9 if req["secondary_operator"] == "<=" else value >= lim - 1e-9
                if not ok:
                    errors["decision"].append(f"{ad} in {scope} breaks the secondary limit")
    if not block:
        for scope, usd in per_scope.items():
            cap = con.execute("select max_spend_usd from case_scopes where scope_id=?", (scope,)).fetchone()[0]
            if usd > (cap or 0) + 0.01:
                errors["decision"].append(f"{scope} exceeds its placement cap")
    named = set(re.findall(r"\$\d+(?: per qualifying \w+)? for (ad_\d+)", req["question"]))
    for m in cells["decision_metrics_json"]:
        if req["objective"] == "net_value" and m["ad_variant_id"] in named and m["qualifying_outcomes"]:
            found = re.search(r"\$(\d+)(?: per qualifying \w+)? for " + m["ad_variant_id"], req["question"])
            want = m["qualifying_outcomes"] * float(found.group(1)) - m["spend_usd"]
            if m["primary"]["value"] is None or abs(m["primary"]["value"] - want) > 0.01:
                errors["reasoning"].append(f"net value for {m['ad_variant_id']} ignores its signed contribution")
        sec = m["secondary"]
        if sec["value"] is not None:
            counts = rate_of(con, req, m["scope"]["scope_id"], m["ad_variant_id"]) or worst_of(req)
            if counts is None or abs(100 * counts[0] / counts[1] - sec["value"]) > 0.006:
                errors["reasoning"].append(f"rate for {m['ad_variant_id']} does not recompute")
    cited = [r["source_id"] for r in cells["evidence_refs_json"]]
    for source in cited:
        if source != req["case_id"] and source not in ids:
            errors["evidence"].append(f"unknown source {source}")
        elif published_after(con, source, req["as_of"]):
            errors["evidence"].append(f"{source} was published after {req['as_of']}")
    for a in allocations:
        if a["scope"]["scope_id"] not in cited:
            errors["evidence"].append("funded scope is not cited")
    for comp in cells["comparisons_json"]:
        if comp["status"] == "analyzed" and comp["comparison_id"] not in ids:
            errors["evidence"].append("unknown comparison")
        if comp.get("fits_budget") is not None and \
                comp["fits_budget"] != (comp["estimated_cost_usd"] <= comp["available_for_test_usd"]):
            errors["reasoning"].append("test feasibility arithmetic is wrong")
    return errors


def coverage_gaps(req, row):
    """Things the request asks for that this agent does not do. Reported, not hidden."""
    q = req["question"].lower()
    gaps = []
    if re.search(r"exact (frame|timestamp)|crop|render|same master", q):
        gaps.append("needs frame-exact or crop inspection; the visual index samples whole frames only")
    if re.search(r"audit", q) and re.search(r"reconcil|reconstruct", q):
        gaps.append("free-text audit reconciliation is not performed")
    return gaps


def main():
    con = database()
    ids = known_ids(con)
    with open(DATA / "marketing_requests.csv", newline="", encoding="utf-8") as f:
        requests = list(csv.DictReader(f))
    with open(ROOT / "output.csv", newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        rows = {r["case_id"]: r for r in reader}
        assert reader.fieldnames == HEADER, "header mismatch"
    assert set(rows) == {r["case_id"] for r in requests} and len(rows) == len(requests), "case coverage"
    traces = {}
    for line in open(ROOT / "code" / "traces" / "scored_runs.jsonl", encoding="utf-8"):
        t = json.loads(line)
        traces[t["case_id"]] = t
    lines, tally, results = [], Counter(), {}
    for req in requests:
        cid = req["case_id"]
        errors = check(con, ids, req, rows[cid])
        if cid not in traces:
            errors["evidence"].append("no trace")
        gaps = coverage_gaps(req, rows[cid])
        failed = [f"{k}: {'; '.join(sorted(set(v)))}" for k, v in errors.items() if v]
        verdict = "FAIL" if failed else ("PARTIAL" if gaps else "PASS")
        tally[verdict] += 1
        results[cid] = {"verdict": verdict, "notes": failed + gaps}
        t = traces.get(cid, {})
        detail = " | ".join(failed + gaps) or "evidence, arithmetic and limits passed the automated checks"
        lines.append(f"| {cid} | {verdict} | {len(t.get('candidates', []))} candidates, "
                     f"{len(t.get('allocations', []))} funded, ${t.get('unallocated', '?')} unallocated | {detail} |")
    header = ["# Evaluation of the scored run", "",
              f"PASS {tally['PASS']} · PARTIAL {tally['PARTIAL']} · FAIL {tally['FAIL']}", "",
              "PASS means the automated checks passed. It does not prove the plan matches the hidden "
              "reference answer. PARTIAL means the checks passed but the request asks for something the "
              "agent does not do. Coverage gaps are detected by keyword, so some may be missed.", "",
              "| case | verdict | steps | reason |", "| --- | --- | --- | --- |"]
    (ROOT / "code" / "evaluation" / "evaluation.md").write_text("\n".join(header + lines) + "\n", encoding="utf-8")
    (ROOT / "code" / "evaluation" / "results.json").write_text(json.dumps(results), encoding="utf-8")
    print(dict(tally))
    for cid, r in results.items():
        if r["verdict"] == "FAIL":
            print(cid, r["notes"])


if __name__ == "__main__":
    main()
