#!/usr/bin/env python3
"""Verify the 'no_site' shortlist against ordo business_company: does the company really have no website?

harvey.db's website field is only as good as the sources that fed it: a hotel
with a real site can still land in route A. Before an offer, check ordo's
business_company(name, city) and record the website it knows.
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path

sys.path.insert(0, "/root/sitech/harvey-ge/scripts")
import ge_ordo_pipeline as P  # noqa: E402

SRC = Path("/root/sitech/harvey-ge/data/top_candidates_2026-12-17.csv")
OUT = Path("/root/sitech/harvey-ge/data/verify_no_site.csv")


def main() -> int:
    ordo = P.load_ordo()
    rows = [r for r in csv.DictReader(SRC.open(encoding="utf-8-sig")) if r["route"] == "no_site"]
    out = []
    for r in rows:
        try:
            c = ordo.business_company(name=r["name"], city=r["city"])
        except Exception as exc:  # noqa: BLE001
            out.append({"name": r["name"], "city": r["city"], "found": "", "website": "", "id_code": ""})
            print("  !", r["name"], type(exc).__name__)
            continue
        site = c.get("website") or ""
        out.append({"name": r["name"], "city": r["city"], "found": c.get("found"),
                    "website": site, "id_code": c.get("id_code") or ""})
        print(("SITE " if site else "none ") + r["name"][:40] + " | " + site)

    with OUT.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=["name", "city", "found", "website", "id_code"])
        w.writeheader()
        for x in out:
            w.writerow({k: x.get(k, "") for k in w.fieldnames})
    print("verified:", len(out), "with site:", sum(1 for x in out if x.get("website")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
