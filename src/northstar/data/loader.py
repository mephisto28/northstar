"""DataLoader Protocol and ``load_many`` helper."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Protocol

from northstar.core.domain import DatasetKey
from northstar.core.panel import DensePanel
from northstar.data.request import DataRequest


class DataLoader(Protocol):
    """Backend-agnostic loader. Implementations live in ``adapters/storage/``."""

    def load(self, request: DataRequest) -> DensePanel: ...

    def save(
        self,
        panel: DensePanel,
        *,
        key: DatasetKey,
        date: date,
        overwrite: bool = False,
    ) -> None: ...

    def list_available_dates(self, request: DataRequest) -> tuple[date, ...]: ...


def load_many(
    loader: DataLoader,
    requests: tuple[DataRequest, ...],
) -> Mapping[DatasetKey, DensePanel]:
    """Convenience wrapper. Implementations may override for predicate pushdown.

    The default implementation calls ``loader.load`` once per request. Callers
    that need batched IO should implement ``load_many`` on the loader directly.
    """
    if hasattr(loader, "load_many"):
        # Allow concrete loaders to provide an optimized override.
        return loader.load_many(requests)  # type: ignore[no-any-return]
    out: dict[DatasetKey, DensePanel] = {}
    for req in requests:
        out[req.key] = loader.load(req)
    return out
