"""Per-process daily cache.

Loads (namespace, fields) panels over a buffered date range and serves window
slices on demand. LRU-bounded to ``max_entries``.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from datetime import date

from northstar.core.panel import PanelBlockDense
from northstar.data.loader import DataLoader
from northstar.data.request import DataRequest


@dataclass(frozen=True, slots=True)
class _CacheKey:
    namespace: str


class DailyCache:
    """Cache one ``PanelBlockDense`` per namespace; widened on demand."""

    def __init__(self, loader: DataLoader, *, max_entries: int = 16) -> None:
        self._loader = loader
        self._max = max_entries
        self._store: OrderedDict[str, PanelBlockDense] = OrderedDict()

    def get(
        self,
        *,
        key,  # DatasetKey
        fields: tuple[str, ...],
        start: date,
        end: date,
        instruments: tuple[str, ...] | None,
    ) -> PanelBlockDense:
        ns = key.namespace
        if ns in self._store:
            cached = self._store[ns]
            ts = cached.axis.timestamps
            have_start = ts[0].astype("datetime64[D]").astype(object) if ts.size else None
            have_end = ts[-1].astype("datetime64[D]").astype(object) if ts.size else None
            has_all_fields = all(f in cached.fields for f in fields)
            if has_all_fields and have_start is not None and have_end is not None:
                if have_start <= start and have_end >= end:
                    self._store.move_to_end(ns)
                    return cached.select_fields(fields)
        # Miss / need to widen — reload over the union range.
        req = DataRequest(
            key=key.namespace_key,
            fields=fields,
            start_date=start,
            end_date=end,
            instruments=instruments,
        )
        panel = self._loader.load(req)
        self._store[ns] = panel
        self._store.move_to_end(ns)
        while len(self._store) > self._max:
            self._store.popitem(last=False)
        return panel.select_fields(fields)

    def clear(self) -> None:
        self._store.clear()
