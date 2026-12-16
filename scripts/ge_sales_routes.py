#!/usr/bin/env python3
"""Sales routes classifier — the stages of the leads funnel, computed from harvey.db.

Routes (one per company, from observable evidence only):
  no_site   — no website in harvey.db  -> offer a site (landing / business site)
  site_fix  — has a website, with digital-gap signals -> offer the named fix
  research  — no direct contact (phone/e-mail) -> enрич first (dossier/contacts)

Writes data/sales_routes.csv and prints the counts. No network, read-only DB.
"""

from __future__ import annotations

import csv
import sqlite3
from pathlib import Path

DB = Path("/root/sitech/harvey-ge/data/harvey.db")
OUT = Path("/root/sitech/harvey-ge/data/sales_routes.csv")

GAP_LABELS = {
    "SITE_NO_PAYMENT": "payment",
    "NO_ONLINE_BOOKING": "booking",
    "NO_SCHEMA_MARKUP": "schema",
    "SITE_NO_CHAT": "chat",
    "SITE_NO_ANALYTICS": "analytics",
    "SITE_NO_META_DESCRIPTION": "meta",
    "SITE_SINGLE_LANGUAGE": "labg",
    "SITE_NO_HTTPS": "https",
    "SITE_NO_VIEWPORT": "mobile",
    "SITE_ROBOTS_DISALLOWED": "robots",
    "SITE_PAGE_COUNT": "pages",
}


def main() -> int:
    db = sqlite3.connect(DB)
    db.row_factory = sqlite3.Row

    phones = {r[0] for r in db.execute(
        "SELECT DISTINCT company_id FROM observations WHERE signal_code='GE_PHONE' AND trim(coalesce(value_text,''))<>''")}
    emails = {r[0] for r in db.execute(
        "SELECT DISTINCT company_id FROM observations WHERE signal_code='GE_EMAIL' AND trim(coalesce(value_text,''))<>''")}
    gaps: dict[str, list[str]] = {}
    for cid, code in db.execute(
            "SELECT DISTINCT company_id, signal_code FROM observations WHERE signal_code LIKE 'SITE_%' OR signal_code LIKE 'NO_%'"):
        gaps.setdefault(cid, []).append(code)

    rows = []
    counts = {"no_site": 0, "site_fix": 0, "research": 0}
    counts_reach = {"no_site": 0, "site_fix": 0, "research": 0}

    for r in db.execute("SELECT id, name, website, phone, industry, location, source FROM companies"):
        cid = r["id"]
        has_site = bool((r["website"] or "").strip())
        reachable = bool((r["phone"] or "").strip()) or cid in phones or cid in emails
        if has_site:
            route = "site_fix"
            labels = sorted({GAP_LABELS.get(g, g) for g in gaps.get(cid, [])})
        elif reachable:
            route = "no_site"
            labels = []
        else:
            route = "research"
            labels = []
        counts[route] += 1
        if reachable:
            counts_reach[route] += 1
        rows.append({
            "id": cid, "name": r["name"], "city": r["location"], "industry": r["industry"],
            "has_site": int(has_site), "reachable": int(reachable), "route": route,
            "gaps": ";".join(labels), "source": r["source"], "website": r["website"] or "",
        })

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    print("companies:", len(rows))
    for k in ("no_site", "site_fix", "research"):
        print("  %-9s %5d  (reachable %d)" % (k, counts[k], counts_reach[k]))
    print("top gaps:", ", ".join("%s=%d" % (k, v) for k, v in sorted(
        ((GAP_LABELS.get(c, c), sum(1 for g in gaps.values() if c in g)) for c in {x for gs in gaps.values() for x in gs}),
        key=lambda kv: -kv[1])[:6]))
    print("csv →", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
