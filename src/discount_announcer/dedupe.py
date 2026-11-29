from __future__ import annotations

import json
from pathlib import Path


class DedupeStore:
    """Lightweight on-disk memory of recently posted product IDs."""

    def __init__(self, path: Path, *, max_size: int = 30) -> None:
        self.path = path
        self.max_size = max_size
        self._ids: list[str] = []
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            self._ids = []
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                self._ids = [str(x) for x in data]
            else:
                self._ids = []
        except (OSError, json.JSONDecodeError):
            self._ids = []

    def recent_ids(self) -> set[str]:
        return set(self._ids)

    def remember(self, product_id: str) -> None:
        self._ids = [product_id, *[x for x in self._ids if x != product_id]]
        self._ids = self._ids[: self.max_size]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(self._ids, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
