"""The autouse fixture keeps every test off the real purchases events folder."""
import purchase_event


def test_events_dir_resolves_under_tmp_path(tmp_path):
    assert purchase_event.events_dir().parent == tmp_path
