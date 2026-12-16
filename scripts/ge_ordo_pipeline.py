#!/usr/bin/env python3
"""Ordo business_* answers -> harvey.db -> Twenty CRM (leads-intel pipeline).

Three verbs, all idempotent:

    enrich  one company: ordo dossiers + contacts + website profile -> observations
    sync    a category x city (or --all) business_search -> companies + observations
    (--push-crm on enrich) upsert the company and its named contacts into crm.sitech.ge

Why it exists: hermes-sales needs one command that turns ordo-mcp's Georgian
business sources into facts in Harvey and a dedupe-safe record in the CRM.
`scripts/ge_ordo_sync.py` was the draft that proved the search path; this file
keeps its identity-key matching and adds enrichment, an idempotent observation
store and the Twenty GraphQL upsert.

Run it with any Python from the repo (it re-execs itself under ordo-mcp's
interpreter when `mcp_server` is not importable there):

    python3 scripts/ge_ordo_pipeline.py enrich --id-code 245619807
    python3 scripts/ge_ordo_pipeline.py enrich --company-id <harvey company id> --push-crm
    python3 scripts/ge_ordo_pipeline.py sync --category სასტუმრო --city ბათუმი
    python3 scripts/ge_ordo_pipeline.py sync --all

Twelve new signal codes (digital gaps, procurement / permit / lien counts) are
registered in `signal_codes` on first write; see ENRICH_SIGNAL_CODES below and
the same entries in `harvey/signals.py`.

CRM detail (learned on the live Twenty schema, 2026-12-16): the standard
Company object has name, domainName and address (city) but no phone / source /
industry fields. Three custom TEXT fields exist now on the Company object and
are written by --push-crm: `leadPhone`, `leadSource`, `leadIndustry`. They
were created through the metadata API (createOneField); without them the
pipeline attaches the phone to the contact Person instead and reports it.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import subprocess
import sys
import urllib.parse
import uuid
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from harvey.identity import keys_for  # noqa: E402  (pure stdlib: no network, no mcp)

DEFAULT_DB = REPO / "data" / "harvey.db"
ORDO_DIR = "/root/.hermes/mcp/ordo-mcp"
ORDO_PYTHON = ORDO_DIR + "/.venv/bin/python"
TWENTY_URL = os.environ.get("TWENTY_GRAPHQL_URL", "https://crm.sitech.ge/graphql")
TWENTY_TOKEN_FILE = os.environ.get(
    "TWENTY_TOKEN_FILE", "/root/.config/sitech-vault/twenty-api-key-hermes-sales.txt")

ENRICH_COLLECTOR = "ordo:enrich"
SYNC_COLLECTOR = "ordo:sync"

# Same sweep as the draft ge_ordo_sync.py (14 categories x 2 cities = 28 queries).
CATEGORIES = ["სასტუმრო", "რესტორანი", "სილამაზის სალონი", "სტომატოლოგია", "კლინიკა",
              "აფთიაქი", "სუპერმარკეტი", "უძრავი ქონება", "მშენებლობა",
              "ავტომობილების ქირაობა", "ტურისტული სააგენტო", "სპორტული დარბაზი",
              "განათლება", "IT"]
CITIES = ["ბათუმი", "ქობულეთი"]
LIMIT = 30
# ── Signal vocabulary ────────────────────────────────────────────────
# Gaps the website profile reports -> signal codes.  The two codes that
# already existed in Harvey keep their names (NO_SCHEMA_MARKUP,
# NO_ONLINE_BOOKING) so harvey/services.py reads them without a change.
GAP_TO_SIGNAL = {
    "no_https": "SITE_NO_HTTPS",
    "no_mobile_viewport": "SITE_NO_VIEWPORT",
    "no_meta_description": "SITE_NO_META_DESCRIPTION",
    "no_structured_data": "NO_SCHEMA_MARKUP",
    "no_booking_detected": "NO_ONLINE_BOOKING",
    "no_payment_detected": "SITE_NO_PAYMENT",
    "no_chat_widget": "SITE_NO_CHAT",
    "no_analytics": "SITE_NO_ANALYTICS",
    "single_language_only": "SITE_SINGLE_LANGUAGE",
    "robots_disallowed": "SITE_ROBOTS_DISALLOWED",
    "no_website": "NO_WEBSITE",
}

# New codes written by the ordo enrichment.  Inserted into signal_codes with
# status='confirmed' on first write (INSERT ... ON CONFLICT DO NOTHING, so an
# existing row is never downgraded or overwritten).
ENRICH_SIGNAL_CODES = [
    ("SITE_NO_HTTPS", "საიტი HTTPS-ის გარეშე", "Website profile: no HTTPS on the site", "profile", "bool"),
    ("SITE_NO_VIEWPORT", "საიტი მობილურისთვის არ არის მორგებული", "Website profile: no mobile viewport meta tag", "profile", "bool"),
    ("SITE_NO_META_DESCRIPTION", "Meta description აკლია", "Website profile: no meta description on the home page", "profile", "bool"),
    ("SITE_NO_PAYMENT", "ონლაინ გადახდა ვერ დავინახეთ", "Website profile: no online payment marker on the pages read", "profile", "bool"),
    ("SITE_NO_CHAT", "ჩატის ვიჯეტი ვერ დავინახეთ", "Website profile: no chat widget marker on the pages read", "profile", "bool"),
    ("SITE_NO_ANALYTICS", "ანალიტიკა ვერ დავინახეთ", "Website profile: no analytics marker on the pages read", "profile", "bool"),
    ("SITE_SINGLE_LANGUAGE", "საიტი ერთ ენაზეა", "Website profile: the site carries one language only", "profile", "bool"),
    ("SITE_ROBOTS_DISALLOWED", "robots.txt აკრძალულია", "Website profile refused by robots.txt: nothing was fetched", "profile", "bool"),
    ("GE_TENDERS_TOTAL", "ტენდერების რაოდენობა", "Public tenders the company took part in (e-procurement, by ID code)", "profile", "num"),
    ("GE_CMR_TOTAL", "გამარტივებული შესყიდვების რაოდენობა", "Simplified purchases (CMR) the company supplied (e-procurement, by ID code)", "profile", "num"),
    ("GE_PERMITS_TOTAL", "ნებართვების რაოდენობა", "Construction permits tied to the company (companyinfo ID-confirmed + tcsa name match)", "profile", "num"),
    ("GE_LIENS_TOTAL", "ყადაღების/აკრძალვების რაოდენობა", "Current liens / prohibitions in the NAPR lien registry", "profile", "num"),
]


def normalise_domain(value: str) -> str:
    """Host of a URL or bare domain, lowercased, without www."""
    raw = (value or "").strip()
    if not raw:
        return ""
    if "//" not in raw:
        raw = "//" + raw
    host = urllib.parse.urlparse(raw).hostname or ""
    host = host.lower().rstrip(".")
    return host[4:] if host.startswith("www.") else host


def _now() -> str:
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat(sep=" ")


def ensure_signal_codes(conn: sqlite3.Connection) -> None:
    """Register the enrichment codes; never overwrite an existing decision."""
    rows = []
    for code, label, desc, category, value_type in ENRICH_SIGNAL_CODES:
        rows.append((code, label, desc, category, value_type, "ordo",
                     "free (ordo-mcp business sources)", 0.0))
    conn.executemany(
        "INSERT INTO signal_codes (code, label, description, category, value_type, "
        "collector, cost_note, confidence_floor, status) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'confirmed') ON CONFLICT(code) DO NOTHING",
        rows,
    )
    conn.commit()


# ── Observations: write-once per fact ────────────────────────────────

def _fact_key(signal_code: str, value_text: str, value_num: float | None) -> tuple:
    text = (value_text or "").strip()
    num = None if value_num is None else round(float(value_num), 6)
    return (signal_code, text, num)


def existing_fact_keys(conn: sqlite3.Connection, company_id: str, collector: str) -> set:
    cur = conn.execute(
        "SELECT signal_code, value_text, value_num FROM observations "
        "WHERE company_id = ? AND collector = ?", (company_id, collector))
    return {_fact_key(r[0], r[1], r[2]) for r in cur}


def write_observations(conn: sqlite3.Connection, rows: list[dict],
                       collector: str) -> dict:
    """Insert the rows whose fact is not stored yet for this company + collector.

    Idempotency is the fact tuple (signal_code, value_text, value_num) per
    (company, collector): a re-run of the same fetch inserts nothing, a new
    value from a later fetch is a new row (history is kept).
    """
    by_company: dict[str, list[dict]] = {}
    for r in rows:
        by_company.setdefault(r["company_id"], []).append(r)
    added = skipped = 0
    for company_id, crows in by_company.items():
        have = existing_fact_keys(conn, company_id, collector)
        payload = []
        for r in crows:
            key = _fact_key(r["signal_code"], r.get("value_text") or "", r.get("value_num"))
            if key in have:
                skipped += 1
                continue
            have.add(key)
            payload.append((
                uuid.uuid4().hex[:12], company_id, r["signal_code"], collector,
                r.get("value_num"), (r.get("value_text") or "")[:300],
                float(r.get("confidence", 1.0)), r.get("evidence_url") or "",
                r.get("observed_at"),
            ))
        if payload:
            conn.executemany(
                "INSERT INTO observations (id, company_id, signal_code, collector, "
                "value_num, value_text, confidence, evidence_url, observed_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, COALESCE(?, CURRENT_TIMESTAMP))",
                payload,
            )
            added += len(payload)
    conn.commit()
    return {"added": added, "skipped": skipped}


def _phone_digits(value: str) -> str:
    return re.sub(r"\D", "", value or "")


def observation_rows(company_id: str, id_code: str, dossier: dict,
                     contacts: dict, web_profile: dict) -> list[dict]:
    """Map ordo's dossier + contacts + web profile onto observation rows.

    Pure: takes the three ordo payloads as dicts and returns rows without
    touching a database or the network. Every row carries an evidence_url
    pointing at the source that proved the fact.
    """
    rows: list[dict] = []
    dossier = dossier or {}
    contacts = contacts or {}
    web = web_profile or {}
    company = dossier.get("company") or {}
    provenance = dossier.get("provenance") or []

    def provenance_url(section: str, default: str = "") -> str:
        for p in provenance:
            if isinstance(p, dict) and p.get("section") == section and p.get("source_url"):
                return p["source_url"]
        return default

    company_url = provenance_url("company")
    if not company_url:
        for p in provenance:
            if isinstance(p, dict) and p.get("source_url"):
                company_url = p["source_url"]
                break
    if not company_url:
        srcs = company.get("sources") or []
        if srcs and isinstance(srcs[0], dict):
            company_url = srcs[0].get("source_url") or ""
    if not company_url:
        company_url = "https://br.geostat.ge/"

    def add(code: str, *, value_num=None, value_text: str = "", url: str = "",
            confidence: float = 1.0) -> None:
        if value_num is None and not (value_text or "").strip():
            return
        rows.append({
            "company_id": company_id,
            "signal_code": code,
            "value_num": value_num,
            "value_text": (value_text or "").strip()[:300],
            "confidence": confidence,
            "evidence_url": url or company_url,
        })

    # identity + contacts
    code_value = str(id_code or company.get("id_code") or dossier.get("id_code") or "").strip()
    if code_value:
        add("GE_ID_CODE", value_text=code_value)

    seen_phones: dict[str, tuple] = {}
    seen_emails: dict[str, tuple] = {}

    def note_phone(value, url=""):
        digits = _phone_digits(value)
        if len(digits) >= 9 and digits not in seen_phones:
            seen_phones[digits] = ((value or "").strip(), url)

    def note_email(value, url=""):
        text = (value or "").strip()
        key = text.lower()
        if "@" in key and key not in seen_emails:
            seen_emails[key] = (text, url)

    for c in contacts.get("contacts") or []:
        if not isinstance(c, dict):
            continue
        if c.get("type") == "phone":
            note_phone(c.get("value"), c.get("source_url") or "")
        elif c.get("type") == "email":
            note_email(c.get("value"), c.get("source_url") or "")
    for phone in company.get("phones") or []:
        note_phone(phone, company_url)
    for email in company.get("emails") or []:
        note_email(email, company_url)
    for c in web.get("contacts") or []:
        if not isinstance(c, dict):
            continue
        url = c.get("source_url") or web.get("final_url") or ""
        if c.get("type") == "phone":
            note_phone(c.get("value"), url)
        elif c.get("type") == "email":
            note_email(c.get("value"), url)

    for value, url in seen_phones.values():
        add("GE_PHONE", value_text=value, url=url)
    for value, url in seen_emails.values():
        add("GE_EMAIL", value_text=value, url=url)

    # the register-published director (first one wins: one spelling, one person)
    head, head_url = "", ""
    for c in contacts.get("contacts") or []:
        if isinstance(c, dict) and c.get("type") == "director" and c.get("value"):
            head, head_url = str(c["value"]).strip(), c.get("source_url") or ""
            break
    if not head and company.get("director"):
        head = str(company["director"]).strip()
    if head:
        add("GE_HEAD", value_text=head, url=head_url or company_url)

    # digital gaps from the website profile (objective markers, no error profile)
    if not web.get("error_code"):
        web_url = web.get("final_url") or web.get("url") or ""
        for gap in web.get("gaps") or []:
            signal = GAP_TO_SIGNAL.get(gap)
            if signal:
                add(signal, value_num=1.0, url=web_url)

    # counts: procurement, permits, liens
    procurement = dossier.get("procurement")
    if isinstance(procurement, dict):
        purl = provenance_url("procurement", company_url)
        if procurement.get("tenders_total") is not None:
            add("GE_TENDERS_TOTAL", value_num=float(procurement.get("tenders_total") or 0), url=purl)
        if procurement.get("cmr_total") is not None:
            add("GE_CMR_TOTAL", value_num=float(procurement.get("cmr_total") or 0), url=purl)

    permits = dossier.get("permits")
    if isinstance(permits, dict):
        ci = permits.get("companyinfo") if isinstance(permits.get("companyinfo"), dict) else {}
        ts = permits.get("tcsa") if isinstance(permits.get("tcsa"), dict) else {}
        if "total" in ci or "total" in ts:
            total = float(ci.get("total") or 0) + float(ts.get("total") or 0)
            add("GE_PERMITS_TOTAL", value_num=total, url=provenance_url("permits", company_url))

    liens = dossier.get("liens")
    if isinstance(liens, dict) and "total" in liens:
        add("GE_LIENS_TOTAL", value_num=float(liens.get("total") or 0),
            url=liens.get("source_url") or provenance_url("liens", company_url))

    return rows
# ── Sync: business_search rows -> companies + observations ──────────

def load_index(conn: sqlite3.Connection) -> dict:
    """key -> company_id from what the database already holds."""
    index: dict[str, str] = {}
    for r in conn.execute("SELECT id, domain, phone, name, location FROM companies"):
        for _kind, key in keys_for(domain=r[1] or "", phone=r[2] or "",
                                   name=r[3] or "", city=r[4] or "").items():
            index.setdefault(key, r[0])
    cur = conn.execute(
        "SELECT o.company_id, o.signal_code, o.value_text "
        "FROM observations o WHERE o.signal_code IN ('GE_ID_CODE','GE_PHONE')")
    for company_id, signal, value in cur:
        if signal == "GE_ID_CODE":
            key = keys_for(id_code=value or "").get("id")
        else:
            key = keys_for(phone=value or "").get("phone")
        if key:
            index.setdefault(key, company_id)
    return index


def _item_keys(item: dict, city: str) -> dict:
    phones = item.get("phones") or []
    return keys_for(id_code=item.get("id_code") or "",
                    phone=phones[0] if phones else "",
                    domain=normalise_domain(item.get("website") or ""),
                    name=item.get("name") or "", city=item.get("city") or city)


def find_company(index: dict, item: dict) -> str:
    keys = _item_keys(item, item.get("city") or "")
    for kind in ("id", "phone", "domain", "name"):
        if kind in keys and keys[kind] in index:
            return index[keys[kind]]
    return ""


def register_index(index: dict, company_id: str, item: dict, city: str = "") -> None:
    for _kind, key in _item_keys(item, city).items():
        index.setdefault(key, company_id)


def upsert_company(conn: sqlite3.Connection, item: dict, category: str,
                   city: str) -> tuple[str, bool]:
    """Insert the company or return the existing row's id -> (id, created)."""
    phones = item.get("phones") or []
    phone = phones[0] if phones else ""
    website = (item.get("website") or "").strip()
    domain = normalise_domain(website)
    name = (item.get("name") or "")[:160]
    id_code = (item.get("id_code") or "").strip()
    external_id = "ordo:" + (id_code or phone or name)[:60]

    row = conn.execute("SELECT id FROM companies WHERE external_id = ? AND external_id != ''",
                       (external_id,)).fetchone()
    if row:
        return row[0], False
    if domain:
        row = conn.execute("SELECT id FROM companies WHERE domain = ? AND domain != ''",
                           (domain,)).fetchone()
        if row:
            return row[0], False
    cid = uuid.uuid4().hex[:12]
    now = _now()
    sources = item.get("sources") or [{}]
    source_url = sources[0].get("source_url") if isinstance(sources[0], dict) else ""
    try:
        conn.execute(
            "INSERT INTO companies (id, name, domain, website, industry, location, phone, "
            "source, source_url, external_id, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (cid, name, domain, website, category, item.get("city") or city, phone,
             "ordo:business_search", source_url or "", external_id, now, now))
        conn.commit()
    except sqlite3.IntegrityError:
        row = conn.execute("SELECT id FROM companies WHERE domain = ? OR external_id = ?",
                           (domain, external_id)).fetchone()
        return (row[0] if row else cid), False
    return cid, True


def item_observation_rows(company_id: str, item: dict, category: str) -> list[dict]:
    sources = item.get("sources") or [{}]
    url = sources[0].get("source_url") if isinstance(sources[0], dict) else ""
    phones = item.get("phones") or []
    emails = item.get("emails") or []
    rows = []
    for code, value in (("GE_ID_CODE", item.get("id_code") or ""),
                        ("GE_PHONE", phones[0] if phones else ""),
                        ("GE_EMAIL", emails[0] if emails else ""),
                        ("GE_ACTIVITY", category)):
        if value:
            rows.append({"company_id": company_id, "signal_code": code,
                         "value_num": None, "value_text": str(value)[:300],
                         "confidence": 1.0, "evidence_url": url or ""})
    return rows


def sync_query(conn: sqlite3.Connection, ordo, index: dict, category: str,
               city: str, limit: int = LIMIT) -> dict:
    result = ordo.business_search(category=category, city=city, limit=limit)
    items = result.get("items") or []
    rows: list[dict] = []
    new = merged = 0
    for item in items:
        cid = find_company(index, item)
        if cid:
            merged += 1
        else:
            cid, created = upsert_company(conn, item, category, city)
            new += 1 if created else 0
            merged += 0 if created else 1
            register_index(index, cid, item, city)
        rows.extend(item_observation_rows(cid, item, category))
    written = write_observations(conn, rows, SYNC_COLLECTOR) if rows else {"added": 0, "skipped": 0}
    return {"category": category, "city": city, "returned": len(items),
            "unique": result.get("total_unique"),
            "new": new, "merged": merged,
            "observations": written["added"], "observations_skipped": written["skipped"]}
# ── ordo loader ──────────────────────────────────────────────────────

def load_ordo():
    """Import mcp_server; re-exec under ordo-mcp's interpreter when needed.

    harvey-ge's own venv has no mcp; ordo-mcp's venv does, but a Hermes
    PYTHONPATH would shadow it with mcp 2.x — so PYTHONPATH is dropped on re-exec.
    """
    if ORDO_DIR not in sys.path:
        sys.path.insert(0, ORDO_DIR)
    try:
        import mcp_server
        return mcp_server
    except Exception as exc:  # noqa: BLE001 — any import failure means wrong interpreter
        if os.environ.get("ORDO_PIPELINE_REEXEC") == "1":
            raise SystemExit("ordo-mcp import failed: %s: %s" % (type(exc).__name__, exc))
        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        env["ORDO_PIPELINE_REEXEC"] = "1"
        os.execve(ORDO_PYTHON, [ORDO_PYTHON, str(Path(__file__).resolve()), *sys.argv[1:]], env)


def pick_website(company_row: dict, dossier: dict, contacts: dict) -> str:
    """The company's own site (never a social page), best source first."""
    candidates = [(dossier.get("company") or {}).get("website")]
    for c in contacts.get("contacts") or []:
        if isinstance(c, dict) and c.get("type") == "website":
            candidates.append(c.get("value"))
    candidates += [company_row.get("website"), company_row.get("domain")]
    for value in candidates:
        if not value:
            continue
        if "domain" not in keys_for(domain=value):     # skips social pages / bad hosts
            continue
        url = str(value).strip()
        host = normalise_domain(url)
        if host and "." in host:
            return url if "//" in url else "https://" + url
    return ""


# ── Twenty CRM (GraphQL) ─────────────────────────────────────────────

COMPANIES_QUERY = (
    "query($after: String) { companies(first: 100, after: $after) { "
    "pageInfo { hasNextPage endCursor } edges { node { id name leadPhone leadSource "
    "leadIndustry domainName { primaryLinkUrl } address { addressCity } } } } }"
)
PEOPLE_QUERY = (
    "query($after: String) { people(first: 100, after: $after) { "
    "pageInfo { hasNextPage endCursor } edges { node { id name { firstName lastName } "
    "jobTitle emails { primaryEmail } phones { primaryPhoneNumber } company { id } } } } }"
)
CREATE_COMPANY = "mutation($data: CompanyCreateInput!) { createCompany(data: $data) { id name } }"
UPDATE_COMPANY = "mutation($id: UUID!, $data: CompanyUpdateInput!) { updateCompany(id: $id, data: $data) { id name } }"
CREATE_PERSON = "mutation($data: PersonCreateInput!) { createPerson(data: $data) { id name { firstName lastName } } }"
UPDATE_PERSON = "mutation($id: UUID!, $data: PersonUpdateInput!) { updatePerson(id: $id, data: $data) { id } }"


def crm_gql(query: str, variables: dict | None = None) -> dict:
    """Live GraphQL transport: curl, token read from the vault file (never printed)."""
    try:
        token = open(TWENTY_TOKEN_FILE).read().strip()
    except OSError:
        return {"errors": [{"message": "Twenty token file missing"}]}
    payload = json.dumps({"query": query, "variables": variables or {}})
    cmd = ["curl", "-s", "-m", "60", "-X", "POST", TWENTY_URL,
           "-H", "Authorization: Bearer " + token,
           "-H", "Content-Type: application/json",
           "-d", payload]
    res = subprocess.run(cmd, capture_output=True, text=True)
    try:
        return json.loads(res.stdout)
    except Exception:  # noqa: BLE001
        return {"errors": [{"message": "non-JSON Twenty response: " + (res.stdout or res.stderr)[:200]}]}


def _twenty_check(res: dict, op: str) -> None:
    if res.get("errors"):
        raise RuntimeError("Twenty %s failed: %s" % (op, json.dumps(res["errors"], ensure_ascii=False)[:400]))


def fetch_pages(gql, query: str, key: str) -> list[dict]:
    out: list[dict] = []
    cursor = None
    for _ in range(50):
        res = gql(query, {"after": cursor})
        _twenty_check(res, "query " + key)
        conn = ((res.get("data") or {}).get(key) or {})
        for edge in conn.get("edges") or []:
            out.append(edge.get("node") or {})
        info = conn.get("pageInfo") or {}
        if not info.get("hasNextPage") or not info.get("endCursor"):
            break
        cursor = info["endCursor"]
    return out


def company_payload(company_row: dict, dossier: dict, contacts: dict) -> tuple[dict, str]:
    """The Twenty Company fields we can honestly write, and the domain we upsert on."""
    d_company = dossier.get("company") or {}
    website = str(d_company.get("website") or company_row.get("website") or
                  company_row.get("domain") or "").strip()
    domain = normalise_domain(website) or (company_row.get("domain") or "").strip().lower()
    data: dict = {"name": (company_row.get("name") or d_company.get("name") or "").strip()}
    if website or domain:
        url = website if "//" in website else "https://" + (domain or website)
        data["domainName"] = {"primaryLinkUrl": url, "primaryLinkLabel": domain or website}
    city = str(company_row.get("location") or d_company.get("city") or "").strip()
    if city:
        data["address"] = {"addressCity": city}
    phone = str(company_row.get("phone") or "").strip()
    if not phone:
        for c in contacts.get("contacts") or []:
            if isinstance(c, dict) and c.get("type") == "phone" and c.get("value"):
                phone = str(c["value"]).strip()
                break
    if phone:
        data["leadPhone"] = phone
    if company_row.get("source"):
        data["leadSource"] = str(company_row["source"])[:200]
    if company_row.get("industry"):
        data["leadIndustry"] = str(company_row["industry"])[:200]
    return data, domain


def upsert_crm_company(gql, data: dict, domain: str, existing: list[dict] | None = None) -> tuple[str, str]:
    nodes = existing if existing is not None else fetch_pages(gql, COMPANIES_QUERY, "companies")
    target = None
    if domain:
        for n in nodes:
            n_dom = normalise_domain(((n.get("domainName") or {}).get("primaryLinkUrl") or ""))
            if n_dom and n_dom == domain:
                target = n
                break
    if not target:
        name_key = (data.get("name") or "").strip().lower()
        for n in nodes:
            if (n.get("name") or "").strip().lower() == name_key:
                target = n
                break
    if target:
        res = gql(UPDATE_COMPANY, {"id": target["id"], "data": data})
        _twenty_check(res, "updateCompany")
        node = (res.get("data") or {}).get("updateCompany") or {}
        return node.get("id") or target["id"], "updated"
    res = gql(CREATE_COMPANY, {"data": data})
    _twenty_check(res, "createCompany")
    node = (res.get("data") or {}).get("createCompany") or {}
    return node.get("id") or "", "created"


def split_name(full: str) -> dict:
    parts = (full or "").split()
    if not parts:
        return {"firstName": "", "lastName": ""}
    if len(parts) == 1:
        return {"firstName": parts[0], "lastName": ""}
    return {"firstName": parts[0], "lastName": " ".join(parts[1:])}


def person_seeds(contacts: dict, dossier: dict) -> list[dict]:
    """Named people from the contacts payload: first director + contact persons."""
    seeds: list[dict] = []
    seen: set = set()

    def add(name, title="", email="", phone=""):
        key = (name or "").strip().lower()
        if not key or key in seen:
            return
        seen.add(key)
        seeds.append({"name": name.strip(), "jobTitle": title or "",
                      "email": email or "", "phone": phone or ""})

    for c in contacts.get("contacts") or []:
        if isinstance(c, dict) and c.get("type") == "director" and c.get("value"):
            add(str(c["value"]), "Director")
            break
    for c in contacts.get("contacts") or []:
        if isinstance(c, dict) and c.get("type") == "contact_person" and c.get("value"):
            add(str(c["value"]), c.get("role") or "", c.get("email") or "", c.get("phone") or "")
    director = (dossier.get("company") or {}).get("director")
    if director:
        add(str(director), "Director")
    return seeds


def upsert_crm_person(gql, seed: dict, company_id: str, existing: list[dict]) -> tuple[str, str]:
    email = (seed.get("email") or "").strip()
    name = split_name(seed.get("name") or "")
    data: dict = {"name": name, "companyId": company_id}
    if seed.get("jobTitle"):
        data["jobTitle"] = seed["jobTitle"]
    if email:
        data["emails"] = {"primaryEmail": email}
    if seed.get("phone"):
        data["phones"] = {"primaryPhoneNumber": seed["phone"]}

    target = None
    if email:
        for p in existing:
            pe = ((p.get("emails") or {}).get("primaryEmail") or "").strip().lower()
            if pe and pe == email.lower():
                target = p
                break
    if not target:
        for p in existing:
            pn = p.get("name") or {}
            pc = (p.get("company") or {}).get("id")
            if pc == company_id and (pn.get("firstName") or "") == name["firstName"] and (pn.get("lastName") or "") == name["lastName"]:
                target = p
                break
    if target:
        res = gql(UPDATE_PERSON, {"id": target["id"], "data": data})
        _twenty_check(res, "updatePerson")
        return target["id"], "updated"
    res = gql(CREATE_PERSON, {"data": data})
    _twenty_check(res, "createPerson")
    node = (res.get("data") or {}).get("createPerson") or {}
    return node.get("id") or "", "created"


def push_to_crm(gql, company_row: dict, dossier: dict, contacts: dict) -> dict:
    """Upsert company + named contacts; idempotent on domain/name (company) and
    email/name+company (person). Returns ids and the read-back record."""
    existing_companies = fetch_pages(gql, COMPANIES_QUERY, "companies")
    data, domain = company_payload(company_row, dossier, contacts)
    company_id, company_action = upsert_crm_company(gql, data, domain, existing_companies)
    existing_people = fetch_pages(gql, PEOPLE_QUERY, "people")
    people = []
    for seed in person_seeds(contacts, dossier):
        pid, paction = upsert_crm_person(gql, seed, company_id, existing_people)
        people.append({"name": seed["name"], "id": pid, "action": paction})
    readback = None
    for n in fetch_pages(gql, COMPANIES_QUERY, "companies"):
        if n.get("id") == company_id:
            readback = n
            break
    return {"company_id": company_id, "company_action": company_action,
            "people": people, "readback": readback}
# ── Enrich + CLI ─────────────────────────────────────────────────────

def connect(db_path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    return conn


def resolve_company(conn: sqlite3.Connection, *, id_code: str = "", company_id: str = "") -> dict | None:
    """Find the company row by harvey id or GE_ID_CODE; None when unknown."""
    row = None
    if company_id:
        row = conn.execute("SELECT * FROM companies WHERE id = ?", (company_id,)).fetchone()
    elif id_code:
        r = conn.execute(
            "SELECT company_id FROM observations WHERE signal_code = 'GE_ID_CODE' AND value_text = ? "
            "ORDER BY observed_at DESC LIMIT 1", (id_code,)).fetchone()
        if r:
            row = conn.execute("SELECT * FROM companies WHERE id = ?", (r[0],)).fetchone()
        if row is None:
            row = conn.execute(
                "SELECT * FROM companies WHERE external_id IN (?, ?)",
                ("geostat:" + id_code, "ordo:" + id_code)).fetchone()
    return dict(row) if row is not None else None


def company_id_code(conn: sqlite3.Connection, company_id: str) -> str:
    r = conn.execute(
        "SELECT value_text FROM observations WHERE company_id = ? AND signal_code = 'GE_ID_CODE' "
        "AND value_text != '' ORDER BY observed_at DESC LIMIT 1", (company_id,)).fetchone()
    return (r[0] if r else "").strip()


def enrich_company(conn: sqlite3.Connection, ordo, *, id_code: str = "", company_id: str = "",
                   push_crm: bool = False, gql=None, out=print) -> dict:
    """Enrich one harvey company from ordo: dossier + contacts + web profile.

    Writes observations idempotently (collector 'ordo:enrich').  CRM writes
    happen only when ``push_crm`` is true and a ``gql`` transport is given.
    """
    company = resolve_company(conn, id_code=id_code, company_id=company_id)
    if not company:
        raise ValueError("company not found in harvey.db (run sync first): id_code=%r company_id=%r"
                         % (id_code, company_id))
    cid = company["id"]
    code = (id_code or company_id_code(conn, cid) or "").strip()
    if not code:
        raise ValueError("no GE_ID_CODE observation for company %s: pass --id-code" % cid)

    dossier = ordo.business_dossier(id_code=code, probe_website=False)
    contacts = ordo.business_contacts(id_code=code, probe_website=False)
    website = pick_website(company, dossier, contacts)
    web = ordo.business_web_profile(website=website) if website else {}
    rows = observation_rows(cid, code, dossier, contacts, web)

    ensure_signal_codes(conn)
    written = write_observations(conn, rows, ENRICH_COLLECTOR)
    result = {"company_id": cid, "id_code": code, "facts": len(rows),
              "observations_added": written["added"], "observations_skipped": written["skipped"],
              "website": website, "crm": None}

    out("enrich %s · %s" % (company.get("name") or "", code))
    web_note = "web_profile(%s)" % website if website else "no website (web_profile skipped)"
    out("  ordo: business_dossier + business_contacts + " + web_note)
    out("  observations: %d new · %d already present · %d facts total" % (
        written["added"], written["skipped"], len(rows)))

    if push_crm:
        if gql is None:
            raise ValueError("--push-crm needs a gql transport")
        res = push_to_crm(gql, company, dossier, contacts)
        result["crm"] = res
        out("  crm: company %s (%s)" % (res["company_id"], res["company_action"]))
        for p in res["people"]:
            out("  crm: person %s (%s) %s" % (p["name"], p["action"], p["id"]))
        rb = res.get("readback") or {}
        out("  crm read-back: id=%s name=%s leadPhone=%s leadIndustry=%s leadSource=%s" % (
            rb.get("id"), rb.get("name"), rb.get("leadPhone"), rb.get("leadIndustry"), rb.get("leadSource")))
    else:
        out("  crm: dry-run, nothing written (add --push-crm to upsert the company and its contacts)")
    return result


def cmd_enrich(args) -> int:
    ordo = load_ordo()
    conn = connect(args.db)
    gql = crm_gql if args.push_crm else None
    try:
        enrich_company(conn, ordo, id_code=args.id_code or "", company_id=args.company_id or "",
                       push_crm=args.push_crm, gql=gql)
    except (ValueError, RuntimeError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    return 0


def cmd_sync(args) -> int:
    ordo = load_ordo()
    conn = connect(args.db)
    index = load_index(conn)
    if args.all:
        queries = [(city, cat) for city in CITIES for cat in CATEGORIES]
    else:
        if not args.category or not args.city:
            print("error: give --category and --city, or --all", file=sys.stderr)
            return 2
        queries = [(args.city, args.category)]
    totals = {"new": 0, "merged": 0, "observations": 0}
    for city, cat in queries:
        try:
            res = sync_query(conn, ordo, index, cat, city, args.limit)
        except Exception as exc:  # noqa: BLE001 — one failed query must not lose the rest
            print("  ! %s / %s: %s: %s" % (city, cat, type(exc).__name__, str(exc)[:200]))
            continue
        for key in totals:
            totals[key] += res.get(key) or 0
        print("  %s  %-20s returned %2d · unique %-4s · new %2d · merged %2d · obs %d" % (
            city, cat[:20], res["returned"], res["unique"], res["new"], res["merged"], res["observations"]))
    print("ordo sync: %d new companies · %d merged · %d observations · %d queries" % (
        totals["new"], totals["merged"], totals["observations"], len(queries)))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Ordo business_* -> harvey.db -> Twenty CRM pipeline")
    sub = p.add_subparsers(dest="cmd", required=True)

    en = sub.add_parser("enrich", help="enrich one company from business_dossier + contacts + web_profile")
    group = en.add_mutually_exclusive_group(required=True)
    group.add_argument("--id-code", help="9-digit company identification code")
    group.add_argument("--company-id", help="harvey company id")
    en.add_argument("--db", default=str(DEFAULT_DB))
    en.add_argument("--push-crm", action="store_true", help="upsert the company and its contacts into crm.sitech.ge")

    sy = sub.add_parser("sync", help="business_search rows -> companies + observations")
    sy.add_argument("--category", help="e.g. სასტუმრო")
    sy.add_argument("--city", help="e.g. ბათუმი")
    sy.add_argument("--all", action="store_true", help="14 categories x 2 cities")
    sy.add_argument("--limit", type=int, default=LIMIT)
    sy.add_argument("--db", default=str(DEFAULT_DB))
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "enrich":
        return cmd_enrich(args)
    if args.cmd == "sync":
        return cmd_sync(args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())





