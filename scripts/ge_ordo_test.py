"""Live test of ordo-mcp's business layer from the sales side.

Calls the new business_* tools the way Hermes-Sales would, writes the result to
data/ordo_test.json + data/ordo_test.csv, and prints what a testing report needs:
per-category counts, contact coverage, dedupe merges, and errors.

Run with ordo-mcp's venv (it has the deps):
    cd /root/.hermes/mcp/ordo-mcp && .venv/bin/python <this file>
"""

from __future__ import annotations

import csv
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, "/root/.hermes/mcp/ordo-mcp")

import mcp_server as m  # noqa: E402

OUT = Path("/root/sitech/harvey-ge/data")
CATEGORIES = ["სასტუმრო", "რესტორანი", "სტომატოლოგია", "სილამაზის სალონი", "მშენებლობა"]
CITY = "ბათუმი"


def phone_of(item: dict):
    phones = item.get("phones") or []
    return phones[0] if phones else ""


def main() -> int:
    results = {}
    rows = []
    t0 = time.time()
    for cat in CATEGORIES:
        started = time.time()
        r = m.business_search(category=cat, city=CITY, limit=25)
        dt = round(time.time() - started, 1)
        items = r.get("items") or []
        results[cat] = {
            "total_unique": r.get("total_unique"),
            "returned": len(items),
            "source_counts": r.get("source_counts"),
            "missing": r.get("missing_sources"),
            "partial": r.get("partial"),
            "duplicates_merged": r.get("duplicates_merged"),
            "seconds": dt,
        }
        called = sum(1 for i in items if phone_of(i))
        with_id = sum(1 for i in items if i.get("id_code"))
        print(f"{cat:18s} {dt:5.1f}s · {len(items):2d} items · unique {r.get('total_unique')} · "
              f"phone {called}/{len(items)} · id {with_id}/{len(items)} · "
              f"merged {r.get('duplicates_merged')} · missing {r.get('missing_sources')}")
        for it in items:
            rows.append({
                "category": cat, "name": it.get("name"), "city": it.get("city"),
                "phone": phone_of(it), "email": (it.get("emails") or [""])[0],
                "website": it.get("website") or "",
                "id_code": it.get("id_code") or "",
                "sources": ";".join(sorted({s.get("source", "") for s in it.get("sources", [])})),
            })

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "ordo_test.json").write_text(json.dumps(results, ensure_ascii=False, indent=1))
    with (OUT / "ordo_test.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=["category", "name", "city", "phone", "email",
                                          "website", "id_code", "sources"])
        w.writeheader()
        w.writerows(rows)

    print(f"\ntotal rows: {len(rows)} in {round(time.time() - t0, 1)}s → data/ordo_test.csv")

    # One dossier on the best-known Batumi hotel for a look at the full card.
    top = next((it for it in rows if it.get("id_code")), None)
    if top:
        started = time.time()
        d = m.business_dossier(id_code=top["id_code"])
        print(f"\ndossier {top['name']} ({top['id_code']}) in {round(time.time()-started,1)}s: "
              f"keys={sorted(d.keys())}")
        print(" activity_signals:", d.get("activity_signals"))
        print(" digital_gaps:", (d.get("digital_gaps") or [])[:4])
        print(" missing_sections:", d.get("missing_sections"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
