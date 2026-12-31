import dataclasses
import unicodedata
from dataclasses import replace

import pytest

from contacts_core import (
    NUMBER_KEY,
    SEARCH_LIMIT,
    WRITE_TOOLS,
    Contact,
    Link,
    Value,
    WriteRequest,
    check_link,
    check_write,
    classify_find,
    clean_text,
    decide_identity,
    is_number,
    likely_duplicates,
    link_for,
    needs_scan,
    new_number,
    prompt_text,
    same_name,
)

DANA = Contact("people/c1", "Dana Example", numbers=("C-7K3QF9XM",))
LINK = Link("people/c1", "C-7K3QF9XM", "Dana Example")
OTHER = Contact("people/c2", "Dana Example", numbers=("C-7K3QF9XM",))
BARE = Contact("people/c1", "Dana Example")
RENAMED = replace(DANA, display_name="Dana Renamed")
UNSURE = replace(LINK, customer_number="")


def _contacts(names):
    return [Contact(f"people/c{i}", name) for i, name in enumerate(names)]


def test_shared_names_have_the_agreed_values():
    assert WRITE_TOOLS == ("contact_add", "contact_number", "contact_label")
    assert NUMBER_KEY == "Customer number"
    assert SEARCH_LIMIT == 30


@pytest.mark.parametrize("value", [Value("x"), DANA, LINK, WriteRequest("contact_add", "Dana Example")])
def test_records_are_frozen(value):
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(value, dataclasses.fields(value)[0].name, "changed")


def test_new_numbers_are_well_formed():
    numbers = [new_number() for _ in range(1000)]
    assert all(is_number(n) for n in numbers)
    assert not set("".join(n[2:] for n in numbers)) & set("01IO")


@pytest.mark.parametrize("bad", ["", "C-7K3QF9X", "C-7K3QF9XMM", "c-7K3QF9XM", "C-7k3qf9xm", "C-7K3QF9XM\n",
                                 " C-7K3QF9XM", None, 7])
def test_is_number_refuses(bad):
    assert is_number(bad) is False


def test_clean_text_drops_hidden_characters_and_cuts():
    assert clean_text("Da\x1bna\u202e\u200b\n\u2028\u2029 Example") == "Dana Example"
    assert clean_text("x" * 300) == "x" * 200
    assert clean_text("abcdef", limit=3) == "abc"
    assert clean_text(None) == ""
    assert clean_text(5) == ""


@pytest.mark.parametrize("a,b,same", [
    ("Dana Example", "example, DANA", True),
    ("Dána O'Example", "dana oexample", True),
    ("Dana O\u2019Example", "Dana OExample", True),
    ("Dana Example", "Dana", False),
    ("-", "-", False),
    ("\U0001f642", "\U0001f642", False),
    ("", "", False),
])
def test_same_name(a, b, same):
    assert same_name(a, b) is same


RAM = "\u0930\u093e\u092e"  # Devanagari: ra, vowel sign aa, ma
MIRA = "\u092e\u0940\u0930\u093e"
RAMA = "\u0930\u092e\u093e"


@pytest.mark.parametrize("a,b", [(RAM, MIRA), (RAM, RAMA)])
def test_vowel_signs_keep_different_names_apart(a, b):
    assert same_name(a, b) is False
    for query, name in ((a, b), (b, a)):
        assert classify_find(query, [Contact("people/c1", name)])[:2] == ("none", [])


@pytest.mark.parametrize("name", [RAM, MIRA, RAMA])
def test_a_name_with_vowel_signs_matches_itself(name):
    assert same_name(name, name) is True
    assert classify_find(name, [Contact("people/c1", name)])[0] == "one"


@pytest.mark.parametrize("name", ["\u093e", "\U0001f642\ufe0f", "-\u0903"])
def test_marks_alone_are_not_a_name(name):
    assert same_name(name, name) is False
    with pytest.raises(ValueError):
        check_write("contact_add", {"name": name})


# Each pair differs only by a mark that changes the name.
MARKED_PAIRS = [
    ("\u0915\u0930\u094d\u092e", "\u0915\u0930\u092e"),  # Devanagari virama
    ("\u0e01\u0e38", "\u0e01\u0e39"),  # Thai vowels
    ("\u0e21\u0e48\u0e32", "\u0e21\u0e49\u0e32"),  # Thai tone marks
    ("\u304b", "\u304c"),  # Japanese voicing mark
]


@pytest.mark.parametrize("a,b", MARKED_PAIRS)
def test_a_mark_that_changes_a_name_keeps_names_apart(a, b):
    assert same_name(a, b) is False
    for query, name in ((a, b), (b, a)):
        assert classify_find(query, [Contact("people/c1", name)])[:2] == ("none", [])


@pytest.mark.parametrize("name", [name for pair in MARKED_PAIRS for name in pair])
def test_a_marked_name_matches_itself_in_either_form(name):
    forms = [unicodedata.normalize(form, name) for form in ("NFC", "NFD")]
    for query in forms:
        for stored in forms:
            assert same_name(query, stored) is True
            assert classify_find(query, [Contact("people/c1", stored)])[0] == "one"


@pytest.mark.parametrize("query,names,status", [
    ("Dana", ["Dana Example"], "one"),
    ("dána o'example", ["Dana OExample"], "one"),
    ("Dan", ["Dana Example"], "close"),
    ("Dana", ["Dana Example", "Dana Sample"], "several"),
    ("Dana", ["Dana Example", "Danann Sample"], "one"),
    ("Dana", [], "none"),
])
def test_find_status(query, names, status):
    assert classify_find(query, _contacts(names))[0] == status


def test_find_returns_the_whole_word_matches():
    found = _contacts(["Danann Sample", "Dana Example", "Lee Sample"])
    assert classify_find("Dana", found) == ("one", [found[1]], False)


def test_close_returns_the_partial_matches():
    found = _contacts(["Danann Sample", "Lee Sample"])
    assert classify_find("Dan", found) == ("close", [found[0]], False)


def test_a_nickname_matches_on_its_own():
    contact = Contact("people/c1", "Dana Example", nicknames=("Dee Dee", "Sunny"))
    assert classify_find("sunny", [contact])[0] == "one"
    # The words of a query must all come from the same name.
    assert classify_find("Sunny Example", [contact])[0] == "none"


def test_thirty_results_are_never_one():
    found = [Contact(f"people/c{i}", "Dana Example" if i == 0 else f"Danab{i} Sample") for i in range(30)]
    status, _, more = classify_find("Dana", found)
    assert (status, more) == ("several", True)


def test_thirty_results_with_no_name_match_say_there_may_be_more():
    found = _contacts(["Lee Sample"] * 30)
    assert classify_find("Dana", found) == ("none", [], True)


def test_a_company_or_phone_match_is_dropped():
    assert classify_find("Acme", [Contact("people/c1", "Dana Example", company="Acme")])[0] == "none"
    phoned = Contact("people/c1", "Dana Example", phones=(Value("555 010 0101"),))
    assert classify_find("555", [phoned])[0] == "none"


@pytest.mark.parametrize("name", ["-", "\U0001f642"])
def test_a_name_with_no_letter_or_digit_finds_nothing(name):
    assert classify_find(name, [Contact("people/c1", name)])[0] == "none"


def test_likely_duplicates():
    named = Contact("people/c1", "Example, Dana")
    phoned = Contact("people/c2", "Lee Sample", phones=(Value("+1 (555) 010-0101"),))
    mailed = Contact("people/c3", "Kit Sample", emails=(Value("Dana@Example.com"),))
    other = Contact("people/c4", "Ash Sample", phones=(Value("555 010 0199"),), emails=(Value("ash@example.com"),))
    request = WriteRequest("contact_add", "Dana Example", phone="555.010.0101", email="dana@example.com")
    assert likely_duplicates(request, [named, phoned, mailed, other]) == [named, phoned, mailed]


def test_short_phones_and_empty_values_are_not_duplicates():
    contact = Contact("people/c1", "Lee Sample", phones=(Value("010101"), Value("")), emails=(Value(""),))
    assert likely_duplicates(WriteRequest("contact_add", "Dana Example", phone="010101"), [contact]) == []
    assert likely_duplicates(WriteRequest("contact_add", "Dana Example"), [contact]) == []


def test_check_link_accepts_a_link_and_an_empty_number():
    arguments = {"contact_id": "people/c1", "customer_number": "C-7K3QF9XM", "display_name": "Dana Example"}
    assert check_link(arguments) == LINK
    assert check_link({**arguments, "customer_number": ""}) == UNSURE


@pytest.mark.parametrize("change", [
    {"customer_number": "C-123"}, {"customer_number": "C-7K3QF9XM\n"}, {"customer_number": None},
    {"contact_id": ""}, {"contact_id": 1}, {"contact_id": "x" * 201}, {"display_name": ""},
    {"display_name": "Dana\nExample"}, {"display_name": "x" * 201}, {"extra": "zzsecret"},
])
def test_check_link_refuses(change):
    arguments = {"contact_id": "people/c1", "customer_number": "C-7K3QF9XM", "display_name": "Dana Example"}
    with pytest.raises(ValueError) as err:
        check_link({**arguments, **change})
    assert "zzsecret" not in str(err.value) and "Dana" not in str(err.value)


@pytest.mark.parametrize("arguments", [None, [], "Dana", {}, {"contact_id": "people/c1", "display_name": "Dana"}])
def test_check_link_refuses_a_wrong_shape(arguments):
    with pytest.raises(ValueError):
        check_link(arguments)


def test_check_write_returns_the_request():
    assert check_write("contact_add", {"name": "Dana Example"}) == WriteRequest("contact_add", "Dana Example")
    given = {"contact_id": "people/c1", "name": "Dana Example", "customer_number": "C-7K3QF9XM"}
    assert check_write("contact_number", given) == WriteRequest(
        "contact_number", "Dana Example", contact_id="people/c1", number="C-7K3QF9XM")
    given = {"contact_id": "people/c1", "name": "Dana Example", "label": "Customer"}
    assert check_write("contact_label", given) == WriteRequest(
        "contact_label", "Dana Example", contact_id="people/c1", label="Customer")


@pytest.mark.parametrize("bad", ["Dana\nAllow", "Dana\u202eelpmaxE", "Dana\u200b", "\x1b[2J", "x" * 201,
                                 "Dana\u2028Allow", "Dana\u2029Allow", "Dana" + " " * 40 + "x",
                                 "Dana\u3000\u3000\u3000x", "Dana\u00a0 \u2003x"])
def test_a_write_refuses_hidden_text(bad):
    with pytest.raises(ValueError) as err:
        check_write("contact_add", {"name": bad})
    assert bad not in str(err.value)


BLANK_LETTERS = ["\u115f", "\u1160", "\u2800", "\u3164", "\uffa0"]


@pytest.mark.parametrize("blank", BLANK_LETTERS)
@pytest.mark.parametrize("tool,key", [
    ("contact_add", "name"), ("contact_add", "phone"), ("contact_add", "email"), ("contact_add", "address"),
    ("contact_add", "label"), ("contact_number", "contact_id"), ("contact_number", "customer_number"),
    ("contact_label", "name"), ("contact_label", "label"), ("contact_label", "contact_id"),
])
def test_a_write_refuses_letters_that_show_as_blank(tool, key, blank):
    arguments = {"name": "Dana Example"}
    if tool != "contact_add":
        arguments["contact_id"] = "people/c1"
    if tool == "contact_label":
        arguments["label"] = "Customer"
    arguments[key] = f"Dana{blank}x"
    with pytest.raises(ValueError, match="hidden character"):
        check_write(tool, arguments)


@pytest.mark.parametrize("blank", BLANK_LETTERS)
def test_clean_text_drops_letters_that_show_as_blank(blank):
    assert clean_text(f"Dana{blank} Example") == "Dana Example"


@pytest.mark.parametrize("key,limit", [("phone", 40), ("email", 254), ("address", 300), ("label", 60)])
def test_each_value_has_a_limit(key, limit):
    check_write("contact_add", {"name": "Dana Example", key: "x" * limit})
    with pytest.raises(ValueError):
        check_write("contact_add", {"name": "Dana Example", key: "x" * (limit + 1)})


@pytest.mark.parametrize("tool,arguments", [
    ("contact_delete", {"name": "Dana Example"}),
    ("contact_add", None),
    ("contact_add", {}),
    ("contact_add", {"name": ""}),
    ("contact_add", {"name": "-"}),
    ("contact_add", {"name": "\U0001f642"}),
    ("contact_add", {"name": 5}),
    ("contact_add", {"name": "Dana Example", "phone": None}),
    ("contact_add", {"name": "Dana Example", "allow_duplicate": "yes"}),
    ("contact_add", {"name": "Dana Example", "contact_id": "people/c1"}),
    ("contact_add", {"name": "Dana Example", "zzsecret": "x"}),
    ("contact_number", {"name": "Dana Example"}),
    ("contact_number", {"contact_id": "people/c1"}),
    ("contact_number", {"contact_id": "people/c1", "name": "Dana Example", "customer_number": "C-1"}),
    ("contact_number", {"contact_id": "people/c1", "name": "Dana Example", "customer_number": ""}),
    ("contact_number", {"contact_id": "x" * 201, "name": "Dana Example"}),
    ("contact_label", {"contact_id": "people/c1", "name": "Dana Example"}),
    ("contact_label", {"contact_id": "people/c1", "name": "Dana Example", "label": " "}),
    ("contact_label", {"contact_id": "people/c1", "name": "Dana Example", "label": "contactGroups/abc"}),
    ("contact_add", {"name": "Dana Example", "label": "contactGroups/abc"}),
])
def test_check_write_refuses(tool, arguments):
    with pytest.raises(ValueError) as err:
        check_write(tool, arguments)
    assert "zzsecret" not in str(err.value) and "Dana" not in str(err.value)


def test_prompt_shows_every_value():
    text = prompt_text(check_write("contact_add", {"name": "Dana Example", "phone": "555 010 0101",
        "email": "dana@example.com", "address": "1 Test Road", "label": "Customer", "allow_duplicate": True}))
    for part in ("Dana Example", "555 010 0101", "dana@example.com", "1 Test Road", "Customer",
                 "a new customer number", "created if it does not exist", "may already exist"):
        assert part in text
    assert {"Name: Dana Example", "Phone: 555 010 0101", "Email: dana@example.com",
            "Address: 1 Test Road"} <= set(text.splitlines())


def test_a_plain_add_prompt_has_no_empty_lines_or_warning():
    text = prompt_text(WriteRequest("contact_add", "Dana Example"))
    assert "Phone" not in text and "may already exist" not in text


@pytest.mark.parametrize("number,shown", [("", "a new customer number"), ("C-7K3QF9XM", "C-7K3QF9XM")])
def test_number_prompt_shows_its_values(number, shown):
    lines = prompt_text(WriteRequest("contact_number", "Dana Example", contact_id="people/c1",
                                     number=number)).splitlines()
    assert "Name: Dana Example" in lines and "Contact ID: people/c1" in lines
    assert any(line.startswith("Customer number: ") and shown in line for line in lines)


def test_label_prompt_shows_its_values():
    text = prompt_text(WriteRequest("contact_label", "Dana Example", contact_id="people/c1", label="Customer"))
    lines = text.splitlines()
    assert "Name: Dana Example" in lines and "Contact ID: people/c1" in lines
    assert "Label: Customer (created if it does not exist)" in lines


@pytest.mark.parametrize("link,by_id,scan", [
    (LINK, DANA, False),
    (LINK, OTHER, False),
    (LINK, BARE, True),
    (LINK, None, True),
    (UNSURE, BARE, False),
    (UNSURE, None, False),
])
def test_needs_scan(link, by_id, scan):
    assert needs_scan(link, by_id) is scan


@pytest.mark.parametrize("link,by_id,holders,result,contact", [
    (LINK, DANA, [], "ok", DANA),
    (LINK, RENAMED, [], "ok", RENAMED),
    (LINK, None, [OTHER], "moved", OTHER),
    (LINK, OTHER, [], "moved", OTHER),
    (LINK, BARE, [], "ok_unnumbered", BARE),
    (LINK, replace(BARE, display_name="Lee Sample"), [], "ask", None),
    (LINK, BARE, [OTHER], "ask", None),
    (LINK, None, [OTHER, replace(OTHER, contact_id="people/c3")], "ask", None),
    (LINK, None, [], "ask", None),
    (UNSURE, DANA, [], "ok", DANA),
    (UNSURE, RENAMED, [], "ask", None),
    (UNSURE, BARE, [], "ok_unnumbered", BARE),
    (UNSURE, None, [], "ask", None),
    (LINK, replace(BARE, contact_id="people/c9"), [], "ask", None),
    (UNSURE, replace(DANA, contact_id="people/c9"), [], "ask", None),
    # An ID that now differs and lacks the number counts as gone.
    (LINK, replace(BARE, contact_id="people/c9"), [OTHER], "moved", OTHER),
    (LINK, replace(BARE, contact_id="people/c9"), [OTHER, replace(OTHER, contact_id="people/c3")], "ask", None),
])
def test_identity_table(link, by_id, holders, result, contact):
    status, chosen, _ = decide_identity(link, by_id, holders)
    assert (status, chosen) == (result, contact)


LEE = replace(BARE, display_name="Lee Sample")
THIRD = replace(OTHER, contact_id="people/c3")


@pytest.mark.parametrize("link,by_id,holders,candidates", [
    (LINK, LEE, [], [LEE]),
    (LINK, BARE, [OTHER], [BARE, OTHER]),
    (LINK, None, [OTHER, THIRD], [OTHER, THIRD]),
    (LINK, None, [], []),
    (UNSURE, RENAMED, [], [RENAMED]),
    (LINK, DANA, [], []),
])
def test_identity_candidates(link, by_id, holders, candidates):
    assert decide_identity(link, by_id, holders)[2] == candidates


def test_merged_contact_keeps_the_number_the_order_sent():
    merged = replace(DANA, numbers=("C-AAAABBBB", "C-7K3QF9XM"))
    assert link_for(merged, LINK.customer_number).customer_number == "C-7K3QF9XM"


def test_link_for_takes_the_first_number_or_none():
    assert link_for(DANA) == LINK
    assert link_for(BARE) == UNSURE
