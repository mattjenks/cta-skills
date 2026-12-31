"""Matching, identity and result rules for contacts. Pure functions on plain records."""

from __future__ import annotations

import re
import secrets
import unicodedata
from dataclasses import dataclass

WRITE_TOOLS = ("contact_add", "contact_number", "contact_label")
NUMBER_KEY = "Customer number"
SEARCH_LIMIT = 30

# No 0, 1, I or O: a person may read a number out loud.
_NUMBER_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
_NUMBER = re.compile(r"C-[A-Z0-9]{8}")
_APOSTROPHES = str.maketrans("", "", "'\u2018\u2019\u02bc\uff07")
_LIMITS = {"name": 200, "phone": 40, "email": 254, "address": 300, "label": 60,
           "contact_id": 200, "customer_number": 10, "display_name": 200}
_MAX_SPACES = 2
# Letters and symbols that show as blank: Hangul fillers and the empty braille pattern.
_BLANKS = frozenset("\u115f\u1160\u2800\u3164\uffa0")


@dataclass(frozen=True)
class Value:
    value: str
    kind: str = ""


@dataclass(frozen=True)
class Contact:
    contact_id: str
    display_name: str
    nicknames: tuple[str, ...] = ()
    company: str = ""
    label_ids: tuple[str, ...] = ()
    phones: tuple[Value, ...] = ()
    emails: tuple[Value, ...] = ()
    addresses: tuple[Value, ...] = ()
    numbers: tuple[str, ...] = ()


@dataclass(frozen=True)
class Link:
    contact_id: str
    customer_number: str
    display_name: str


@dataclass(frozen=True)
class WriteRequest:
    tool: str
    name: str
    contact_id: str = ""
    phone: str = ""
    email: str = ""
    address: str = ""
    label: str = ""
    number: str = ""
    allow_duplicate: bool = False


def _hidden(character: str) -> bool:
    """Control, format, unassigned, line or paragraph separator and blank-looking characters."""
    category = unicodedata.category(character)
    return category[0] == "C" or category in ("Zl", "Zp") or character in _BLANKS


def clean_text(text: object, limit: int = 200) -> str:
    if not isinstance(text, str):
        return ""
    return "".join(c for c in text if not _hidden(c))[:limit]


def new_number() -> str:
    return "C-" + "".join(secrets.choice(_NUMBER_ALPHABET) for _ in range(8))


def is_number(text: object) -> bool:
    return isinstance(text, str) and _NUMBER.fullmatch(text) is not None


def _words(text: str) -> frozenset[str]:
    """The folded words of a name: no accents, case or apostrophes."""
    decomposed = unicodedata.normalize("NFKD", text)
    # Only the accents of Latin, Greek and Cyrillic go. Other marks change the name.
    plain = "".join(c for c in decomposed if not "\u0300" <= c <= "\u036f")
    folded = plain.casefold().translate(_APOSTROPHES)
    # A mark that survived is part of its word, as in Devanagari. It is never a word alone.
    spaced = "".join(c if c.isalnum() or unicodedata.category(c)[0] == "M" else " " for c in folded)
    return frozenset(word for word in spaced.split() if any(c.isalnum() for c in word))


def same_name(a: str, b: str) -> bool:
    words = _words(a)
    return bool(words) and words == _words(b)


def _starts(word: str, part: str) -> bool:
    """Whether the word starts with the part, without cutting a letter off its mark."""
    following = word[len(part):len(part) + 1]
    return word.startswith(part) and not any(unicodedata.category(c)[0] == "M" for c in following)


def classify_find(query: str, found: list[Contact]) -> tuple[str, list[Contact], bool]:
    """Status, matches and whether the person may be past the search limit."""
    more = len(found) >= SEARCH_LIMIT
    asked = _words(query)
    if not asked:
        return "none", [], more
    whole, part = [], []
    for contact in found:
        names = [_words(name) for name in (contact.display_name, *contact.nicknames)]
        if any(asked <= words for words in names):
            whole.append(contact)
        elif any(all(any(_starts(word, q) for word in words) for q in asked) for words in names):
            part.append(contact)
    if len(whole) == 1 and not more:
        return "one", whole, more
    if whole:
        return "several", whole, more
    return ("close" if part else "none"), part, more


def _phone_key(phone: str) -> str:
    digits = "".join(c for c in phone if c.isdigit())
    return digits[-10:] if len(digits) >= 7 else ""


def likely_duplicates(request: WriteRequest, found: list[Contact]) -> list[Contact]:
    phone = _phone_key(request.phone)
    email = request.email.strip().casefold()
    return [
        contact for contact in found
        if same_name(request.name, contact.display_name)
        or (phone and any(_phone_key(v.value) == phone for v in contact.phones))
        or (email and any(v.value.strip().casefold() == email for v in contact.emails))
    ]


def _fields(arguments: object, required: tuple[str, ...], optional: tuple[str, ...] = ()) -> dict:
    """The arguments as a dict of allowed, visible text within its limit. Errors never hold a value."""
    if not isinstance(arguments, dict):
        raise ValueError("The request must be a set of named values.")
    if set(arguments) - {*required, *optional}:
        raise ValueError("The request holds an unknown value.")
    if set(required) - set(arguments):
        raise ValueError("The request is missing a value.")
    for key, value in arguments.items():
        if key == "allow_duplicate":
            if not isinstance(value, bool):
                raise ValueError("The duplicate choice must be true or false.")
            continue
        if not isinstance(value, str):
            raise ValueError("Each value must be text.")
        if len(value) > _LIMITS[key]:
            raise ValueError("A value is too long.")
        if any(_hidden(c) for c in value):
            raise ValueError("A value holds a hidden character or a line break.")
    return arguments


def check_link(arguments: object) -> Link:
    fields = _fields(arguments, ("contact_id", "customer_number", "display_name"))
    if not fields["contact_id"].strip() or not fields["display_name"].strip():
        raise ValueError("The link needs a contact ID and a name.")
    if fields["customer_number"] and not is_number(fields["customer_number"]):
        raise ValueError("The customer number is not in the right form.")
    return Link(**fields)


def check_write(tool: str, arguments: object) -> WriteRequest:
    if tool == "contact_add":
        fields = _fields(arguments, ("name",), ("phone", "email", "address", "label", "allow_duplicate"))
    elif tool == "contact_number":
        fields = _fields(arguments, ("contact_id", "name"), ("customer_number",))
    elif tool == "contact_label":
        fields = _fields(arguments, ("contact_id", "name", "label"))
    else:
        raise ValueError("This is not a contact change.")
    # A long run of spaces can push text out of sight in the prompt.
    for value in fields.values():
        if isinstance(value, str):
            spaces = "".join(" " if unicodedata.category(c) == "Zs" else "x" for c in value)
            if " " * (_MAX_SPACES + 1) in spaces:
                raise ValueError("A value holds too many spaces in a row.")
    if not _words(fields["name"]):
        raise ValueError("The name needs a letter or a digit.")
    if tool != "contact_add" and not fields["contact_id"].strip():
        raise ValueError("The request needs a contact ID.")
    if tool == "contact_label" and not fields["label"].strip():
        raise ValueError("The request needs a label.")
    if fields.get("label", "").lstrip().casefold().startswith("contactgroups/"):
        raise ValueError("Give the label's name, not its ID.")
    values = dict(fields)
    if "customer_number" in values:
        if not is_number(values["customer_number"]):
            raise ValueError("The customer number is not in the right form.")
        values["number"] = values.pop("customer_number")
    return WriteRequest(tool, **values)


def prompt_text(request: WriteRequest) -> str:
    """What the owner sees before allowing a write: one labelled value per line."""
    title = {
        "contact_add": "Add a contact to Google Contacts",
        "contact_number": "Write a customer number on a Google contact",
        "contact_label": "Add a label to a Google contact",
    }[request.tool]
    lines = [title, f"Name: {request.name}"]
    if request.tool != "contact_add":
        lines.append(f"Contact ID: {request.contact_id}")
    for heading, value in (("Phone", request.phone), ("Email", request.email), ("Address", request.address)):
        if value:
            lines.append(f"{heading}: {value}")
    if request.label:
        lines.append(f"Label: {request.label} (created if it does not exist)")
    if request.tool == "contact_add":
        lines.append(f"{NUMBER_KEY}: a new customer number")
    elif request.tool == "contact_number":
        kept = f"{request.number} (put back)" if request.number else "a new customer number"
        lines.append(f"{NUMBER_KEY}: {kept}")
    if request.allow_duplicate:
        lines.append("Warning: this person may already exist. Allow adds another contact.")
    return "\n".join(lines)


def needs_scan(link: Link, by_id: Contact | None) -> bool:
    """Whether to look for other contacts that hold the number."""
    return bool(link.customer_number) and (by_id is None or link.customer_number not in by_id.numbers)


def decide_identity(link: Link, by_id: Contact | None,
                    holders: list[Contact]) -> tuple[str, Contact | None, list[Contact]]:
    """Status, the contact to use, and the candidates to show when the status is `ask`."""
    number = link.customer_number
    same_id = by_id is not None and by_id.contact_id == link.contact_id
    if number and by_id is not None and number in by_id.numbers:
        return ("ok" if same_id else "moved"), by_id, []
    others = [c for c in holders
              if number and number in c.numbers and (by_id is None or c.contact_id != by_id.contact_id)]
    # One other holder wins over an ID that now differs: that ID counts as gone.
    if len(others) == 1 and not same_id:
        return "moved", others[0], []
    if by_id is None:
        return "ask", None, others
    # A matching name alone never relinks: the ID must be the order's own.
    if same_id and not others and same_name(by_id.display_name, link.display_name):
        return ("ok" if not number and by_id.numbers else "ok_unnumbered"), by_id, []
    return "ask", None, [by_id, *others]


def link_for(contact: Contact, number: str = "") -> Link:
    held = contact.numbers[0] if contact.numbers else ""
    return Link(contact.contact_id, number or held, contact.display_name)
