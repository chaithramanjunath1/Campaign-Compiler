"""Turns an engine decision into the output columns. Every number comes from the engine."""
import json
import re
from datetime import date, timedelta

from .engine import flip_point, num

dumps = lambda x: json.dumps(x, separators=(",", ":"), ensure_ascii=False)


def money(x):
    x = round(float(x), 2)
    return int(x) if x == int(x) else x


def words(name):
    return name.replace("_", " ")


def rnd(x):
    return None if x is None else money(x)


def metrics(req, decision):
    funded = {(a["candidate"]["ad_id"], a["candidate"]["scope_id"]) for a in decision["allocations"]}
    out = []
    for c in decision["candidates"]:
        if c["scope_cap"] <= 0 and (c["ad_id"], c["scope_id"]) not in funded:
            continue
        p_status = "confirmed" if c["outcomes"] is not None else c["outcome_state"]
        value = c["primary"]
        if decision["kind"] == "block" and value is not None:
            p_status = "projected"
        unit = "count" if req["objective"] == "max_confirmed_outcomes" else "USD"
        out.append({
            "ad_variant_id": c["ad_id"], "scope": {"scope_id": c["scope_id"]},
            "spend_usd": money(c["spend"]), "qualifying_outcomes": c["outcomes"],
            "primary": {"name": req["objective"], "value": rnd(value), "unit": unit, "status": p_status},
            "secondary": {
                "name": req["secondary_metric"], "value": rnd(c["rate"]), "unit": "percent",
                "status": "confirmed" if c["meets_limit"] is not None else c["secondary_state"],
                "numerator": c["numerator"], "denominator": c["denominator"],
                "operator": req["secondary_operator"], "limit": money(req["secondary_limit_pct"]),
                "meets_limit": c["meets_limit"]}})
    return out


def arm_summary(store, req, rows):
    """Pooled settled results for one arm of a completed comparison."""
    from .engine import pool
    return pool(store, [store.delivery[r["delivery_id"]] for r in rows], req)


def completed_comparisons(store, req, decision):
    ads = {c["ad_id"] for c in decision["candidates"]}
    ids = sorted({r["comparison_id"] for r in store.tables["ab_tests"]
                  if store.delivery[r["delivery_id"]]["ad_id"] in ads
                  and r["reported_on"] <= req["as_of"]})
    out = []
    for cid in ids:
        rows = store.ab_by_id[cid]
        if any(r["reported_on"] > req["as_of"] for r in rows):
            continue
        arms = sorted({r["arm_id"] for r in rows})
        findings = []
        for arm in arms:
            mine = [r for r in rows if r["arm_id"] == arm]
            s = arm_summary(store, req, mine)
            ad_names = ", ".join(sorted({store.delivery[r["delivery_id"]]["ad_id"] for r in mine}))
            primary = (f"{s['outcomes']} qualifying outcomes on ${money(s['spend'])}"
                       if s["outcomes"] is not None else f"outcomes {s['outcome_state']}")
            second = (f"{words(req['secondary_metric'])} {s['numerator']}/{s['denominator']}"
                      if s["numerator"] is not None else f"{words(req['secondary_metric'])} {s['secondary_state']}")
            findings.append(f"{arm} ({ad_names}): {primary}, {second}")
        out.append({"status": "analyzed", "comparison_id": cid, "arms": arms,
                    "varied": [rows[-1]["changed_element"]], "held_fixed": [rows[0]["held_fixed"]],
                    "finding": "; ".join(findings) + "."})
    return out


def wants_test(question):
    return bool(re.search(r"\btest|A/B|experiment|comparison|rerun", question))


def proposed_test(store, req, decision):
    q = req["question"]
    if not wants_test(q):
        return []
    if re.search(r"only if the current cohort has a settled count of zero", q):
        named = re.search(r"test for (ad_\d+) only if", q)
        if not any(c["ad_id"] == named.group(1) and c["outcomes"] == 0 for c in decision["candidates"]):
            return []
    draft = re.search(r"draft creative question is ‘(.+?)’", q)
    cue = draft.group(1) if draft else next(
        (s for s in re.split(r"(?<=[.?])\s+", q) if re.search(r"test|comparison|experiment", s, re.I)), q)
    base = decision["allocations"][0]["candidate"] if decision["allocations"] else None
    base_id = base["ad_id"] if base else "current creative"
    market = base["region"] if base else "the approved market"
    test = {
        "status": "proposed", "comparison_id": None,
        "arms": [f"{base_id} as approved", f"{base_id} with one change"],
        "varied": [f"One creative element, addressing: {cue}"],
        "held_fixed": [f"{market} audience", "placement", "offer", "CTA", "destination",
                       "spend per arm", "delivery dates"],
        "decision_rule": (
            f"Switch only if the changed arm improves {words(req['objective'])} on "
            f"{words(req['success_event'])} and {words(req['secondary_metric'])} stays "
            f"{req['secondary_operator']} {money(req['secondary_limit_pct'])}% after both arms settle.")}
    price = re.search(r"at least \$(\d+) of media per arm|\$(\d+) of media for each arm|\$(\d+)-per-arm", q)
    if price:
        per_arm = float(next(g for g in price.groups() if g))
        fee = re.search(r"\$(\d+) setup fee", q)
        cost = 2 * per_arm + (float(fee.group(1)) if fee else 0)
        test.update(estimated_cost_usd=money(cost),
                    available_for_test_usd=money(decision["unallocated"]),
                    fits_budget=cost <= decision["unallocated"])
    return [test]


def paths(ad):
    return [p.strip() for p in (ad["media_path"] or "").split("\n") if p.strip()]


def stamp(seconds):
    return f"{int(seconds) // 60:02d}:{seconds % 60:04.1f}"


def seen_in(store, ad, window=None):
    """What the creative shows, from the cached visual index."""
    notes = []
    for path in paths(ad):
        item = store.media.get(path)
        if not item:
            continue
        if item["type"] == "image":
            notes.append(f"Image: {item['description']}")
        else:
            frames = item["frames"]
            if window:
                inside = [f for f in frames if window[0] <= f[0] <= window[1]]
                frames = inside or [min(frames, key=lambda f: abs(f[0] - window[0]))]
            else:
                frames = [frames[0], frames[-1]]
            notes += [f"{stamp(t)} {text}" for t, text in frames]
    return "; ".join(notes[:4])


def creatives(store, req, decision):
    out = []
    seen = set()
    for a in decision["allocations"]:
        c = a["candidate"]
        ad = store.ads[c["ad_id"]]
        if ad["ad_id"] in seen:
            continue
        seen.add(ad["ad_id"])
        copy = (ad["ad_copy"] or "").strip()
        line = re.split(r"(?<=[.!?])\s+", copy)[0] if copy else ""
        item = {"ad_variant_id": ad["ad_id"], "element": "opening copy line and CTA",
                "proposed_change": "Keep for this booking; change one element only in a later test.",
                "reference": f"“{line}” / CTA: {ad['cta']}", "source_id": ad["ad_id"]}
        if c["limit_row"]:
            item["clearance_note"] = c["limit_row"]["reason"]
        visual = seen_in(store, ad)
        if visual:
            item["visual_detail"] = visual
        out.append(item)
        for d in store.deliveries_by_scope[c["scope_id"]]:
            if d["ad_id"] != ad["ad_id"]:
                continue
            segs = [s for s in store.segments_by_delivery.get(d["delivery_id"], [])
                    if s["reported_on"] <= req["as_of"] and s["cta_clicks"] is not None
                    and s["playbacks_at_start"]]
            if not segs:
                continue
            best = max(segs, key=lambda s: s["cta_clicks"] / s["playbacks_at_start"])
            out.append({
                "ad_variant_id": ad["ad_id"], "element": "video opening",
                "proposed_change": "Test an edit that opens with this segment; judge it on settled outcomes.",
                "reference": f"{stamp(best['segment_start_ms'] / 1000)}–{stamp(best['segment_end_ms'] / 1000)}",
                "visual_detail": seen_in(store, ad, (best["segment_start_ms"] / 1000,
                                                     best["segment_end_ms"] / 1000)),
                "reason": f"{best['cta_clicks']} CTA clicks from {best['playbacks_at_start']} playbacks "
                          "reaching this segment, the highest click rate recorded.",
                "source_id": best["segment_report_id"]})
    return out


def evidence(store, req, decision, comparisons, creative):
    refs = [{"source_id": req["case_id"],
             "detail": f"Budget ${req['budget_usd']}, cutoff {req['as_of']}, "
                       f"{words(req['secondary_metric'])} {req['secondary_operator']} {req['secondary_limit_pct']}%"}]
    seen = {req["case_id"]}

    def add(source, detail):
        if source not in seen:
            seen.add(source)
            refs.append({"source_id": source, "detail": detail})

    for c in decision["candidates"]:
        if c["scope_cap"] <= 0:
            continue
        add(c["scope_id"], f"{c['region']}: eligible, spend room ${money(c['scope_cap'])}")
        if c["limit_row"]:
            add(c["limit_row"]["limit_id"], f"{c['ad_id']}: {c['limit_row']['reason']}")
        for r in c["refs"]:
            kind = r.split("_")[0].split("-")[0]
            label = {"delivery": "spend and delivery", "outcome": "qualifying outcome count",
                     "secondary": words(req["secondary_metric"])}[kind]
            add(r, f"{c['ad_id']} in {c['region']}: {label}")
    for comp in comparisons:
        if comp["comparison_id"]:
            add(comp["comparison_id"], "completed comparison design and arm assignment")
    for item in creative:
        add(item["source_id"], f"creative detail for {item['ad_variant_id']}")
    return refs


def rationale(req, decision):
    op, limit = req["secondary_operator"], float(req["secondary_limit_pct"])
    metric = words(req["secondary_metric"])
    parts = []
    for a in decision["allocations"]:
        c = a["candidate"]
        text = f"Fund {c['ad_id']} in {c['region']} with ${money(a['amount'])}"
        if a.get("option"):
            o = a["option"]
            parts.append(text + f" as part of the {o['name']} option ({o['n']} planned outcomes).")
            continue
        if req["objective"] == "cost_per_outcome" and decision["kind"] == "rollout":
            text += f" at ${c['primary']:.2f} per outcome"
        elif req["objective"] == "net_value" and decision["kind"] == "rollout":
            text += (f"; on its record it returned ${c['primary']:,.2f} net on ${money(c['spend'])} "
                     f"spent (${money(c['value_per_outcome'])} per outcome)")
        elif decision["kind"] == "block":
            text += f" ({c['projected']} projected outcomes)"
        if c["rate"] is not None:
            text += f"; {metric} {c['numerator']}/{c['denominator']} ({c['rate']:.2f}%) passes {op} {limit:g}%"
            k = flip_point(c, op, limit)
            if k is not None:
                text += f", and {k} more {'bad' if op == '<=' else 'failed'} result{'s' if k > 1 else ''} would fail it"
        parts.append(text + ".")
    if not decision["allocations"]:
        parts.append("Hold the spend." if decision["budget"] else "No budget is open, so nothing is booked.")
    funded = {a["candidate"]["ad_id"] + a["candidate"]["scope_id"] for a in decision["allocations"]}
    rivals = [c for c in decision["candidates"] if c["scope_cap"] > 0
              and c["status"] in ("fails_limit", "pending", "ad_blocked", "too_few")
              and c["ad_id"] + c["scope_id"] not in funded]
    for c in rivals[:2]:
        note = f"Not funded: {c['ad_id']} in {c['region']} ({c['reason'].rstrip('.')})"
        if c["status"] == "pending" and c.get("settles_on"):
            note += f"; its report is due {c['settles_on']}"
        parts.append(note + ".")
    if decision.get("bounds"):
        b = decision["bounds"]
        parts.append(f"{b['ad']} has unresolved checks: best case {b['best']:.2f}%, worst case {b['worst']:.2f}%; "
                     f"it can tolerate {b['tolerable_more']} more bad result(s).")
    if decision.get("shared_cap"):
        ads, cap, when = decision["shared_cap"]
        parts.append(f"The shared cap of ${money(cap)} effective {when} covers {' and '.join(sorted(ads))}.")
    if decision["unallocated"] > 0:
        parts.append(f"${money(decision['unallocated'])} stays unallocated because no further placement "
                     "has both supporting evidence and room.")
    return " ".join(parts)


def reference_note(store, req):
    """Answer "is this other report a usable benchmark?" from the delivery's own records."""
    m = re.search(r"Use (delivery_\d+) as the reference extract", req["question"])
    d = store.delivery.get(m.group(1)) if m else None
    if not d or d["delivery_date"] > req["as_of"]:
        return None
    ad, scope = store.ads[d["ad_id"]], store.scopes[d["scope_id"]]
    who = f"a peer ad from {ad['brand']}" if ad["ad_source"] == "peer" else f"the client ad {d['ad_id']}"
    same = scope["case_id"] == req["case_id"] and scope["eligible"]
    use = ("It sits in an eligible scope of this request." if same else
           "It is outside this request's eligible scopes, so it may inform an idea but not set the target or "
           "move money.")
    return d["delivery_id"], (f"{d['delivery_id']} is {who} in {scope['region']}, audience "
                              f"“{scope['audience']}”, dated {d['delivery_date']}. {use}")


def plan(store, req, decision):
    comparisons = completed_comparisons(store, req, decision) + proposed_test(store, req, decision)
    creative = creatives(store, req, decision)
    refs = evidence(store, req, decision, comparisons, creative)
    why = rationale(req, decision)
    note = reference_note(store, req)
    if note:
        refs.append({"source_id": note[0], "detail": "reference extract named in the request"})
        why = note[1] + " " + why
    allocations = [{"ad_variant_id": a["candidate"]["ad_id"],
                    "scope": {"scope_id": a["candidate"]["scope_id"]},
                    "allocation_usd": money(a["amount"])} for a in decision["allocations"]]
    return {
        "case_id": req["case_id"],
        "allocations_json": dumps(allocations),
        "unallocated_budget_usd": str(money(decision["unallocated"])),
        "decision_metrics_json": dumps(metrics(req, decision)),
        "creative_recommendations_json": dumps(creative),
        "comparisons_json": dumps(comparisons),
        "evidence_refs_json": dumps(refs),
        "rationale": why,
    }
