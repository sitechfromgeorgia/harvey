#!/usr/bin/env python3
"""Top candidates shortlist from harvey.db: route A (no site) and B (site with gaps).

Reads sales_routes.csv (from ge_sales_routes.py) + harvey.db contacts, filters to
the ICP segments and produces data/top_candidates_2026-12-17.csv + a printed list.
Read-only, no network.
"""

from __future__ import annotations

import csv
import sqlite3
from pathlib import Path

BASE = Path("/root/sitech/harvey-ge/data")
DB = BASE / "harvey.db"
ROUTES = BASE / "sales_routes.csv"
OUT = BASE / "top_candidates_2026-12-17.csv"

SEGMENTS = ("სასტუმრო", "რესტორან", "სტომატოლოგ", "კლინიკ", "სილამაზ", "სალონ",
            "აფთიაქ", "მშენებლობ", "ტურისტულ", "უძრავ", "სუპერმარკ", "სპორტ",
            "განათლ", "ავტომობილ", "IT")


def main() -> int:
    db = sqlite3.connect(DB)
    db.row_factory = sqlite3.Row

    phones: dict[str, list[str]] = {}
    emails: dict[str, list[str]] = {}
    for cid, val in db.execute(
            "SELECT company_id, value_text FROM observations WHERE signal_code='GE_PHONE' "
            "AND trim(coalesce(value_text,''))<>'' GROUP BY 1,2"):
        phones.setdefault(cid, []).append(val)
    for cid, val in db.execute(
            "SELECT company_id, value_text FROM observations WHERE signal_code='GE_EMAIL' "
            "AND trim(coalesce(value_text,''))<>'' GROUP BY 1,2"):
        emails.setdefault(cid, []).append(val)

    rows = list(csv.DictReader(ROUTES.open(encoding="utf-8-sig")))
    cand = []
    for r in rows:
        ind = (r.get("industry") or "").lower()
        seg = next((s for s in SEGMENTS if s.lower() in ind), "")
        if not seg:
            continue
        cid = r["id"]
        phone = (db.execute("SELECT phone FROM companies WHERE id=?", (cid,)).fetchone()[0] or "")
        if not phone:
            phone = (phones.get(cid) or [""])[0]
        email = (emails.get(cid) or [""])[0]
        cand.append({
            "id": cid, "name": r["name"], "city": r["city"], "industry": r["industry"],
            "route": r["route"], "gaps": r["gaps"], "phone": phone, "email": email,
            "website": r["website"],
        })

    a = [c for c in cand if c["route"] == "no_site" and (c["phone"] or c["email"])]
    b = [c for c in cand if c["route"] == "site_fix" and (c["phone"] or c["email"])]
    # A: Batumi/Kobuleti first, phone before email-only
    a.sort(key=lambda c: (0 if (c["city"] or "") in ("ბათუმი", "ქობულეთი") else 1,
                          0 if c["phone"] else 1, c["name"]))
    # B: gap-rich first
    b.sort(key=lambda c: (-(len((c["gaps"] or "").split(";")) if c["gaps"] else 0), c["name"]))

    top = a[:12] + b[:8]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(top[0].keys()))
        w.writeheader()
        w.writerows(top)

    print("A candidates (no_site, ICP, contactable):", len(a), "| B (site_fix):", len(b))
    print("--- TOP 12 A ---")
    for c in top[:12]:
        print("  %-38s %-10s %-14s %s %s" % (c["name"][:38], c["city"], c["industry"][:14],
                                             ("tel:" + c["phone"]) if c["phone"] else "email",
                                             c["email"]))
    print("--- TOP 8 B ---")
    for c in top[12:]:
        print("  %-38s %-10s gaps=%s" % (c["name"][:38], c["city"], c["gaps"][:80]))
    print("csv →", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
