"""Tests for scripts/ge_ordo_pipeline.py — synthetic ordo payloads, no network.

The pipeline is split into pure functions (observation_rows, company_payload,
person_seeds) and small sqlite helpers; these tests pin the mapping, the
idempotency of the observation store, the identity-key upsert of the sync path
and the Twenty GraphQL upsert with a fake transport.
"""
import importlib.util
import sqlite3
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load_pipeline():
    path = ROOT / "scripts" / "ge_ordo_pipeline.py"
    spec = importlib.util.spec_from_file_location("ge_ordo_pipeline", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


PIPE = _load_pipeline()

DOSSIER = {
    "found": True,
    "id_code": "245619807",
    "partial": False,
    "company": {
        "name": "ერა პალას გონიო",
        "legal_name": "შპს ერა პალასი",
        "id_code": "245619807",
        "city": "ბათუმი",
        "website": "http://www.erapalace.ge",
        "phones": ["+995 422 22 24 00", "+995 555 12 34 56"],
        "emails": ["sales.gonio@erapalace.ge", "era.palace@gmail.com"],
        "director": "ამირან დარჩიძე",
    },
    "activity_signals": ["has_id_code", "has_website", "active_procurement_supplier"],
    "digital_gaps": [],
    "procurement": {"tenders_total": 0, "cmr_total": 84},
    "permits": {"companyinfo": {"total": 0}, "tcsa": {"total": 2}},
    "liens": {"total": 0, "source_url": "https://naprlmr.reestri.gov.ge/"},
    "provenance": [
        {"section": "company", "source": "geostat", "source_url": "https://br.geostat.ge/"},
        {"section": "procurement", "source": "e-procurement",
         "source_url": "https://tenders.procurement.gov.ge/"},
        {"section": "permits", "source": "companyinfo",
         "source_url": "https://www.companyinfo.ge/ka/corporations/371572"},
        {"section": "liens", "source": "liens", "source_url": "https://naprlmr.reestri.gov.ge/"},
    ],
}

CONTACTS = {
    "found": True,
    "id_code": "245619807",
    "contacts": [
        {"type": "phone", "value": "+995 422 22 24 00", "source": "biznesebi",
         "source_url": "https://biznesebi.ge/biznesi/era-palas-gonio"},
        {"type": "email", "value": "Sales.Gonio@erapalace.ge", "source": "biznesebi",
         "source_url": "https://biznesebi.ge/biznesi/era-palas-gonio"},
        {"type": "director", "value": "ამირან დარჩიძე", "source": "geostat",
         "source_url": "https://br.geostat.ge/"},
        {"type": "director", "value": "ამირანი დარჩიძე", "source": "companyinfo",
         "source_url": "https://www.companyinfo.ge/ka/corporations/371572"},
        {"type": "contact_person", "value": "ნინო ბერიძე", "role": "მენეჯერი",
         "email": "nino@erapalace.ge", "source": "website",
         "source_url": "http://www.erapalace.ge/contact"},
    ],
}

WEB = {
    "url": "http://www.erapalace.ge/",
    "final_url": "http://www.erapalace.ge/",
    "reachable": True,
    "http_status": 200,
    "gaps": ["no_https", "no_mobile_viewport", "no_meta_description", "no_structured_data",
             "no_booking_detected", "no_payment_detected", "no_chat_widget", "no_analytics",
             "single_language_only"],
    "contacts": [],
}


def make_db(tmp_path):
    conn = sqlite3.connect(tmp_path / "harvey_test.db")
    conn.row_factory = sqlite3.Row
    conn.executescript("""
    CREATE TABLE companies (
        id TEXT PRIMARY KEY, name TEXT DEFAULT '', domain TEXT DEFAULT '', website TEXT DEFAULT '',
        description TEXT DEFAULT '', industry TEXT DEFAULT '', company_size TEXT DEFAULT '',
        location TEXT DEFAULT '', source TEXT DEFAULT '', source_url TEXT DEFAULT '', notes TEXT DEFAULT '',
        created_at TEXT, updated_at TEXT, tech_stack_json TEXT DEFAULT '[]',
        signals_json TEXT DEFAULT '[]', external_id TEXT DEFAULT '', phone TEXT DEFAULT ''
    );
    CREATE UNIQUE INDEX uq_companies_domain ON companies(domain) WHERE domain != '';
    CREATE UNIQUE INDEX uq_companies_external ON companies(external_id) WHERE external_id != '';
    CREATE TABLE signal_codes (
        code TEXT PRIMARY KEY, label TEXT DEFAULT '', description TEXT DEFAULT '',
        category TEXT DEFAULT '', value_type TEXT DEFAULT 'text', collector TEXT DEFAULT '',
        cost_note TEXT DEFAULT '', status TEXT DEFAULT 'proposed',
        confidence_floor REAL DEFAULT 0.0, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    CREATE TABLE observations (
        id TEXT PRIMARY KEY, company_id TEXT DEFAULT '', prospect_id TEXT DEFAULT '',
        signal_code TEXT NOT NULL, collector TEXT DEFAULT '', value_num REAL,
        value_text TEXT DEFAULT '', confidence REAL DEFAULT 1.0, evidence_url TEXT DEFAULT '',
        observed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, run_id TEXT DEFAULT ''
    );
    """)
    conn.commit()
    return conn


def test_observation_rows_maps_ordo_payloads():
    rows = PIPE.observation_rows("c1", "245619807", DOSSIER, CONTACTS, WEB)
    by_code = {}
    for r in rows:
        by_code.setdefault(r["signal_code"], []).append(r)

    assert by_code["GE_ID_CODE"][0]["value_text"] == "245619807"
    assert all(r["evidence_url"] for r in rows)
    assert {r["value_text"] for r in by_code["GE_PHONE"]} == {"+995 422 22 24 00", "+995 555 12 34 56"}
    emails = {r["value_text"].lower() for r in by_code["GE_EMAIL"]}
    assert "sales.gonio@erapalace.ge" in emails
    assert by_code["GE_HEAD"][0]["value_text"] == "ამირან დარჩიძე"

    for code in ("NO_SCHEMA_MARKUP", "NO_ONLINE_BOOKING", "SITE_NO_ANALYTICS", "SITE_NO_HTTPS",
                 "SITE_NO_VIEWPORT", "SITE_NO_META_DESCRIPTION", "SITE_NO_PAYMENT",
                 "SITE_NO_CHAT", "SITE_SINGLE_LANGUAGE"):
        assert code in by_code, code
        assert by_code[code][0]["value_num"] == 1.0

    assert by_code["GE_TENDERS_TOTAL"][0]["value_num"] == 0.0
    assert by_code["GE_CMR_TOTAL"][0]["value_num"] == 84.0
    assert by_code["GE_PERMITS_TOTAL"][0]["value_num"] == 2.0
    assert by_code["GE_LIENS_TOTAL"][0]["value_num"] == 0.0
    assert by_code["GE_TENDERS_TOTAL"][0]["evidence_url"] == "https://tenders.procurement.gov.ge/"
    assert by_code["GE_CMR_TOTAL"][0]["evidence_url"] == "https://tenders.procurement.gov.ge/"


def test_observation_rows_skips_error_profile_and_unknown_gaps():
    web = {"error_code": "captcha_required", "gaps": ["no_analytics"]}
    rows = PIPE.observation_rows("c1", "245619807", {"company": {}}, {"contacts": []}, web)
    codes = {r["signal_code"] for r in rows}
    assert "SITE_NO_ANALYTICS" not in codes
    # an unknown gap word is ignored, never creates a signal code
    rows2 = PIPE.observation_rows("c1", "245619807", {"company": {}}, {}, {"gaps": ["no_such_gap"]})
    assert all(r["signal_code"] != "no_such_gap" for r in rows2)


def test_write_observations_is_idempotent(tmp_path):
    conn = make_db(tmp_path)
    PIPE.ensure_signal_codes(conn)
    status = conn.execute("SELECT status FROM signal_codes WHERE code = 'GE_TENDERS_TOTAL'").fetchone()[0]
    assert status == "confirmed"

    rows = PIPE.observation_rows("c1", "245619807", DOSSIER, CONTACTS, WEB)
    first = PIPE.write_observations(conn, rows, PIPE.ENRICH_COLLECTOR)
    assert first["added"] == len(rows)
    assert first["skipped"] == 0
    n_before = conn.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
    assert n_before == len(rows)

    second = PIPE.write_observations(conn, rows, PIPE.ENRICH_COLLECTOR)
    assert second == {"added": 0, "skipped": len(rows)}
    assert conn.execute("SELECT COUNT(*) FROM observations").fetchone()[0] == n_before

    # a changed fact (84 -> 85) is a new row, not an overwrite
    extra = [{"company_id": "c1", "signal_code": "GE_CMR_TOTAL", "value_num": 85.0,
              "value_text": "", "confidence": 1.0, "evidence_url": "https://tenders.procurement.gov.ge/"}]
    third = PIPE.write_observations(conn, extra, PIPE.ENRICH_COLLECTOR)
    assert third["added"] == 1
    assert conn.execute("SELECT COUNT(*) FROM observations WHERE signal_code = 'GE_CMR_TOTAL'").fetchone()[0] == 2


def test_sync_upserts_by_identity_key_without_duplicates(tmp_path):
    conn = make_db(tmp_path)
    index = {}
    item = {
        "name": "სასტუმრო ერა პალასი", "id_code": "245619807",
        "phones": ["+995 422 22 24 00"], "emails": ["info@erapalace.ge"],
        "website": "http://www.erapalace.ge", "city": "ბათუმი",
        "sources": [{"source_url": "https://br.geostat.ge/"}],
    }
    cid, created = PIPE.upsert_company(conn, item, "სასტუმრო", "ბათუმი")
    assert created is True
    PIPE.register_index(index, cid, item, "ბათუმი")
    assert PIPE.find_company(index, item) == cid

    # the same legal entity under another listing name and phone -> same row
    item2 = dict(item, name="Era Palace Hotel", phones=["+995 555 00 00 00"], website="")
    cid2, created2 = PIPE.upsert_company(conn, item2, "სასტუმრო", "ბათუმი")
    assert created2 is False
    assert cid2 == cid
    assert conn.execute("SELECT COUNT(*) FROM companies").fetchone()[0] == 1

    class FakeOrdo:
        def business_search(self, category, city, limit=25):
            return {"items": [item], "total_unique": 1}

    res = PIPE.sync_query(conn, FakeOrdo(), index, "სასტუმრო", "ბათუმი")
    assert res["new"] == 0
    assert res["merged"] == 1
    assert res["observations"] == 4          # GE_ID_CODE, GE_PHONE, GE_EMAIL, GE_ACTIVITY
    again = PIPE.sync_query(conn, FakeOrdo(), index, "სასტუმრო", "ბათუმი")
    assert again["new"] == 0 and again["merged"] == 1
    assert again["observations"] == 0 and again["observations_skipped"] == 4
    assert conn.execute("SELECT COUNT(*) FROM companies").fetchone()[0] == 1


class FakeGql:
    """Fake Twenty GraphQL transport: answers the queries the pipeline sends."""

    def __init__(self, companies=None, people=None):
        self.calls = []
        self.companies = list(companies or [])
        self.people = list(people or [])

    def __call__(self, query, variables=None):
        self.calls.append((query, variables or {}))
        if "companies(first" in query:
            return {"data": {"companies": {"pageInfo": {"hasNextPage": False},
                                           "edges": [{"node": n} for n in self.companies]}}}
        if "people(first" in query:
            return {"data": {"people": {"pageInfo": {"hasNextPage": False},
                                        "edges": [{"node": p} for p in self.people]}}}
        if "updateCompany" in query:
            node_id = variables["id"]
            for i, n in enumerate(self.companies):
                if n["id"] == node_id:
                    self.companies[i] = dict(n, **variables["data"])
            return {"data": {"updateCompany": {"id": node_id, "name": variables["data"]["name"]}}}
        if "createCompany" in query:
            node = dict(variables["data"], id="new-company-1")
            self.companies.append(node)
            return {"data": {"createCompany": {"id": "new-company-1", "name": node["name"]}}}
        if "updatePerson" in query:
            return {"data": {"updatePerson": {"id": variables["id"]}}}
        if "createPerson" in query:
            pid = "new-person-%d" % (len(self.people) + 1)
            self.people.append({"id": pid, "name": variables["data"].get("name"),
                                "emails": variables["data"].get("emails") or {},
                                "company": {"id": variables["data"].get("companyId")}})
            return {"data": {"createPerson": {"id": pid}}}
        raise AssertionError("unexpected Twenty query: " + query[:120])


def then_enrich_and_push(tmp_path):
    conn = make_db(tmp_path)
    conn.execute(
        "INSERT INTO companies (id, name, domain, website, phone, industry, location, source, "
        "source_url, external_id, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        ("c1", "შპს ერა პალასი", "erapalase.ge", "https://erapalase.ge", "", "სასტუმრო",
         "ბათუმი", "discover:georgia_registry", "https://br.geostat.ge/", "geostat:245619807",
         "2026-12-16", "2026-12-16"))
    conn.execute(
        "INSERT INTO observations (id, company_id, signal_code, collector, value_text, evidence_url) "
        "VALUES (?,?,?,?,?,?)",
        ("o1", "c1", "GE_ID_CODE", "discover", "245619807", "https://br.geostat.ge/"))
    conn.commit()
    return conn


class FakeOrdo:
    def business_dossier(self, id_code="", probe_website=True, **kw):
        return DOSSIER

    def business_contacts(self, id_code="", probe_website=True, **kw):
        return CONTACTS

    def business_web_profile(self, website="", refresh=False, **kw):
        return WEB


def test_enrich_writes_observations_and_is_idempotent(tmp_path):
    conn = then_enrich_and_push(tmp_path)
    lines = []
    res = PIPE.enrich_company(conn, FakeOrdo(), id_code="245619807", out=lines.append)
    assert res["company_id"] == "c1"
    assert res["observations_added"] > 0
    assert res["crm"] is None
    assert "dry-run" in "\n".join(lines)

    n_after_first = conn.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
    again = PIPE.enrich_company(conn, FakeOrdo(), id_code="245619807", out=lines.append)
    assert again["observations_added"] == 0
    assert conn.execute("SELECT COUNT(*) FROM observations").fetchone()[0] == n_after_first
    # clean up the variable name typo-safety: n_after_first must exist
    assert n_after_first >= res["observations_added"]


def test_push_crm_upserts_company_and_people_idempotently(tmp_path):
    conn = then_enrich_and_push(tmp_path)
    g = FakeGql(
        companies=[{"id": "comp-1", "name": "ერა პალას გონიო",
                    "domainName": {"primaryLinkUrl": "http://www.erapalace.ge"},
                    "leadPhone": "", "leadSource": "", "leadIndustry": "",
                    "address": {"addressCity": ""}}],
        people=[{"id": "p-1", "name": {"firstName": "ნინო", "lastName": "ბერიძე"},
                 "emails": {"primaryEmail": "nino@erapalace.ge"}, "company": {"id": "comp-1"}}],
    )
    res = PIPE.enrich_company(conn, FakeOrdo(), id_code="245619807", push_crm=True, gql=g, out=lambda *_: None)
    crm = res["crm"]
    assert crm["company_id"] == "comp-1"
    assert crm["company_action"] == "updated"
    assert crm["readback"]["id"] == "comp-1"

    mutations = [(q, v) for q, v in g.calls if "mutation" in q]
    assert any("updateCompany" in q for q, _ in mutations)
    assert not any("createCompany" in q for q, _ in mutations)
    payload = next(v for q, v in mutations if "updateCompany" in q)["data"]
    assert payload["name"] == "შპს ერა პალასი"
    assert payload["leadPhone"]
    assert payload["leadSource"] == "discover:georgia_registry"
    assert payload["leadIndustry"] == "სასტუმრო"
    assert payload["address"]["addressCity"] == "ბათუმი"
    assert payload["domainName"]["primaryLinkUrl"].startswith("http")
    assert any(p["id"] == "p-1" and p["action"] == "updated" for p in crm["people"])
    assert any(p["action"] == "created" for p in crm["people"])

    # second run: every write is an update, nothing new is created
    g.calls = []
    res2 = PIPE.enrich_company(conn, FakeOrdo(), id_code="245619807", push_crm=True, gql=g, out=lambda *_: None)
    mutations2 = [q for q, _ in g.calls if "mutation" in q]
    assert not any("createCompany" in q or "createPerson" in q for q in mutations2)
    assert any("updateCompany" in q for q in mutations2)
    assert all(p["action"] == "updated" for p in res2["crm"]["people"])
