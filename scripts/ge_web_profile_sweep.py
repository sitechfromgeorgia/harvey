#!/usr/bin/env python3
"""Web-profile sweep: business_web_profile for every company with a website and no fresh profile.

Plan 5.1 (ORDO-BUSINESS-PLAN.md): for companies that have a website and whose
`profile_checked_at` is NULL or older than 14 days, call ordo's
business_web_profile (home page + at most one contact page), write the
digital-gap signals into `observations` (collector `ordo:enrich`) and stamp
`profile_checked_at`.

    python3 scripts/ge_web_profile_sweep.py --limit 50
    python3 scripts/ge_web_profile_sweep.py --dry-run --limit 10
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ge_ordo_pipeline as P  # noqa: E402

QUERY = """
SELECT id, name, website FROM companies
WHERE website IS NOT NULL AND trim(website) <> ''
  AND (profile_checked_at IS NULL OR profile_checked_at < datetime('now', '-14 day'))
ORDER BY (profile_checked_at IS NOT NULL), created_at DESC
LIMIT ?
"""


def main() -> int:
    ap = argparse.ArgumentParser(description="ordo business_web_profile sweep over harvey.db")
    ap.add_argument("--limit", type=int, default=50)
    ap.add_argument("--db", default=str(P.DEFAULT_DB))
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    conn = P.connect(args.db)
    ordo = P.load_ordo()
    rows = conn.execute(QUERY, (args.limit,)).fetchall()
    P.ensure_signal_codes(conn)

    done = failed = obs_added = 0
    for row in rows:
        cid, name, website = row[0], row[1] or "", row[2] or ""
        try:
            web = ordo.business_web_profile(website=website)
        except Exception as exc:  # noqa: BLE001 — one bad site must not stop the sweep
            failed += 1
            print("  ! %s: %s: %s" % (name[:40], type(exc).__name__, str(exc)[:120]))
            continue
        obs = P.observation_rows(cid, "", {}, {}, web)
        gaps = web.get("gaps") or []
        status = web.get("http_status")
        if args.dry_run:
            print("[dry] %-40s %s gaps=%s" % (name[:40], status, ",".join(map(str, gaps))))
            done += 1
            continue
        written = P.write_observations(conn, obs, P.ENRICH_COLLECTOR) if obs else {"added": 0}
        conn.execute("UPDATE companies SET profile_checked_at = CURRENT_TIMESTAMP WHERE id = ?", (cid,))
        conn.commit()
        obs_added += written["added"]
        done += 1
        print("%-40s %s obs+%d gaps=%s" % (name[:40], status, written["added"], ",".join(map(str, gaps))))

    print("sweep: %d companies · %d failures · %d new observations%s" % (
        done, failed, obs_added, " (dry-run)" if args.dry_run else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
