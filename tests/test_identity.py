"""Identity keys: one company, one row, whichever source found it.

The duplicate question is the one that decides whether the database is a sales
asset or a liability: four sources describe the same hotel under four names, and
storing it four times turns into four e-mails to one owner. These tests pin the
key hierarchy — id code, then phone, then domain, then a guarded name — and the
guard that keeps "სასტუმრო" from collapsing a city into one row.
"""

from harvey.identity import keys_for, norm_name, norm_phone, ordered


def test_id_code_is_a_key_only_when_it_is_nine_digits():
    assert keys_for(id_code="445547980")["id"] == "id:445547980"
    # An 11-digit personal number is a person, not the company's key.
    assert "id" not in keys_for(id_code="61001012567")
    assert "id" not in keys_for(id_code="")


def test_phone_keys_on_the_last_nine_digits():
    a = keys_for(phone="+995 555 12 34 56")
    b = keys_for(phone="555123456")
    c = keys_for(phone="0 555 12 34 56")
    assert a["phone"] == b["phone"] == c["phone"] == "phone:555123456"


def test_domain_key_is_normalised():
    assert keys_for(domain="WWW.Hotel-Chao.GE")["domain"] == "domain:hotel-chao.ge"
    assert "domain" not in keys_for(domain="facebook.com/page")  # handled upstream


def test_name_key_needs_a_distinctive_token_and_a_city():
    keys = keys_for(name="შპს მიმინო ავტო გაქირავება", city="ბათუმი")
    assert keys["name"] == "name:მიმინო|ბათუმი"

    # A name that is only a sector or a place proves nothing.
    assert "name" not in keys_for(name="სასტუმრო", city="ბათუმი")
    assert "name" not in keys_for(name="შპს ბათუმი", city="ბათუმი")


def test_ordered_returns_strongest_first():
    keys = keys_for(id_code="445547980", phone="+995555123456",
                    domain="hotel.ge", name="Hotel Chao", city="ბათუმი")
    assert [kind for kind, _ in ordered(keys)] == ["id", "phone", "domain"]
    # A name key appears when the name is distinctive — last, never first.
    keys = keys_for(id_code="445547980", name="მიმინო ავტო", city="ბათუმი")
    assert [kind for kind, _ in ordered(keys)] == ["id", "name"]


def test_normalisers():
    assert norm_name("შპს  „მიმინო“  ავტო") == "მიმინო ავტო"
    assert norm_phone("(422) 27-41-39") == "422274139"
    assert norm_phone("123") == ""


def test_two_sources_describing_the_same_hotel_share_a_key():
    """The actual case: the register and a directory describe one hotel.

    Different *keys* on each row — that is expected, because each source can
    prove something different. What must not happen is the same proof landing in
    two rows: the phone from the directory and the phone from OSM normalise to
    the same key, so whichever source writes second joins the first.
    """
    directory = keys_for(phone="+995 577 00 00 27", name="მეტრო სქაი თაუერი", city="ბათუმი")
    osm = keys_for(phone="0 577 00 00 27", name="Metro Sky Tower", city="ბათუმი")
    assert directory["phone"] == osm["phone"] == "phone:577000027"

    # The legal entity's id code is its own proof and never collides.
    register = keys_for(id_code="405104747", name="შპს მეტრო სქაი თაუერი", city="ბათუმი")
    assert register["id"] == "id:405104747"

    # And the domain form of the same site is one key, however it is written.
    a = keys_for(domain="https://www.metrosky.ge/rooms")
    b = keys_for(domain="metrosky.ge")
    assert a["domain"] == b["domain"] == "domain:metrosky.ge"
