#!/usr/bin/env python3
"""Sales flow orchestrator — one place where the funnel's stages meet.

Reads the shortlist (top_candidates) + the no-site verification, applies the
icp-lead-scoring rubric deterministically from evidence, and writes the scored
batch: data/flow_scored.csv.

    python3 scripts/ge_sales_flow.py

Stages (see shared-knowledge/projects/leads/SALES-FLOW-2026-12-17.md):
  0 harvest (ge_ordo_pipeline sync) · 1 routes (ge_sales_routes) ·
  2 shortlist (ge_top_candidates) · 3 verify (ge_verify_no_site) · 4 score (this file)
"""

from __future__ import annotations

import csv
import sqlite3
from pathlib import Path

BASE = Path("/root/sitech/harvey-ge/data")
DB = BASE / "harvey.db"
SHORTLIST = BASE / "top_candidates_2026-12-17.csv"
VERIFY = BASE / "verify_no_site.csv"
OUT = BASE / "flow_scored.csv"


def main() -> int:
    db = sqlite3.connect(DB)
    cand = list(csv.DictReader(SHORTLIST.open(encoding="utf-8-sig")))
    ver = {r["name"]: r for r in csv.DictReader(VERIFY.open(encoding="utf-8-sig"))}

    fixed_sites = 0
    out = []

    for c in cand:
        name = c["name"]
        route = c["route"]
        website = c.get("website") or ""
        phone = c.get("phone") or ""
        email = c.get("email") or ""

        if route == "no_site" and name in ver and (ver[name].get("website") or ""):
            # ordo found a website the harvey row did not know about
            website = ver[name]["website"]
            route = "site_fix"
            fixed_sites += 1

        scores = {
            "pain": 3 if route in ("no_site", "site_fix") else 0,
            "budget": 0,                                  # no evidence in the data -> 0
            "access": 3 if phone else (2 if email else 0),
            "timing": 0,                                  # no dated trigger yet -> 0
            "fit": 3 if (c.get("industry") or "") else 0,
            "channel": 3 if phone else (2 if email else 0),
        }
        total = sum(scores.values())
        tier = "A" if total >= 13 else "B" if total >= 8 else "C" if total >= 4 else "X"

        out.append({
            "name": name, "city": c.get("city", ""), "industry": c.get("industry", ""),
            "route": route, "gaps": c.get("gaps", ""), "phone": phone, "email": email,
            "website": website, "id_code": (ver.get(name, {}).get("id_code") or ""),
            "score": total, "tier": tier,
            "pain": scores["pain"], "access": scores["access"], "fit": scores["fit"],
            "channel": scores["channel"],
        })

    with OUT.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(out[0].keys()))
        w.writeheader()
        w.writerows(out)

    counts = {}
    for r in out:
        counts[r["tier"]] = counts.get(r["tier"], 0) + 1
    print("scored:", len(out), "| tiers:", counts, "| route A→B fixed by verification:", fixed_sites)
    for r in out:
        print("  %s %2d  %-9s %-38s %s" % (r["tier"], r["score"], r["route"], r["name"][:38],
                                            r["phone"] or r["email"]))
    print("csv →", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
