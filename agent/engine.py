"""Deterministic decision engine. See RULES.md for where each rule comes from."""
import math
import re
from itertools import combinations

from .data import latest


def num(text, default=0.0):
    return float(text) if str(text).strip() else default


def signed_values(question, as_of):
    """Per-ad contribution terms stated in the question, only if effective by as_of."""
    dated = re.search(r"(?:published and )?effective on (\d{4}-\d{2}-\d{2})", question)
    if dated and dated.group(1) > as_of:
        return {}
    sentence = re.search(r"are (\$\d+(?:\.\d+)? per qualifying \w+ for ad_\d+(?:[^.]|\.\d)*)", question)
    if not sentence:
        return {}
    # "$22 per qualifying unit for ad_09 and $25 for ad_11": the unit phrase is written only once
    return {ad: float(v) for v, ad in
            re.findall(r"\$(\d+(?:\.\d+)?)(?: per qualifying \w+)? for (ad_\d+)", sentence.group(1))}


def scope_cap(store, scope):
    if not scope["eligible"]:
        return 0.0
    return float(scope["max_spend_usd"] or 0)


def ad_limit(store, scope_id, ad_id, as_of):
    rows = [r for r in store.limits_by_scope.get(scope_id, []) if r["ad_id"] == ad_id
            and r["reported_on"] <= as_of and r["effective_on"] <= as_of]
    if not rows:
        return None
    return max(rows, key=lambda r: (r["effective_on"], r["reported_on"], r["limit_id"]))


def pool(store, deliveries, req):
    """Pooled outcome and secondary counts for one (ad, scope) pair."""
    as_of = req["as_of"]
    spend = sum(d["spend_usd"] for d in deliveries)
    outcomes, numerator, denominator = 0, 0, 0
    o_state, s_state = "confirmed", "confirmed"
    refs, settles = [], []
    for d in deliveries:
        did = d["delivery_id"]
        o = latest([r for r in store.outcomes_by_delivery.get(did, [])
                    if r["event"] == req["success_event"]], as_of)
        s = latest([r for r in store.secondary_by_delivery.get(did, [])
                    if r["metric"] == req["secondary_metric"]], as_of)
        refs.append(did)
        if o is None:
            o_state = "unavailable"
        else:
            refs.append(o["report_id"])
            if o["count"] is None:
                o_state = "pending"
                settles.append(o["settles_on"])
            else:
                outcomes += o["count"]
        if s is None:
            s_state = "unavailable"
        else:
            refs.append(s["report_id"])
            if s["numerator"] is None:
                s_state = "pending"
                settles.append(s["settles_on"])
            elif not s["denominator"]:
                s_state = "unavailable"
            else:
                numerator += s["numerator"]
                denominator += s["denominator"]
    return {
        "spend": spend, "outcomes": outcomes if o_state == "confirmed" else None,
        "numerator": numerator if s_state == "confirmed" else None,
        "denominator": denominator if s_state == "confirmed" else None,
        "outcome_state": o_state, "secondary_state": s_state,
        "refs": refs, "settles_on": max((x for x in settles if x), default=None),
    }


def passes(numerator, denominator, operator, limit):
    # integer-safe comparison of 100*n/d against the limit
    left, right = 100.0 * numerator, limit * denominator
    if math.isclose(left, right, abs_tol=1e-9):
        return True
    return left < right if operator == "<=" else left > right


def flip_point(c, operator, limit):
    """How many more bad results (same cohort size) would change the pass/fail verdict."""
    n, d = c["numerator"], c["denominator"]
    if n is None:
        return None
    if operator == "<=":
        best = math.floor(limit * d / 100 + 1e-9)
        return best - n + 1 if n <= best else None
    need = math.ceil(limit * d / 100 - 1e-9)
    return n - need + 1 if n >= need else None


def candidates(store, req):
    values = signed_values(req["question"], req["as_of"])
    limit = float(req["secondary_limit_pct"])
    out = []
    for scope in store.scopes_by_case.get(req["case_id"], []):
        pairs = {}
        for d in store.deliveries_by_scope.get(scope["scope_id"], []):
            if d["delivery_date"] <= req["as_of"]:
                pairs.setdefault(d["ad_id"], []).append(d)
        for ad_id, deliveries in sorted(pairs.items()):
            c = pool(store, deliveries, req)
            c.update(ad_id=ad_id, scope_id=scope["scope_id"], region=scope["region"])
            lim = ad_limit(store, scope["scope_id"], ad_id, req["as_of"])
            c["limit_row"] = lim
            c["scope_cap"] = scope_cap(store, scope)
            cap = c["scope_cap"]
            if lim is not None and lim["max_spend_usd"] is not None:
                cap = min(cap, lim["max_spend_usd"])
            if lim is not None and lim["remaining_capacity"] == 0:
                cap = 0.0
            c["cap"] = cap

            met = None
            if c["secondary_state"] == "confirmed":
                met = passes(c["numerator"], c["denominator"], req["secondary_operator"], limit)
            c["meets_limit"] = met
            c["rate"] = 100 * c["numerator"] / c["denominator"] if met is not None else None

            n, spend = c["outcomes"], c["spend"]
            value = values.get(ad_id, num(req["outcome_value_usd"]))
            score = primary = None
            if n is not None:
                if req["objective"] == "cost_per_outcome":
                    primary = spend / n if n else None
                    score = -primary if primary is not None else None
                elif req["objective"] == "max_confirmed_outcomes":
                    primary = n
                    score = n
                else:  # net_value
                    primary = n * (value - num(req["incentive_cost_usd"])) - spend
                    score = primary / spend if spend and primary > 0 else None
            c["value_per_outcome"], c["primary"], c["score"] = value, primary, score
            c["status"], c["reason"] = verdict(c, req)
            out.append(c)
    return out


def verdict(c, req):
    """First blocking reason, in the order a buyer would check them."""
    unit = req["secondary_metric"].replace("_", " ")
    if c["scope_cap"] <= 0:
        return "no_room", "placement is not eligible or has no spend room"
    if c["cap"] <= 0:
        return "ad_blocked", c["limit_row"]["reason"]
    if c["outcome_state"] != "confirmed":
        return "pending" if c["outcome_state"] == "pending" else "no_evidence", \
            f"qualifying outcome is {c['outcome_state']} at the cutoff"
    if c["meets_limit"] is None:
        return ("pending" if c["secondary_state"] == "pending" else "no_evidence"), \
            f"{unit} is {c['secondary_state']} at the cutoff"
    if not c["meets_limit"]:
        return "fails_limit", (f"{unit} {c['rate']:.2f}% misses {req['secondary_operator']} "
                               f"{float(req['secondary_limit_pct']):g}%")
    if c["score"] is None:
        return "no_value", "no positive result on the primary objective"
    return "qualified", "passes the limit with settled evidence"


def shared_cap(question, as_of):
    """A cap covering two ads together: newest version published by the cutoff."""
    m = re.search(r"shared cap covers (ad_\d+) and (ad_\d+) together", question)
    if not m:
        return None
    versions = [(d, float(v)) for d, v in re.findall(
        r"effective on (\d{4}-\d{2}-\d{2}) (?:was|is) \$(\d+(?:\.\d+)?)", question) if d <= as_of]
    return (set(m.groups()), max(versions)[1], max(versions)[0]) if versions else None


def request_kind(question):
    if "complete block" in question or "full-budget alternatives" in question:
        return "block"
    if "fixed booking options" in question:
        return "options"
    return "rollout"


def blocks(store, req, cands):
    """All-or-nothing bookings: book at most one at its signed price."""
    budget = num(req["budget_usd"])
    for c in cands:
        row = c["limit_row"]
        eligible = store.scopes[c["scope_id"]]["eligible"]
        price = row["max_spend_usd"] if row else None
        c["block_price"] = price
        c["score"] = None
        if not eligible or price is None:
            c["status"], c["reason"] = "no_room", "no eligible signed block for this ad"
            continue
        c["cap"] = c["scope_cap"] = price
        if c["outcomes"] is None or c["meets_limit"] is None:
            c["status"], c["reason"] = "pending", "settled history is not available"
            continue
        projected = math.floor(c["outcomes"] * price / c["spend"] + 1e-9)
        c["projected"] = projected
        if req["objective"] == "net_value":
            terms = re.search(r"Contribution is \$(\d+(?:\.\d+)?) per qualifying", row["reason"])
            unit = float(terms.group(1)) if terms else num(req["outcome_value_usd"])
            c["value_per_outcome"] = unit
            c["primary"] = round(projected * (unit - num(req["incentive_cost_usd"])) - price, 2)
            score = c["primary"] if c["primary"] > 0 else None
        elif req["objective"] == "max_confirmed_outcomes":
            c["primary"] = score = projected
        else:
            c["primary"] = price / projected if projected else None
            score = -c["primary"] if projected else None
        if not c["meets_limit"]:
            c["status"] = "fails_limit"
            c["reason"] = f"historical rate {c['rate']:.2f}% misses the limit"
        elif price > budget:
            c["status"], c["reason"] = "too_expensive", f"block costs ${price:g}, budget is ${budget:g}"
        elif score is None:
            c["status"], c["reason"] = "no_value", "no positive projected value"
        else:
            c["status"], c["reason"], c["score"] = "qualified", "signed block passes the limit", score
    best = sorted((c for c in cands if c["status"] == "qualified"),
                  key=lambda c: (-c["score"], c["block_price"], c["ad_id"]))
    chosen = [{"candidate": best[0], "amount": best[0]["block_price"]}] if best else []
    return chosen, round(budget - sum(a["amount"] for a in chosen), 2)


def booking_options(req, cands):
    """Pre-quoted options written in the request (standalone buys and bundles)."""
    q, budget, limit = req["question"], num(req["budget_usd"]), float(req["secondary_limit_pct"])
    options = []
    for name, usd, ad, n, inst, bad in re.findall(
            r"([A-Z][\w ]+?): spend \$(\d+) on (ad_\d+) in \w+ for (\d+) qualifying orders from "
            r"(\d+) installs with (\d+) expected", q):
        options.append({"name": name.strip(), "parts": [(ad, float(usd), name.split()[0])], "n": int(n),
                        "installs": int(inst), "bad": int(bad)})
    bundle = re.search(r"Two-market bundle: spend \$(\d+) on (\w+) (ad_\d+) for (\d+) qualifying orders "
                       r"and \$(\d+) on (\w+) (ad_\d+) for (\d+)\. The bundle projects (\d+) uninstalls? from "
                       r"(\d+) \w+ installs and (\d+) from (\d+)", q)
    if bundle:
        u1, m1, a1, n1, u2, m2, a2, n2, b1, i1, b2, i2 = bundle.groups()
        options.append({"name": "Two-market bundle", "parts": [(a1, float(u1), m1), (a2, float(u2), m2)],
                        "n": int(n1) + int(n2), "installs": int(i1) + int(i2), "bad": int(b1) + int(b2)})
    # try every combination; the bundle overlaps the standalone buys so it cannot be stacked
    ok = []
    for size in range(1, len(options) + 1):
        for combo in combinations(options, size):
            if size > 1 and any(o["name"] == "Two-market bundle" for o in combo):
                continue
            usd = sum(u for o in combo for _, u, _ in o["parts"])
            bad, installs = sum(o["bad"] for o in combo), sum(o["installs"] for o in combo)
            if usd <= budget and passes(bad, installs, req["secondary_operator"], limit):
                ok.append((sum(o["n"] for o in combo), -usd, combo))
    if not ok:
        return [], budget, options
    combo = max(ok, key=lambda x: x[:2])[2]
    best = {"name": " + ".join(o["name"] for o in combo), "n": sum(o["n"] for o in combo),
            "parts": [p for o in combo for p in o["parts"]]}
    allocations = []
    merged = {}
    for ad, usd, market in best["parts"]:
        merged[(ad, market)] = merged.get((ad, market), 0) + usd
    for (ad, market), usd in merged.items():
        pool_ = [c for c in cands if c["ad_id"] == ad and c["region"] == market and c["cap"] >= usd]
        if not pool_:
            return [], budget, options
        allocations.append({"candidate": pool_[0], "amount": usd, "option": best})
    return allocations, round(budget - sum(a["amount"] for a in allocations), 2), options


def worst_case(req, cands):
    """Unresolved items each add at most one bad result: test the stated worst case."""
    q = req["question"]
    known = re.search(r"records (\d+) misroutes? among the (\d+) adjudicated", q)
    cohort = re.search(r"fixed (\d+)-checkout cohort", q)
    if not known or not cohort:
        return None
    bad, done, total = int(known.group(1)), int(known.group(2)), int(cohort.group(1))
    limit = float(req["secondary_limit_pct"])
    for c in cands:
        if c["secondary_state"] == "pending" and c["outcomes"] is not None and c["scope_cap"] > 0:
            worst = bad + total - done
            c.update(numerator=worst, denominator=total, rate=100 * worst / total,
                     meets_limit=passes(worst, total, req["secondary_operator"], limit))
            c["secondary_state"] = "confirmed"
            c["status"], c["reason"] = verdict(c, req)
            return {"ad": c["ad_id"], "best": 100 * bad / total, "worst": 100 * worst / total,
                    "tolerable_more": max(0, math.floor(limit * total / 100 + 1e-9) - bad)}
    return None


def decide(store, req):
    cands = candidates(store, req)
    budget = num(req["budget_usd"])
    kind = request_kind(req["question"])
    if kind == "block":
        chosen, left = blocks(store, req, cands)
        return {"candidates": cands, "allocations": chosen, "unallocated": left,
                "budget": budget, "kind": kind}
    if kind == "options":
        chosen, left, options = booking_options(req, cands)
        return {"candidates": cands, "allocations": chosen, "unallocated": left,
                "budget": budget, "kind": kind, "options": options}
    bounds = worst_case(req, cands)
    floor = re.search(r"at least (\d+) confirmed outcomes", req["question"])
    if floor:
        for c in cands:
            if c["status"] == "qualified" and c["outcomes"] < int(floor.group(1)):
                c["status"], c["reason"] = "too_few", f"fewer than {floor.group(1)} confirmed outcomes"
    shared = shared_cap(req["question"], req["as_of"])
    shared_used = 0
    remaining = budget
    used = {}
    allocations = []
    ranked = sorted((c for c in cands if c["status"] == "qualified"),
                    key=lambda c: (-c["score"], c["spend"], c["scope_id"], c["ad_id"]))
    # one creative per placement, unless an ad-specific cap leaves placement room
    for c in ranked:
        room = c["scope_cap"] - used.get(c["scope_id"], 0)
        amount = round(min(remaining, room, c["cap"]), 2)
        if shared and c["ad_id"] in shared[0]:
            amount = round(min(amount, shared[1] - shared_used), 2)
        if amount <= 0:
            if c["status"] == "qualified":
                c["outranked"] = True
            continue
        allocations.append({"candidate": c, "amount": amount})
        used[c["scope_id"]] = used.get(c["scope_id"], 0) + amount
        remaining = round(remaining - amount, 2)
        if shared and c["ad_id"] in shared[0]:
            shared_used += amount
    return {"candidates": cands, "allocations": allocations, "unallocated": remaining,
            "budget": budget, "kind": kind, "shared_cap": shared, "bounds": bounds}
