"""Per-source manifest: what was fetched, from where, under which licence, how many rows.

docs/data-sources.md is generated from these (python -m deoroadant.ingest.sources_doc).
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from ..config import raw_dir


@dataclass
class Item:
    name: str  # output file name inside the source directory
    url: str
    rows: int | None = None
    time_from: str | None = None
    time_to: str | None = None
    note: str | None = None


@dataclass
class Manifest:
    source: str  # directory name under data/raw
    title: str  # human title, Czech or English
    provider: str
    licence: str  # e.g. "CC BY 4.0", "ODbL", "CC0", "unstated"
    catalogue_id: str | None = None  # "#24", "C1", "B" … as in docs/plan.md
    items: list[Item] = field(default_factory=list)
    retrieved_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))

    def add(self, **kw) -> Item:
        item = Item(**kw)
        self.items.append(item)
        return item

    def save(self) -> Path:
        path = raw_dir(self.source) / "_manifest.json"
        path.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=1), encoding="utf-8")
        return path
