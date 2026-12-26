"""Check the text of a suggested rule, and read the numbered rules of a rule file.

Standard library only. This file has two byte-identical copies:
plugins/core/skills/update-principles/scripts/ and plugins/monitor/scripts/.
"""

import re
from typing import NamedTuple

MIN_CHARS = 15
MAX_CHARS = 240
MAX_WORD = 40
# Use fullmatch with both. The stem `readme` is never a rule file.
FILE_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
ID_RE = re.compile(r"([A-Z]{1,20}-?)([0-9]{1,4})")

_ALLOWED = re.compile(r"""[A-Za-z0-9 .,;:'"!?()/%+=-]*""")
_DOMAIN = re.compile(r"[a-z0-9-]\.(?:com|net|org|io|dev|ai|app|co|me|info|xyz)(?![a-z0-9])", re.IGNORECASE)
_LEADING_ID = re.compile(ID_RE.pattern + r"\.")

_RULE = re.compile(r"- \*\*(" + ID_RE.pattern + r")\. ")
_NOTE = re.compile(r"\s*\*\((?:(?!\)\*).)*\)\*$")
_FENCE = re.compile(r"\s*(`{3,}|~{3,})(.*)")
_SECTION = re.compile(r"## +Rules\s*")
_SECTION_END = re.compile(r" {0,3}#{1,2}(?:\s|$)")
_HEADING = re.compile(r" {0,3}#{1,6}(?:\s|$)")
_LIST_ITEM = re.compile(r"(?:[-*+]|[0-9]+[.)])(?:\s|$)")


def problem(text: object) -> str | None:
    """One fixed sentence that says why `text` is refused, or None. It never repeats the text."""
    if not isinstance(text, str) or not MIN_CHARS <= len(text) <= MAX_CHARS:
        return f"The rule must be text of {MIN_CHARS} to {MAX_CHARS} characters."
    if not _ALLOWED.fullmatch(text):
        return "The rule holds a character that is not allowed."
    if text != text.strip(" ") or "  " in text or not "A" <= text[0] <= "Z" or text[-1] not in ".!?":
        return "The rule must be a sentence with single spaces, a capital first letter and an end mark."
    if any(len(word) > MAX_WORD or not any(char.isalnum() for char in word) for word in text.split(" ")):
        return f"Every word needs a letter or a digit and at most {MAX_WORD} characters."
    if "://" in text or "www." in text.lower() or _DOMAIN.search(text):
        return "The rule must not hold a link."
    if _LEADING_ID.match(text):
        return "The rule must not begin with a rule ID."
    return None


class Rule(NamedTuple):
    id: str
    start: int  # Index into text.splitlines().
    end: int  # Exclusive.
    text: str
    body: str


def _fenced(lines: list[str]) -> list[bool]:
    """For each line, whether it opens, closes or is inside fenced code."""
    fenced, opened = [], ""
    for line in lines:
        match = _FENCE.fullmatch(line)
        if match and match.group(1)[0] == "`" and "`" in match.group(2):
            match = None  # Inline code at the start of a line.
        fenced.append(bool(opened or match))
        if not match:
            continue
        marker, rest = match.groups()
        if not opened:
            opened = marker
        elif marker.startswith(opened) and not rest.strip():
            opened = ""
    return fenced


def rules_in(text: str) -> list[Rule]:
    """The numbered rules under `## Rules`, up to the next level-one or level-two heading."""
    lines = text.removeprefix("\ufeff").splitlines()
    fenced = _fenced(lines)
    first = next((i for i, line in enumerate(lines) if not fenced[i] and _SECTION.fullmatch(line)), len(lines))
    rules = []
    for start in range(first + 1, len(lines)):
        if fenced[start]:
            continue
        if _SECTION_END.match(lines[start]):
            break
        match = _RULE.match(lines[start])
        if not match:
            continue
        end = start + 1
        while end < len(lines) and not (
            fenced[end] or not lines[end].strip() or _HEADING.match(lines[end]) or _LIST_ITEM.match(lines[end])
        ):
            end += 1
        joined = " ".join(line.strip() for line in lines[start:end])
        body = _NOTE.sub("", joined[match.end() :].replace("**", "")).strip()
        rules.append(Rule(match.group(1), start, end, joined, body))
    return rules


def same_words(a: str, b: str) -> bool:
    """Equal after casefold, with everything but letters and digits removed. No words match nothing."""
    first, second = ("".join(char for char in value.casefold() if char.isalnum()) for value in (a, b))
    return bool(first) and first == second
