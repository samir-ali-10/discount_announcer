from pathlib import Path

from discount_announcer.dedupe import DedupeStore


def test_dedupe_store_persists(tmp_path: Path):
    path = tmp_path / "posted_ids.json"
    store = DedupeStore(path, max_size=2)
    store.remember("a")
    store.remember("b")
    store.remember("c")
    assert store.recent_ids() == {"b", "c"}

    reloaded = DedupeStore(path, max_size=2)
    assert reloaded.recent_ids() == {"b", "c"}
