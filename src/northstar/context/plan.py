"""Plan dataclasses for ``ContextBuilder``."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from northstar.core.domain import DatasetKey
from northstar.core.timeaxis import TimeAxis
from northstar.core.universe import Universe
from northstar.data.request import DataRequest
from northstar.registry.manifest import FactorManifest, StyleFactorManifest

# Manifests the context builder can resolve inputs for: both expose the same
# ``intraday_deps`` / ``daily_deps`` / ``factor_deps`` accessors.
PlannableManifest = FactorManifest | StyleFactorManifest


@dataclass(frozen=True, slots=True)
class DailyRequestSpec:
    """A consolidated daily fetch: namespace + fields + ``[lo, hi]`` window."""

    key: DatasetKey  # namespace
    fields: tuple[str, ...]
    start_date: date
    end_date: date
    binding: str  # compute parameter name


@dataclass(frozen=True, slots=True)
class BindingSpec:
    """How one compute parameter is filled at run time.

    ``kind`` is one of ``"intraday" | "daily" | "factor"``. ``source_key`` is
    the dataset namespace (or factor name). ``field`` is the leaf field when
    relevant. ``window`` is the daily lookback length.
    """

    name: str
    kind: str
    source_key: str
    field: str | None
    window: int = 1
    align_method: str = "as_of"


@dataclass(frozen=True, slots=True)
class ContextPlan:
    factor: PlannableManifest
    date: date
    universe: Universe
    axis: TimeAxis
    daily_requests: tuple[DailyRequestSpec, ...]
    intraday_requests: tuple[DataRequest, ...]
    factor_requests: tuple[DataRequest, ...] = ()
    bindings: tuple[BindingSpec, ...] = field(default_factory=tuple)

    def signature(self) -> str:
        """Stable text representation for golden tests."""
        lines = [
            f"factor={self.factor.name}@{self.factor.version}",
            f"date={self.date.isoformat()}",
            f"universe={','.join(self.universe.instruments)}",
            f"axis_freq={self.axis.freq.value}",
            f"axis_size={self.axis.size}",
        ]
        for r in self.daily_requests:
            lines.append(
                f"daily {r.binding} key={r.key.name} fields={','.join(r.fields)} "
                f"range={r.start_date}..{r.end_date}"
            )
        for r in self.intraday_requests:
            lines.append(
                f"intraday {r.key.name} date={r.date} fields="
                + (",".join(r.fields) if r.fields else "*")
            )
        for r in self.factor_requests:
            lines.append(
                f"factor {r.key.name} fields=" + (",".join(r.fields) if r.fields else "*")
            )
        for b in self.bindings:
            lines.append(
                f"bind {b.name} kind={b.kind} src={b.source_key} field={b.field} window={b.window}"
            )
        return "\n".join(lines)
