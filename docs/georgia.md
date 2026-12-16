# Georgia — the register is the prospecting database

Harvey's shipped providers are American or global. In Georgia they are close to
useless: OSM maps premises only, DataForSEO and Serper are paid and thin, and
none of them know a company's identification code, its legal form, its
declared size, or who its director is.

The state already publishes all of that. This fork reads it.

## What was added

| Piece | Where | What it does |
|---|---|---|
| `GeorgiaRegistry` discovery provider | `harvey/collectors/georgia.py` | Enumerates active businesses by NACE activity + region from the Geostat statistical register (open JSON API, no key, ~50 req/min) |
| `GeorgiaOSM` discovery provider | `harvey/collectors/georgia_osm.py` | OSM objects by Georgian tag inside a city bounding box — the mirror image of the register: fewer businesses, but many with a website to audit |
| Service fit | `harvey/services.py` | Maps the evidence to which of SiTech's services to sell (site, SEO, booking, payments, chatbot, SaaS, UI/UX, automation), with the price band and a quotable line |
| Ten registry signals | `harvey/signals.py` | `GE_ID_CODE`, `GE_LEGAL_FORM`, `GE_SIZE`, `GE_ACTIVITY`, `GE_REGISTERED`, `GE_NEW_REGISTRATION`, `GE_HEAD`, `GE_PHONE`, `GE_EMAIL`, `GE_WEB_MISSING`, `GE_SOCIAL_ONLY` |
| Georgian ICP preset | `harvey.local.yaml` (gitignored) | Batumi/Kobuleti — 14 sectors, any service |
| Georgian outreach playbook | `skills/georgian_outreach.md` | Subject lines, tone, banned phrases, follow-up cadence, channel choice |
| Georgian opt-out recognition | `harvey/config.py`, `harvey/agents/handler.py` | The footer can ask for «ნუ მწერთ», and a Georgian reply saying it stops Harvey |
| End-to-end diagnostics | `scripts/ge_check_registry.py`, `scripts/ge_report.py` | Prove the live API path and the service distribution in one command |

## Why the register beats a listings database here

A Google Business Profile tells you a business exists and has a phone. The
register tells you:

- **the legal entity** — შპს or an individual entrepreneur, which predicts both
  budget and who signs;
- **the identification code** — the identifier that survives a rename, and the
  key into every other Georgian register;
- **the director's name as the state records it** — not scraped from a team
  page, not guessed from a pattern;
- **the declared size band** — მცირე / საშუალო / მსხვილი;
- **the registration date** — a two-month-old entity is assembling its whole
  stack right now;
- **the NACE activity** — the register's own words for what they do, usable in
  the first line of an email.

Measured on the live API (2026-11, `scripts/ge_check_registry.py`):

```
სასტუმრო / ბათუმი  → 467 active entities (NACE 55.10, region 15)
                     50 read: 3 with a site in the register, 47 without
ქობულეთი           → present, same shape
```

## Honesty rules this provider follows

1. **`GE_WEB_MISSING` is not `NO_WEBSITE`.** An empty `web` field means the
   business never told the state, not that no site exists. It is recorded at
   0.6 confidence and the free profile stage confirms it before it appears in
   an email. Selling a website to someone who has one is the most expensive
   mistake this pipeline can make.
2. **An unmapped industry word is an error, not an empty result.** `nace_for()`
   raises. A silent zero-row run is indistinguishable from an empty market.
3. **The region filter is not the city filter.** Adjara (region 15) spans
   Batumi, Kobuleti and Keda, so the legal address is filtered too.
4. **Personal data.** A head's name is a person's data. It is used for a
   legitimate business contact only, never profiled, never shared. The
   register is statistical, not the legal register: only a NAPR extract has
   legal force, and the source must be cited (საქსტატი).

## Two sources, one database

| | `georgia_registry` | `georgia_osm` |
|---|---|---|
| Knows | every legal entity, id code, director, size, registration date | businesses with a website tag, phone, address |
| Blind to | websites (sparse `web` field) | many legal entities, most small ones |
| Offer it makes possible | a site, a landing, a booking flow | SEO, redesign, chatbot, payments — because there is a site to audit |

Neither is enough alone. A pipeline fed only by the register sells websites to
everyone (measured: 93 of 94 leads came out as "business_site"). A pipeline fed
only by OSM skips the majority of the market. Run both:

```bash
harvey discover --provider georgia_registry --city ბათუმი --limit 50
harvey discover --provider georgia_osm      --city ბათუმი --limit 30
harvey profile        # free: reads the sites, records SITE_PAGE_COUNT, BLOG_STALE, NO_SCHEMA_MARKUP, SERP_RANK evidence
harvey export         # now each row carries its service + price band
```

Then `harvey/services.py` decides the offer per company from the evidence — and
says nothing when there is no evidence, which is why `harvey profile` has to
run before the outbox is worth reading.

## How this relates to `ordo-mcp`

`sitechfromgeorgia/ordo-mcp` is the MCP server the legal lane uses. It
reverse-engineered these Georgian sources and exposes them as 78 tools. This
fork does **not** import it — a sales tool that cannot start because a sibling
checkout moved is a bad tool — but it is the reference for the contract, and
the source for everything not yet wired here.

Wired today: Geostat register (discovery).
Not yet wired, and the reason each one is interesting:

| ordo-mcp tool | Signal it could become | Why it sells |
|---|---|---|
| `registry_liens`, `registry_movable_pledges` | `GE_PLEDGE_RECENT` | They just pledged an asset or took secured credit — an investment cycle, money is moving |
| `tax_dispute_search`, `rs_dispute_search` | `GE_TAX_DISPUTE` | An active dispute means a specific, urgent need (accounting, legal, documents) |
| `registry_procurement_list` | `GE_BLACKLISTED` | Disqualified from public tenders — and a hard disqualifier for outreach |
| `court_search_decisions` | `GE_LITIGATION` | A company in litigation is buying professional services |
| `companyinfo_company` | `GE_FINANCIALS`, `GE_SANCTIONS` | Declared revenue says whether 1,500 GEL is a decision or a purchase order |
| `registry_company_search` | `GE_STATUS` | NAPR status and liquidation applications — the legal register, not the statistical one |

Each one needs the same three things: a collector, a catalog entry, and a test
that pins the mapping. That is the roadmap, in that order.

## Running it

```bash
python3 -m venv .venv && source .venv/bin/activate && pip install -e ".[dev]"

# Confirm the live register path before touching config
python scripts/ge_check_registry.py --city ბათუმი --industry სასტუმრო --limit 50

# Configure the product and ICP (gitignored), then seed the signal catalog
cp harvey.yaml harvey.local.yaml     # if you do not have one yet
harvey signals --confirm free        # nothing is collected until you confirm it
harvey discover --providers          # the menu now includes Georgia, at $0.00
harvey discover                      # NACE + region, city-filtered
harvey status
```

Sending stays off (`channels.email.enabled: false`) until a dedicated sending
domain is warmed: cold volume from the company's primary mailbox damages the
domain clients answer on.

## Tests

```bash
pytest tests/test_georgia_registry.py tests/test_georgian_opt_out.py -q
```

Offline by design. `scripts/ge_check_registry.py` is the live check — a suite
that needs the Georgian state register up to pass fails for the wrong reason.

## The ordo-mcp business pipeline (`scripts/ge_ordo_pipeline.py`)

`ordo-mcp` answers one company from 23 Georgian registers and directories
(dossier, contacts, website profile, procurement, permits, liens) in one call.
`scripts/ge_ordo_pipeline.py` is the repeatable bridge from those answers into
`harvey.db` and Twenty CRM (`crm.sitech.ge`), built on the identity keys from
`harvey/identity.py`. The draft `scripts/ge_ordo_sync.py` proved the search
path; this file is the pipeline (the draft stays for reference).

```bash
# dossier + contacts + web profile -> observations (idempotent)
python3 scripts/ge_ordo_pipeline.py enrich --id-code 245619807

# same + upsert the company and its named contacts into crm.sitech.ge
python3 scripts/ge_ordo_pipeline.py enrich --id-code 245619807 --push-crm

# business_search -> companies + observations, identity-key upsert
python3 scripts/ge_ordo_pipeline.py sync --category სასტუმრო --city ბათუმი

# the whole sweep: 14 categories x 2 cities (30 per query)
python3 scripts/ge_ordo_pipeline.py sync --all
```

The script re-execs itself under ordo-mcp's venv (`/root/.hermes/mcp/ordo-mcp/.venv`)
when `mcp_server` is not importable in the current interpreter, and drops a
foreign `PYTHONPATH` (Hermes's mcp 2.x shadows ordo's mcp 1.27). Any Python
from the repo works: `python3 scripts/ge_ordo_pipeline.py …`.

### What is written

| Command | Table | Collector | Idempotency |
|---|---|---|---|
| `enrich` | `observations` | `ordo:enrich` | fact tuple `(signal_code, value_text, value_num)` per company + collector |
| `sync` | `companies`, `observations` | `ordo:sync` | identity keys (`id:`, `phone:`, `domain:`, `name:`) + same fact tuple |

`enrich` writes: `GE_ID_CODE`, `GE_PHONE`, `GE_EMAIL`, `GE_HEAD` (the register
director), the website-profile gaps and the counts `GE_TENDERS_TOTAL`,
`GE_CMR_TOTAL`, `GE_PERMITS_TOTAL`, `GE_LIENS_TOTAL`. Every observation carries
an `evidence_url` (the source that proved the fact).

Website gaps become signal codes via `GAP_TO_SIGNAL`; `NO_SCHEMA_MARKUP` and
`NO_ONLINE_BOOKING` are the two pre-existing codes, so `harvey/services.py`
reads them without a change. Twelve new codes are registered in `signal_codes`
(`status='confirmed'`, `collector='ordo'`, INSERT … ON CONFLICT DO NOTHING) on
first write and listed in `harvey/signals.py`: `SITE_NO_HTTPS`,
`SITE_NO_VIEWPORT`, `SITE_NO_META_DESCRIPTION`, `SITE_NO_PAYMENT`,
`SITE_NO_CHAT`, `SITE_NO_ANALYTICS`, `SITE_SINGLE_LANGUAGE`,
`SITE_ROBOTS_DISALLOWED`, `GE_TENDERS_TOTAL`, `GE_CMR_TOTAL`,
`GE_PERMITS_TOTAL`, `GE_LIENS_TOTAL`.

The website profile is called once with the best website among the dossier
company, the contacts payload and the harvey row (social pages are never a
website); dossier and contacts are called with `probe_website=False` so the
3–10 s website read happens once.

### Twenty CRM upsert (`--push-crm`)

Dry-run by default: without `--push-crm` nothing in the CRM is called. The
token is read from `/root/.config/sitech-vault/twenty-api-key-hermes-sales.txt`
(override with `TWENTY_TOKEN_FILE`); the pipeline never prints it and talks to
`https://crm.sitech.ge/graphql` through `curl` from a script file.

| Twenty object | Field | Source |
|---|---|---|
| Company | `name` | harvey company name |
| Company | `domainName.primaryLinkUrl` / `primaryLinkLabel` | dossier website (normalised host) |
| Company | `address.addressCity` | harvey location |
| Company | `leadPhone` (custom TEXT) | harvey phone or first contact phone |
| Company | `leadSource` (custom TEXT) | harvey `source` |
| Company | `leadIndustry` (custom TEXT) | harvey `industry` |
| Person | `name`, `jobTitle` | director (first contact of type director, else dossier director) and `contact_person` rows |
| Person | `emails.primaryEmail`, `phones.primaryPhoneNumber` | contact person email/phone |
| Person | `companyId` | upserted company id |

The standard Twenty Company object has no phone / source / industry fields; the
three custom TEXT fields `leadPhone`, `leadSource`, `leadIndustry` exist on
the Company object since 2026-12-16 (created through the metadata API
`createOneField`). If the workspace ever drops them the payload still carries
name / domain / city and the output says which fields were not writable.

Idempotency: companies match on normalised domain then exact name (update, not
create); persons match on primary email, else `firstName`+`lastName`+company.
`createPerson` is unique on email in Twenty, which is why the lookup comes
first. `enrich --push-crm` prints the record ids and a read-back query result
(id, name, leadPhone, leadIndustry, leadSource).

### Live evidence (2026-12-16, ბათუმი)

- `enrich --id-code 245619807` (შპს ერა პალასი): 22 new observations, 22 facts;
  second run 0 new / 22 already present, row count unchanged.
- `sync --category სასტუმრო --city ბათუმი`: returned 30 · unique 191 · new 0 ·
  merged 30 · observations 85; second run observations 0 (idempotent).
- `enrich --id-code 245619807 --push-crm`: company `954e5bb2-3fc9-4cc0-8525-3e83d597639e`
  created, person ამირან დარჩიძე `07a40a22-…` created; second run both
  "updated"; read-back shows leadPhone / leadIndustry / leadSource.

### Tests

```bash
pytest tests/test_ordo_pipeline.py -q
```

Offline by design: synthetic dossier / contacts / web-profile dicts and a fake
Twenty transport; the suite covers the observation mapping, idempotency of the
observation store, identity-key sync upsert, dry-run default and the CRM
upsert (existing company and person -> update, no create on re-run).
