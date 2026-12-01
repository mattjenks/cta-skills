import pytest

import logi_config as cfg
from logi_db import LogiError

CONFIG = """\
[logistics]
arrived_window_hours = 12
stale_after_days = 5

[[logistics.people]]
label = "alex"
match = ["Alex Example", "alex"]

[[logistics.people]]
label = "sam"
match = ["Sam EXAMPLE"]

[[logistics.people]]
match = ["nobody"]

[[logistics.mailboxes]]
label = "home"
via = "gmail"
default_for = "alex"
after_capture = "trash"

[[logistics.mailboxes]]
label = "work"
via = "browser"
url = "https://mail.example.com/"

[[logistics.mailboxes]]
label = "shared"
via = "browser"
url = "https://mail.google.com/mail/u/0/"
delegated = true
after_capture = "trash"
"""


def _use_config(tmp_path, monkeypatch, text):
    path = tmp_path / "config.toml"
    path.write_text(text)
    monkeypatch.setenv("CTA_CONFIG", str(path))


def test_defaults_without_config():
    settings = cfg.load()
    assert settings == cfg.Settings(24.0, 3.0, (), ())


def test_reads_people_and_mailboxes(tmp_path, monkeypatch):
    _use_config(tmp_path, monkeypatch, CONFIG)
    settings = cfg.load()
    assert settings.arrived_window_hours == 12
    assert settings.stale_after_days == 5
    assert [p.label for p in settings.people] == ["alex", "sam"]
    assert settings.people[0] == cfg.Person("alex", ("Alex Example", "alex"))
    assert settings.mailboxes[0] == cfg.Mailbox(
        label="home", via="gmail", url=None, default_for="alex",
        after_capture="trash", delegated=False)


def test_malformed_file_is_defaults(tmp_path, monkeypatch):
    _use_config(tmp_path, monkeypatch, "[logistics\nbroken = ")
    assert cfg.load() == cfg.Settings(24.0, 3.0, (), ())


def test_delegated_forces_keep():
    mb = cfg.Mailbox(label="shared", via="browser", url="https://mail.google.com/",
                     default_for=None, after_capture="trash", delegated=True)
    assert cfg.policy(mb) == "keep"


def test_unknown_after_capture_is_keep():
    mb = cfg.Mailbox(label="home", via="gmail", url=None, default_for=None,
                     after_capture="shred", delegated=False)
    assert cfg.policy(mb) == "keep"


def test_browser_mailbox_url_must_be_gmail(tmp_path, monkeypatch):
    _use_config(tmp_path, monkeypatch, CONFIG)
    labels = [m.label for m in cfg.load().mailboxes]
    assert "work" not in labels
    assert "shared" in labels


def test_unknown_mailbox_is_bad_input(tmp_path, monkeypatch):
    _use_config(tmp_path, monkeypatch, CONFIG)
    settings = cfg.load()
    assert cfg.mailbox(settings, "home").default_for == "alex"
    with pytest.raises(LogiError):
        cfg.mailbox(settings, "nowhere")


def test_guess_recipient_by_hint_then_default(tmp_path, monkeypatch):
    _use_config(tmp_path, monkeypatch, CONFIG)
    settings = cfg.load()
    assert cfg.guess_recipient(settings, "Ship to: SAM EXAMPLE", "home") == "sam"
    assert cfg.guess_recipient(settings, "No name here", "home") == "alex"
    assert cfg.guess_recipient(settings, None, "shared") is None


def test_hint_is_whole_word(tmp_path, monkeypatch):
    _use_config(tmp_path, monkeypatch, CONFIG)
    settings = cfg.load()
    assert cfg.guess_recipient(settings, "alexander", None) is None
    assert cfg.guess_recipient(settings, "alex", None) == "alex"
