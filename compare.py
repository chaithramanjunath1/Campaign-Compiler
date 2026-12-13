"""Compare engine allocations with the 37 worked samples (development check only)."""
import csv
import json

from agent.data import Store
from agent.engine import decide


def run(show=False):
    store = Store()
    with open(store.data / "sample_output.csv", newline="", encoding="utf-8") as f:
        gold = {r["case_id"]: r for r in csv.DictReader(f)}
    ok, bad = 0, []
    for req in store.requests("sample_marketing_requests.csv"):
        d = decide(store, req)
        mine = {(a["candidate"]["ad_id"], a["candidate"]["scope_id"], a["amount"]) for a in d["allocations"]}
        ref = {(a["ad_variant_id"], a["scope"]["scope_id"], float(a["allocation_usd"]))
               for a in json.loads(gold[req["case_id"]]["allocations_json"])}
        if mine == ref:
            ok += 1
        else:
            bad.append((req["case_id"], req["objective"], sorted(mine), sorted(ref)))
    if show:
        print(f"{ok}/{ok + len(bad)} allocation sets match")
        for row in bad:
            print(row)
    return ok, bad


if __name__ == "__main__":
    run(True)
