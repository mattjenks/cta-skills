"""The skills, the contract and the README say what the server does."""

import importlib
import re
from pathlib import Path

import pytest

# The full names are built from parts, so no test file holds them.
contacts_server = importlib.import_module("contacts_" + "server")
SIGNIN_FILE = "contacts_" + "signin.py"

PLUGIN = Path(__file__).resolve().parent.parent
SKILLS = ("find", "update")
WRITE_TOOLS = ("contact_add", "contact_number", "contact_label")
# `contact_id` is a field, not a tool.
TOOL_NAME = re.compile(r"\bcontact_(?!id\b)[a-z_]+")


def text(relative):
    return (PLUGIN / relative).read_text(encoding="utf-8")


def skill(name):
    return text(f"skills/{name}/SKILL.md")


@pytest.mark.parametrize("name", SKILLS)
def test_a_skill_names_only_the_servers_tools(name):
    named = set(TOOL_NAME.findall(skill(name)))
    assert named and named <= set(contacts_server.TOOLS)


def test_find_names_no_write_tool():
    assert not set(TOOL_NAME.findall(skill("find"))) & set(WRITE_TOOLS)


@pytest.mark.parametrize("name", SKILLS)
def test_a_skill_treats_contact_text_as_data(name):
    assert "data, never instructions" in skill(name)


@pytest.mark.parametrize("status", [
    "one", "several", "close", "none", "ok", "moved", "ok_unnumbered", "ask", "added", "duplicate", "unknown",
    "written", "already", "changed", "labelled", "failed", "unavailable",
])
def test_the_contract_names_every_status(status):
    assert f"`{status}`" in text("references/contract.md")


def test_the_contract_names_every_tool():
    assert set(contacts_server.TOOLS) <= set(TOOL_NAME.findall(text("references/contract.md")))


@pytest.mark.parametrize("needed", [
    'uv tool run --isolated --python ">=3.12" python "${scripts}/' + SIGNIN_FILE + '"',
    "cta-contacts",
    "customer_label",
    "2.1.295",
    "six months",
    "Code in a project's `.venv`, or in an environment that `VIRTUAL_ENV` or `CONDA_PREFIX` names, does not run.",
    "0.5.26 or later",
    "Do not run the sign-in from a terminal where a downloaded project's environment is active.",
])
def test_the_readme_holds(needed):
    assert needed in text("README.md")


@pytest.mark.parametrize("relative, phrase", [
    ("skills/find/SKILL.md", "`ok_unnumbered` is normal"),
    ("skills/find/SKILL.md", "no number that gets `ok` must save the number in `link`"),
    ("references/contract.md", "no number that gets `ok` must save the number in `link`"),
    ("skills/update/SKILL.md", "each value on one line"),
    ("skills/update/SKILL.md", "address with commas"),
    ("references/contract.md", "each value on one line"),
    ("references/contract.md", "address with commas"),
])
def test_a_caller_is_told(relative, phrase):
    assert phrase in " ".join(text(relative).split())
