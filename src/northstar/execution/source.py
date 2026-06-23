"""``DataSource`` implementations."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime

from northstar.core.domain import DatasetKey
from northstar.core.panel import PanelBlockDense
from northstar.data.loader import DataLoader
from northstar.data.request import DataRequest


@dataclass(frozen=True, slots=True)
class LoaderDataSource:
    """Wrap a ``DataLoader`` into the ``DataSource`` Protocol."""

    loader: DataLoader

    def load_intraday(self, key: DatasetKey, *, at: datetime) -> PanelBlockDense:
        d = at.date() if isinstance(at, datetime) else at
        req = DataRequest(key=key, date=d)
        return self.loader.load(req)

    def stream(self, key: DatasetKey) -> Iterator[PanelBlockDense]:  # pragma: no cover — live tier
        raise NotImplementedError("LoaderDataSource cannot stream in batch mode")
