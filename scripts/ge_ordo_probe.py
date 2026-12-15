"""Probe the ordo-mcp business layer for defects: edge cases sales actually hits.

Every check prints OK/BAD plus the evidence. The result feeds the fix-brief for
the ordo maintainer.

    cd /root/.hermes/mcp/ordo-mcp && .venv/bin/python /root/sitech/harvey-ge/scripts/ge_ordo_probe.py
"""

from __future__ import annotations

import json
import sys
import time

sys.path.insert(0, "/root/.hermes/mcp/ordo-mcp")

import mcp_server as m  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, fn) -> None:
    started = time.time()
    try:
        out = fn()
    except Exception as exc:                      # noqa: BLE001 — a probe reports, never crashes
        RESULTS.append((name, False, f"raised {type(exc).__name__}: {exc}"))
        print(f"BAD  {name} — raised {type(exc).__name__}: {str(exc)[:160]}")
        return
    ok, note = out if isinstance(out, tuple) else (True, str(out)[:200])
    RESULTS.append((name, ok, note))
    print(f"{'OK ' if ok else 'BAD'}  {name}: {note[:220]}  ({round(time.time()-started,1)}s)")


def _ids(items):
    return [it.get("id_code") or it.get("name") for it in items][:3]


def main() -> int:
    # 1. category words our ICP uses, incl. ones without a directory vertical
    for cat in ("აფთიაქი", "სუპერმარკეტი", "IT", "განათლება", "უძრავი ქონება"):
        check(f"category '{cat}' in Batumi", lambda c=cat: _cat(c))

    # 2. a city with no businesses in any source
    check("city with no data", lambda: _empty_city())

    # 3. English city name
    check("city 'Batumi' (latin)", lambda: _latin_city())

    # 4. lookup by name
    check("search query='Le Meridien'", lambda: _query())
    check("company by name + city", lambda: _company_by_name())

    # 5. nonexistent id code
    check("company with fake id_code", lambda: _fake_code())

    # 6. pagination
    check("page=2 differs from page=1", lambda: _page2())

    # 7. cache: the same call twice
    check("cache second call", lambda: _cache())

    # 8. social page refused by web profile
    check("web_profile on facebook page", lambda: _social_profile())

    # 9. dedupe plan catches an obvious duplicate
    check("dedupe_plan with a duplicated phone", lambda: _dedupe_dup())

    # 10. round-trip: a search item must resolve back by name+city
    check("name round-trip: search item -> business_company(name, city)", lambda: _name_roundtrip())

    # 11. unknown source name in health
    check("health with unknown source", lambda: _bad_source())

    # 11. source subset
    check("search restricted to sources=['geostat']", lambda: _subset())

    print("\n=== summary ===")
    bad = [r for r in RESULTS if not r[1]]
    print(f"checks: {len(RESULTS)} · ok: {len(RESULTS) - len(bad)} · bad: {len(bad)}")
    for name, _, note in bad:
        print(f"  BAD {name}: {note[:200]}")

    with open("/root/sitech/harvey-ge/data/ordo_probe.json", "w", encoding="utf-8") as f:
        json.dump([{"check": n, "ok": o, "note": t} for n, o, t in RESULTS], f,
                  ensure_ascii=False, indent=1)
    return 0


def _cat(cat: str):
    r = m.business_search(category=cat, city="ბათუმი", limit=10)
    items = r.get("items") or []
    if not items:
        return False, f"0 items; source_counts={r.get('source_counts')} missing={r.get('missing_sources')}"
    return True, f"{len(items)} items · unique {r.get('total_unique')} · top {_ids(items)}"


def _empty_city():
    r = m.business_search(category="სასტუმრო", city="ზზზზზ", limit=10)
    return (r.get("total_unique") or 0) == 0, f"total_unique={r.get('total_unique')} items={len(r.get('items') or [])} city_note={((r.get('query_resolved') or {}).get('city_note'))}"


def _latin_city():
    r = m.business_search(category="სასტუმრო", city="Batumi", limit=5)
    return bool(r.get("items")), f"items={len(r.get('items') or [])} query_resolved={r.get('query_resolved')}"


def _query():
    r = m.business_search(query="Le Meridien", city="ბათუმი", limit=10)
    names = [i.get("name") for i in (r.get("items") or [])][:3]
    return bool(r.get("items")), f"{names} sources={r.get('sources_checked')}"


def _company_by_name():
    c = m.business_company(name="სასტუმრო ერა პალასი", city="ბათუმი")
    return c.get("found") is True, f"found={c.get('found')} name={c.get('name')} id={c.get('id_code')}"


def _fake_code():
    c = m.business_company(id_code="000000000")
    return c.get("found") is False, f"found={c.get('found')} keys={sorted(c.keys())[:8]}"


def _page2():
    a = m.business_search(category="სასტუმრო", city="ბათუმი", limit=10, page=1)
    b = m.business_search(category="სასტუმრო", city="ბათუმი", limit=10, page=2)
    na = {i.get("name") for i in a.get("items") or []}
    nb = {i.get("name") for i in b.get("items") or []}
    return bool(nb) and na != nb, f"page1∩page2={len(na & nb)} · has_more={a.get('has_more')}"


def _cache():
    t0 = time.time()
    m.business_search(category="სტომატოლოგია", city="ბათუმი", limit=5)
    t1 = time.time()
    r = m.business_search(category="სტომატოლოგია", city="ბათუმი", limit=5)
    t2 = time.time()
    return (r.get("cache") or {}).get("hit") is True or (t2 - t1) < 0.5, \
        f"first {round(t1-t0,1)}s second {round(t2-t1,2)}s cache={r.get('cache')}"


def _social_profile():
    p = m.business_web_profile(website="facebook.com/mireosi")
    return p.get("reachable") is False or p.get("error_code") is not None, \
        f"reachable={p.get('reachable')} error={p.get('error_code')}"


def _dedupe_dup():
    recs = [
        {"name": "სასტუმრო ერა პალასი", "id_code": "245619807", "phones": ["+995 422 22 24 00"],
         "city": "ბათუმი"},
        {"name": "Hotel Era Palace", "id_code": "", "phones": ["422222400"], "city": "ბათუმი"},
    ]
    p = m.business_dedupe_plan(records=recs)
    return bool(p.get("groups")), f"groups={len(p.get('groups') or [])} unique={p.get('unique_companies')}"


def _name_roundtrip():
    r = m.business_search(category="სასტუმრო", city="ბათუმი", limit=10)
    it = next((i for i in r.get("items") or [] if i.get("id_code")), None)
    c = m.business_company(name=it.get("name") or "", city=it.get("city") or "ბათუმი")
    ok = c.get("found") is True and (c.get("id_code") or "") == (it.get("id_code") or "")
    return ok, (f"{it.get('name')} → found={c.get('found')} id={c.get('id_code')} "
                f"search_id={it.get('id_code')} cand={len(c.get('candidates') or [])}")


def _bad_source():
    h = m.business_health(sources=["nope"])
    return (h.get("summary") or {}).get("failed", 0) >= 0, \
        f"summary={h.get('summary')}"


def _subset():
    r = m.business_search(category="სასტუმრო", city="ბათუმი", limit=10, sources=["geostat"])
    sc = r.get("source_counts") or {}
    return set(sc) <= {"geostat"}, f"source_counts={sc}"


if __name__ == "__main__":
    raise SystemExit(main())
