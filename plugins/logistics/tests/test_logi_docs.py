"""The logistics README and the root README name what exists and credit what was borrowed."""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
PLUGIN = ROOT / "plugins" / "logistics"
README = PLUGIN / "README.md"
SKILLS = ["track", "scan", "monitor", "refresh", "receive", "ship", "return", "reconcile", "quote"]
CREDITS = [
    "https://github.com/jezweb/claude-skills",
    "https://github.com/jkeen/tracking_number_data",
    "https://github.com/ljmerza/tracking-numbers",
]
FORBIDDEN = ["@gmail.com", "personal-kb", "mobile documents", "jax"]


def _text(path: Path) -> str:
    assert path.is_file(), f"missing {path}"
    return path.read_text()


@pytest.mark.parametrize("skill", SKILLS)
def test_readme_names_every_skill(skill):
    assert f"logistics:{skill}" in _text(README)


@pytest.mark.parametrize("url", CREDITS)
def test_readme_credits_prior_art(url):
    assert url in _text(README)


def test_readme_credits_section_and_inventory_pattern():
    text = _text(README)
    assert "Credits and inspiration" in text
    assert "inventory" in text


@pytest.mark.parametrize("word", ["after_capture", "delegated", "cta/logistics/captured"])
def test_readme_explains_mail_rules(word):
    assert word in _text(README)


def test_archive_removes_unread():
    scan = _text(PLUGIN / "skills" / "scan" / "SKILL.md")
    lines = [line for line in scan.splitlines() if line.startswith("- `archive`:")]
    assert len(lines) == 1
    for word in ["INBOX", "UNREAD", "cta/logistics/captured", "update_message_labels"]:
        assert word in lines[0]
    assert "create `cta`, then the label" in scan
    mailboxes = _text(PLUGIN / "skills" / "scan" / "references" / "mailboxes.md")
    for word in ["UNREAD", "cta/logistics/captured", "mail done --action 'archived'"]:
        assert word in mailboxes
    old_label = "Logistics/" + "Captured"  # split so this file does not contain it
    for path in PLUGIN.rglob("*"):
        if path.is_file() and path.suffix in {".md", ".py", ".yaml", ".json", ".toml"}:
            assert old_label not in path.read_text(), path


def test_readme_config_example_is_invented():
    text = _text(README)
    assert "EXAMPLE" in text
    for bad in FORBIDDEN:
        assert bad not in text.lower()


def test_root_docs_list_logistics_and_credits():
    text = _text(ROOT / "README.md")
    assert "docs/use-cases/logistics.md" in text
    assert "\n## logistics\n" in _text(ROOT / "docs" / "skills.md")
    assert "plugins/logistics/README.md" in text
    for url in CREDITS:
        assert url in text


def test_readme_drops_schedule_and_names_digest():
    text = _text(README)
    assert "cta-logistics-scan" not in text and "Scan schedule" not in text
    assert "scan schedule" not in text.lower() and "desktop app" not in text
    assert "digest" in text
