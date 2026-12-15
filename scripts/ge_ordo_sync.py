"""Pull ordo-mcp's business search into our database without duplicates.

Why this exists: ordo-mcp (263 tools) now answers "which Batumi hotels exist,
with phone, e-mail, website and ID code" across ten public sources in a couple of
seconds. Our SQLite (Harvey) is where the leads, the service fit and the
outreach live. This script is the bridge: it calls `business_search` per
category × city and writes what comes back into `companies` + `observations`,
reusing the identity keys so a company we already hold is enriched, not cloned.

Matching order, strongest first (same hierarchy as harvey/identity.py):
    1. id_code  — an existing GE_ID_CODE observation
    2. phone    — the last 9 digits of any phone we already hold
    3. domain   — the company's domain, normalised
    4. name+city — last resort, only for a distinctive name

Run with ordo-mcp's venv (it has the deps):
    cd /root/.hermes/mcp/ordo-mcp && .venv/bin/python /root/sitech/harvey-ge/scripts/ge_ordo_sync.py
"""

from __future__ import annotations

import asyncio
import csv
import sys
from pathlib import Path

sys.path.insert(0, "/root/.hermes/mcp/ordo-mcp")
sys.path.insert(0, "/root/sitech/harvey-ge")

import mcp_server as ordo  # noqa: E402

from harvey.identity import keys_for  # noqa: E402
from harvey.models import Company  # noqa: E402
from harvey.state import StateManager  # noqa: E402

DB = "/root/sitech/harvey-ge/data/harvey.db"
CATEGORIES = ["სასტუმრო", "რესტორანი", "სილამაზის სალონი", "სტომატოლოგია", "კლინიკა",
              "აფთიაქი", "სუპერმარკეტი", "უძრავი ქონება", "მშენებლობა",
              "ავტომობილების ქირაობა", "ტურისტული სააგენტო", "სპორტული დარბაზი",
              "განათლება", "IT"]
CITIES = ["ბათუმი", "ქობულეთი"]
LIMIT = 30


def load_index() -> dict:
    """key -> company_id, built from what the database already holds."""
    import sqlite3

    db = sqlite3.connect(DB)
    db.row_factory = sqlite3.Row
    index: dict[str, str] = {}

    for r in db.execute("SELECT id, domain, phone, name, location FROM companies"):
        for kind, key in keys_for(domain=r["domain"] or "", phone=r["phone"] or "",
                                  name=r["name"] or "", city=r["location"] or "").items():
            index.setdefault(key, r["id"])

    for r in db.execute("SELECT company_id, signal_code, value_text FROM observations "
                        "WHERE signal_code IN ('GE_ID_CODE','GE_PHONE','GE_EMAIL')"):
        c = db.execute("SELECT name, location FROM companies WHERE id=?",
                       (r["company_id"],)).fetchone()
        if not c:
            continue
        if r["signal_code"] == "GE_ID_CODE":
            key = keys_for(id_code=r["value_text"] or "").get("id")
        else:
            key = keys_for(phone=r["value_text"] or "",
                           name=c["name"] or "", city=c["location"] or "").get("phone")
        if key:
            index.setdefault(key, r["company_id"])
    return index


def find(index: dict, item: dict) -> str:
    keys = keys_for(id_code=item.get("id_code") or "",
                    phone=(item.get("phones") or [""])[0],
                    domain=_domain(item.get("website") or ""),
                    name=item.get("name") or "", city=item.get("city") or "")
    for order in ("id", "phone", "domain", "name"):
        if order in keys and keys[order] in index:
            return index[keys[order]]
    return ""


def _domain(url: str) -> str:
    from urllib.parse import urlparse
    if not url:
        return ""
    host = urlparse(url if "//" in url else f"//{url}", scheme="https").hostname or ""
    return host.lower().removeprefix("www.")


async def main() -> int:
    store = StateManager(DB)
    await store.init_db()
    index = load_index()

    new_companies = 0
    matched = 0
    rows: list[dict] = []
    summary: list[dict] = []

    for city in CITIES:
        for cat in CATEGORIES:
            try:
                r = ordo.business_search(category=cat, city=city, limit=LIMIT)
            except Exception as exc:                     # noqa: BLE001
                print(f"  ! {cat}/{city}: {type(exc).__name__}: {exc}")
                continue
            items = r.get("items") or []
            added = merged = 0
            for it in items:
                cid = find(index, it)
                is_new = not cid
                if is_new:
                    company = Company(
                        name=(it.get("name") or "")[:160],
                        phone=(it.get("phones") or [""])[0] if it.get("phones") else "",
                        website=it.get("website") or "",
                        domain=_domain(it.get("website") or ""),
                        industry=cat,
                        location=it.get("city") or city,
                        source="ordo:business_search",
                        source_url=((it.get("sources") or [{}])[0].get("source_url") or ""),
                        external_id=f"ordo:{(it.get('id_code') or (it.get('phones') or [''])[0] or it.get('name'))[:60]}",
                    )
                    cid = await store.add_company(company)
                    new_companies += 1
                    added += 1
                    for kind, key in keys_for(id_code=it.get("id_code") or "",
                                              phone=company.phone,
                                              domain=company.domain,
                                              name=company.name,
                                              city=company.location).items():
                        index.setdefault(key, cid)
                else:
                    matched += 1
                    merged += 1

                for code, value in (
                    ("GE_ID_CODE", it.get("id_code") or ""),
                    ("GE_PHONE", (it.get("phones") or [""])[0] if it.get("phones") else ""),
                    ("GE_EMAIL", (it.get("emails") or [""])[0] if it.get("emails") else ""),
                    ("GE_ACTIVITY", cat),
                ):
                    if value:
                        rows.append({
                            "company_id": cid, "signal_code": code, "collector": "ordo",
                            "value_text": str(value)[:300], "confidence": 1.0,
                            "evidence_url": ((it.get("sources") or [{}])[0].get("source_url") or ""),
                        })
            summary.append({"city": city, "category": cat, "unique": r.get("total_unique"),
                            "returned": len(items), "new": added, "merged": merged,
                            "missing": r.get("missing_sources")})
            print(f"  {city:9s} {cat[:16]:16s} returned {len(items):2d} · unique {r.get('total_unique')} · "
                  f"new {added:2d} · merged {merged:2d} · missing {len(r.get('missing_sources') or [])}")

    if rows:
        await store.add_observations(rows)

    out = Path("/root/sitech/harvey-ge/data/ordo_sync_summary.csv")
    with out.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=["city", "category", "unique", "returned", "new", "merged", "missing"],
                           extrasaction="ignore")
        w.writeheader()
        w.writerows(summary)

    print(f"\nordo sync: {new_companies} new companies · {matched} already known (merged) · "
          f"{len(rows)} observations · {len(summary)} queries")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
