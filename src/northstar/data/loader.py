"""DataLoader Protocol and ``load_many`` helper."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Protocol

from northstar.core.domain import DatasetKey
from northstar.core.panel import PanelBlockDense, PanelBlockIndexed
from northstar.data.request import DataRequest


class DataLoader(Protocol):
    """Backend-agnostic loader. Implementations live in ``adapters/storage/``."""

    def load(self, request: DataRequest) -> PanelBlockDense: ...

    def save(
        self,
        panel: PanelBlockDense,
        *,
        key: DatasetKey,
        date: date,
        overwrite: bool = False,
    ) -> None: ...

    def list_available_dates(self, request: DataRequest) -> tuple[date, ...]: ...


class PanelFrameLoader(DataLoader, Protocol):
    """Optional pandas-facing loader for high-throughput IO adapters.

    Compute code should keep depending on ``DataLoader.load``. Storage adapters
    and diagnostics may use ``load_frame`` / ``save_frame`` to avoid materialising
    a dense panel until the final conversion boundary.
    """

    def load_frame(self, request: DataRequest) -> PanelBlockIndexed: ...

    def save_frame(
        self,
        frame: PanelBlockIndexed,
        *,
        key: DatasetKey,
        date: date,
        overwrite: bool = False,
    ) -> None: ...


def load_many(
    loader: DataLoader,
    requests: tuple[DataRequest, ...],
) -> Mapping[DatasetKey, PanelBlockDense]:
    """Convenience wrapper. Implementations may override for predicate pushdown.

    The default implementation calls ``loader.load`` once per request. Callers
    that need batched IO should implement ``load_many`` on the loader directly.
    """
    if hasattr(loader, "load_many"):
        # Allow concrete loaders to provide an optimized override.
        return loader.load_many(requests)  # type: ignore[no-any-return]
    out: dict[DatasetKey, PanelBlockDense] = {}
    for req in requests:
        out[req.key] = loader.load(req)
    return out
