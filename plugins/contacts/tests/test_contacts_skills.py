"""The skills, the contract and the README say what the server does."""

import re
from pathlib import Path

import pytest

import contacts_server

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
    """uv run --script "$(ls -td ~/.claude/plugins/cache/cta/contacts/*/ | head -1)scripts/contacts_signin.py\"""",
    "cta-contacts",
    "customer_label",
    "2.1.295",
    "six months",
])
def test_the_readme_holds(needed):
    assert needed in text("README.md")
