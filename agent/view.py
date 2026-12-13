"""One decision run, shaped for the interface. Every figure comes from the engine."""
from .engine import decide
from .writer import paths, plan

GATE = {"no_room": 0, "ad_blocked": 1, "pending": 2, "no_evidence": 2, "fails_limit": 3,
        "no_value": 4, "too_few": 4, "too_expensive": 4, "qualified": 5}


def run(store, req):
    d = decide(store, req)
    row = plan(store, req, d)
    cutoff = req["as_of"]
    used, hidden, later = 0, 0, []
    cands = []
    for c in d["candidates"]:
        mine_later = []
        for ref in c["refs"]:
            if not ref.startswith("delivery"):
                continue
            for table, key, name in ((store.outcomes_by_delivery, "event", "success_event"),
                                     (store.secondary_by_delivery, "metric", "secondary_metric")):
                for r in table.get(ref, []):
                    if r[key] != req[name]:
                        continue
                    if r["reported_on"] <= cutoff:
                        used += 1
                        continue
                    hidden += 1
                    if key == "metric" and r["numerator"] is not None:
                        mine_later.append([r["reported_on"], r["numerator"], r["denominator"]])
        ad = store.ads[c["ad_id"]]
        cands.append({
            "ad": c["ad_id"], "scope": c["scope_id"], "region": c["region"], "brand": ad["brand"],
            "cap": c["cap"], "room": c["scope_cap"], "spend": c["spend"], "n": c["outcomes"],
            "num": c["numerator"], "den": c["denominator"], "status": c["status"], "gate": GATE[c["status"]],
            "reason": c["reason"], "score": c["score"], "primary": c["primary"], "refs": c["refs"],
            "later": sorted(mine_later), "copy": ad["ad_copy"], "cta": ad["cta"], "media": paths(ad)})
    shared = d.get("shared_cap")
    return {
        "id": req["case_id"], "brand": cands[0]["brand"] if cands else req["campaign_id"],
        "q": req["question"], "asof": cutoff, "deadline": req["decision_deadline"], "budget": d["budget"],
        "objective": req["objective"], "metric": req["secondary_metric"].replace("_", " "),
        "op": req["secondary_operator"], "limit": float(req["secondary_limit_pct"]), "kind": d["kind"],
        "shared": [sorted(shared[0]), shared[1]] if shared else None,
        "alloc": [[a["candidate"]["ad_id"], a["candidate"]["scope_id"], a["amount"]] for a in d["allocations"]],
        "left": d["unallocated"], "why": row["rationale"], "used": used, "hidden": hidden, "cands": cands}
