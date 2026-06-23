"""``ContextBuilder`` — turn a ``FactorManifest`` into a runnable ``FactorContext``.

Lifecycle
---------
1. ``plan(factor, date, universe)`` → immutable ``ContextPlan``.
2. ``build(plan)`` → ``FactorContext`` carrying loaded panels, daily windows,
   the day's intraday axis, and a ``bind`` helper.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any

import numpy as np

from northstar.context.cache import DailyCache
from northstar.context.plan import BindingSpec, ContextPlan, DailyRequestSpec
from northstar.core.calendar import Calendar
from northstar.core.domain import DatasetKey, Frequency
from northstar.core.errors import InsufficientLookbackError
from northstar.core.panel import DailyWindow, PanelBlockDense
from northstar.core.timeaxis import TimeAxis
from northstar.core.universe import Universe
from northstar.data.loader import DataLoader
from northstar.data.request import DataRequest
from northstar.derived.sink import DerivedSink
from northstar.registry.manifest import FactorManifest


@dataclass(frozen=True, slots=True)
class FactorContext:
    plan: ContextPlan
    intraday_panels: Mapping[str, PanelBlockDense]
    daily_windows: Mapping[str, DailyWindow]
    factor_windows: Mapping[str, PanelBlockDense]
    axis: TimeAxis
    universe: Universe

    def bind(self, name: str) -> Any:
        if name in self.intraday_panels:
            return self.intraday_panels[name]
        if name in self.daily_windows:
            return self.daily_windows[name]
        if name in self.factor_windows:
            return self.factor_windows[name]
        raise KeyError(f"no binding for parameter {name!r}")


class ContextBuilder:
    def __init__(
        self,
        *,
        loader: DataLoader,
        sink: DerivedSink | None,
        calendar: Calendar,
        daily_cache_buffer_days: int = 20,
    ) -> None:
        self.loader = loader
        self.sink = sink
        self.calendar = calendar
        self.daily_cache_buffer_days = daily_cache_buffer_days
        self._daily_cache = DailyCache(loader)

    # ---- plan ---------------------------------------------------------------

    def plan(
        self,
        factor: FactorManifest,
        *,
        date: date,
        universe: Universe,
    ) -> ContextPlan:
        if not self.calendar.is_session(date):
            raise InsufficientLookbackError(f"{date} is not a trading session")

        # Intraday axis: minute grid for the day.
        axis_freq = Frequency.M1
        grid = self.calendar.intraday_grid(date, axis_freq)
        axis = TimeAxis(
            tz=self.calendar.tz,
            session=self.calendar.session_def,
            freq=axis_freq,
            timestamps=grid,
        )

        # Intraday requests (one per IntradayDep).
        intraday_reqs: list[DataRequest] = []
        for dep in factor.intraday_deps:
            intraday_reqs.append(
                DataRequest(
                    key=DatasetKey(dep.key).namespace_key,
                    fields=None,
                    date=date,
                    instruments=universe.instruments,
                )
            )

        # Daily requests: group by namespace.
        daily_specs: list[DailyRequestSpec] = []
        ns_groups: dict[str, list] = {}
        for dep in factor.daily_deps:
            key = DatasetKey(dep.key)
            ns_groups.setdefault(key.namespace, []).append((dep, key))
        for ns, items in ns_groups.items():
            max_window = max(it[0].window for it in items)
            try:
                window_dates = self.calendar.lookback_window(date, max_window)
            except ValueError as exc:
                raise InsufficientLookbackError(str(exc)) from exc
            start = window_dates[0]
            end = window_dates[-1]
            fields = tuple(sorted({it[1].field_name for it in items if it[1].field_name}))
            daily_specs.append(
                DailyRequestSpec(
                    key=DatasetKey(ns),
                    fields=fields,
                    start_date=start,
                    end_date=end,
                    binding=",".join(items[0][0].binding or "" for _ in items),
                )
            )

        # Bindings: one per dep.
        bindings: list[BindingSpec] = []
        for dep in factor.intraday_deps:
            key = DatasetKey(dep.key)
            bindings.append(
                BindingSpec(
                    name=dep.binding or key.dataset,
                    kind="intraday",
                    source_key=key.namespace,
                    field=None,
                    window=1,
                )
            )
        for dep in factor.daily_deps:
            key = DatasetKey(dep.key)
            bindings.append(
                BindingSpec(
                    name=dep.binding or (key.field_name or "value"),
                    kind="daily",
                    source_key=key.namespace,
                    field=key.field_name,
                    window=dep.window,
                )
            )
        return ContextPlan(
            factor=factor,
            date=date,
            universe=universe,
            axis=axis,
            daily_requests=tuple(daily_specs),
            intraday_requests=tuple(intraday_reqs),
            factor_requests=(),
            bindings=tuple(bindings),
        )

    # ---- build --------------------------------------------------------------

    def build(self, plan: ContextPlan) -> FactorContext:
        # 1. Intraday panels.
        intraday: dict[str, PanelBlockDense] = {}
        for req in plan.intraday_requests:
            panel = self.loader.load(req)
            # Map by source namespace -> binding name.
            binding = next(
                (b.name for b in plan.bindings if b.kind == "intraday" and b.source_key == req.key.namespace),
                req.key.dataset,
            )
            intraday[binding] = panel

        # 2. Daily windows: load via cache, then slice + as_of-align.
        target_dates = np.array([plan.date], dtype="datetime64[D]")
        daily_windows: dict[str, DailyWindow] = {}
        for spec in plan.daily_requests:
            panel = self._daily_cache.get(
                key=spec.key,
                fields=spec.fields,
                start=spec.start_date,
                end=spec.end_date,
                instruments=plan.universe.instruments,
            )
            available_dates = panel.axis.timestamps.astype("datetime64[D]")
            for binding in plan.bindings:
                if binding.kind != "daily" or binding.source_key != spec.key.namespace:
                    continue
                if binding.field is None or binding.field not in panel.fields:
                    raise InsufficientLookbackError(
                        f"missing daily field {binding.field!r} for {binding.name}"
                    )
                field_slice = panel.field(binding.field)  # (N, T)
                # Window: pick the last ``window`` calendar dates strictly before plan.date.
                lookback_dates = self.calendar.lookback_window(plan.date, binding.window)
                # Filter ``field_slice`` columns to those dates, in calendar order.
                idx_per_date = np.array(
                    [
                        int(np.searchsorted(available_dates, np.datetime64(d, "D")))
                        for d in lookback_dates
                    ]
                )
                # Validate: each needed date must be present.
                for i, d in zip(idx_per_date, lookback_dates, strict=True):
                    if i >= panel.axis.size or available_dates[i] != np.datetime64(d, "D"):
                        raise InsufficientLookbackError(
                            f"missing daily date {d} for {binding.name}"
                        )
                window_values = field_slice[:, idx_per_date].T  # (W, N)
                daily_windows[binding.name] = DailyWindow(
                    values=np.ascontiguousarray(window_values),
                    field_name=binding.field,
                    dates=tuple(lookback_dates),
                    instruments=panel.instruments,
                )

        return FactorContext(
            plan=plan,
            intraday_panels=intraday,
            daily_windows=daily_windows,
            factor_windows={},
            axis=plan.axis,
            universe=plan.universe,
        )
