"""Time-locked access to the supplied evidence. Nothing published after as_of is returned."""
import csv
import json
import sqlite3
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "dataset"


class Store:
    def __init__(self, data=DATA):
        self.data = Path(data)
        self.tables = {}
        for name in ("case_scopes", "ad_limits", "ads", "delivery_report", "outcome_reports",
                     "secondary_reports", "ab_tests", "video_segment_metrics"):
            con = sqlite3.connect((self.data / (name + ".sqlite")).resolve().as_uri() + "?mode=ro", uri=True)    
            con.row_factory = sqlite3.Row
            self.tables[name] = [dict(r) for r in con.execute(f"select * from {name}")]
            con.close()
        self.ads = {a["ad_id"]: a for a in self.tables["ads"]}
        self.scopes = {s["scope_id"]: s for s in self.tables["case_scopes"]}
        self.media = json.loads((Path(__file__).with_name("creative_index.json")).read_text(encoding="utf-8"))
        self.index()

    def index(self):
        def group(table, key):
            out = {}
            for row in self.tables[table]:
                out.setdefault(row[key], []).append(row)
            return out
        self.scopes_by_case = group("case_scopes", "case_id")
        self.deliveries_by_scope = group("delivery_report", "scope_id")
        self.outcomes_by_delivery = group("outcome_reports", "delivery_id")
        self.secondary_by_delivery = group("secondary_reports", "delivery_id")
        self.limits_by_scope = group("ad_limits", "scope_id")
        self.segments_by_delivery = group("video_segment_metrics", "delivery_id")
        self.ab_by_delivery = group("ab_tests", "delivery_id")
        self.ab_by_id = group("ab_tests", "comparison_id")
        self.delivery = {d["delivery_id"]: d for d in self.tables["delivery_report"]}

    def requests(self, name="marketing_requests.csv"):
        with open(self.data / name, newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))


def latest(rows, as_of):
    """Latest version of a report that was published by the cutoff."""
    seen = [r for r in rows if r["reported_on"] <= as_of]
    return max(seen, key=lambda r: (r["reported_on"], r.get("report_id", ""))) if seen else None
