"""Company identity: one company, one row, whichever source found it.

Sources overlap. The statistical register knows the legal entity, madloba knows
the phone, OSM knows the website, compania knows the founder — and the same
hotel arrives from all four under four different names. Storing it four times
looks like four times the market and turns into four e-mails to one owner.

The fix is not a fuzzy score at report time; it is a key at write time. Every
candidate gets the identity keys it can prove, in priority order, and a new row
is only created when *none* of them is already claimed:

    id       the 9-digit identification code            (strongest: legal entity)
    phone    the last 9 digits of a business phone      (how Georgia is reached)
    domain   the normalised website                     (a site, not a page)
    name     normalised name + city                     (weakest, guarded)

A key maps to exactly one company (`identity_keys.key` is the primary key), so
two sources cannot both claim it: the second one joins the first.

Name keys are guarded on purpose. "სასტუმრო" or "ბათუმი" would collapse half the
city into one row, so a name key needs a distinctive token, a length floor and a
city — and it is always tried last.
"""

from __future__ import annotations

import re

LEGAL_PREFIX = re.compile(
    r"^(შპს|სს|ი/მ|ინდივიდუალური მეწარმე|ა\(ა\)იპ|კოოპერატივი|ltd\.?|llc\.?|jsc\.?)\s*",
    re.IGNORECASE)
NOISE = re.compile(r"[^\w\s]", re.UNICODE)
SPACES = re.compile(r"\s+")

# A name made only of these says nothing about which business it is.
GENERIC = {
    "სასტუმრო", "რესტორანი", "კაფე", "ბარი", "სალონი", "სილამაზის", "კლინიკა",
    "სტომატოლოგია", "აფთიაქი", "მაღაზია", "სუპერმარკეტი", "მშენებლობა", "ავტო",
    "ქირაობა", "გაქირავება", "სააგენტო", "ტურისტული", "ცენტრი", "კომპანია",
    "ჯგუფი", "ბათუმი", "ქობულეთი", "თბილისი", "აჭარა", "საქართველო",
    "hotel", "restaurant", "cafe", "bar", "shop", "clinic", "pharmacy",
    "group", "company", "center", "centre", "service", "services",
}

KEY_ORDER = ("id", "phone", "domain", "name")

# A social page is not a website: two businesses can list the same host, and a
# page's identity is the page, not the platform. Not a domain key.
SOCIAL_HOSTS = ("facebook.com", "fb.com", "instagram.com", "tiktok.com",
                "t.me", "wa.me", "linktr.ee", "youtube.com")


def norm_phone(value: str) -> str:
    digits = re.sub(r"\D", "", value or "")
    return digits[-9:] if len(digits) >= 9 else ""


def norm_name(value: str) -> str:
    text = NOISE.sub(" ", (value or "").lower())
    text = LEGAL_PREFIX.sub("", text).strip()
    return SPACES.sub(" ", text).strip()


def distinctive_name(value: str) -> str:
    """The part of the name that identifies a business, not a place or sector."""
    tokens = [t for t in norm_name(value).split() if t not in GENERIC and len(t) >= 3]
    text = " ".join(tokens)
    if len(text) < 6:                       # too short to be an identity
        return ""
    return text


def keys_for(*, id_code: str = "", phone: str = "", domain: str = "",
             name: str = "", city: str = "") -> dict[str, str]:
    """Every identity key this row can prove: {kind: key}."""
    keys: dict[str, str] = {}
    code = re.sub(r"\D", "", id_code or "")
    if len(code) == 9:
        keys["id"] = f"id:{code}"
    ph = norm_phone(phone)
    if ph:
        keys["phone"] = f"phone:{ph}"
    dom = (domain or "").strip().lower()
    for prefix in ("https://", "http://", "www."):
        if dom.startswith(prefix):
            dom = dom[len(prefix):]
    dom = dom.split("/", 1)[0]          # a page is not a site
    if any(dom == h or dom.endswith("." + h) for h in SOCIAL_HOSTS):
        dom = ""                        # a social page identifies a page, not a company
    if dom and "." in dom:
        keys["domain"] = f"domain:{dom}"
    nm = distinctive_name(name)
    if nm:
        keys["name"] = f"name:{nm}|{(city or '').strip().lower()}"
    return keys


def ordered(keys: dict[str, str]) -> list[tuple[str, str]]:
    """Keys for lookup, strongest first."""
    return [(kind, keys[kind]) for kind in KEY_ORDER if kind in keys]
