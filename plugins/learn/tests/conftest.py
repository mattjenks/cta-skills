import sys
from pathlib import Path

# Only scripts/ goes on the path: learn_config finds its own hooks/ copy of cta_config, and
# a hooks/ entry here would shadow core's cta_config in a combined run.
SCRIPTS_DIR = str(Path(__file__).resolve().parent.parent / "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)


import pytest


@pytest.fixture(autouse=True)
def _default_reports_dir_in_tmp(tmp_path_factory, monkeypatch):
    """A LearnConfig built without reports_dir points at a tmp folder, never ~/.local/share/cta.

    Only the constructor default is patched; learn_config.DEFAULT_REPORTS_DIR (what a loaded
    config falls back to) stays real so the config tests can assert it.
    """
    import inspect
    import learn_config
    init = learn_config.LearnConfig.__init__
    names = [n for n, p in inspect.signature(init).parameters.items()
             if p.default is not inspect.Parameter.empty]
    defaults = list(init.__defaults__)
    defaults[names.index("reports_dir")] = tmp_path_factory.mktemp("learn-local")
    monkeypatch.setattr(init, "__defaults__", tuple(defaults))


@pytest.fixture(autouse=True)
def _stale_facts_isolated(request, tmp_path_factory, monkeypatch):
    """stale_facts never lists the real ~/.claude/projects in a test.

    Every report build runs it and a bare tmp config has no ledger, so it would add a "never run"
    item to the rot tests of other modules; those see it report nothing. Its own tests run it for real."""
    from rot import stale_facts
    monkeypatch.setattr(stale_facts, "PROJECTS_ROOT", tmp_path_factory.mktemp("projects"))
    if request.module.__name__.split(".")[-1] != "test_rot_stale_facts":
        monkeypatch.setattr(stale_facts, "check", lambda week, cfg: [])


@pytest.fixture(autouse=True)
def _diagnose_isolated(tmp_path_factory, monkeypatch):
    """diagnose never lists the real ~/.claude/projects in a test."""
    import diagnose
    monkeypatch.setattr(diagnose, "PROJECTS_ROOT", tmp_path_factory.mktemp("diag-projects"))


@pytest.fixture(autouse=True)
def _rules_drift_isolated(request, monkeypatch):
    """rot.rules_drift reports nothing in other modules' tests.

    A bare tmp config has no ledger, so every report build would gain a "never run" item.
    Its own tests run it for real."""
    from rot import rules_drift
    if request.module.__name__.split(".")[-1] != "test_rot_rules_drift":
        monkeypatch.setattr(rules_drift, "check", lambda week, cfg: [])


@pytest.fixture(autouse=True)
def _delivery_dir_in_tmp(tmp_path_factory, monkeypatch):
    """CTA_DELIVERY_DIR points at a tmp folder, so no test reads the real delivery log."""
    monkeypatch.setenv("CTA_DELIVERY_DIR", str(tmp_path_factory.mktemp("delivery")))
