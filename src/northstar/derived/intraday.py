"""``@intraday_derived`` decorator (tick -> bar jobs).

Parallel to ``@derived`` but for "intraday -> intraday" aggregation: inputs are
``TickDep``, the compute returns a ``(F, N, T)`` ``PanelBlockDense`` on a bar
grid, and the output is written by an ``IntradaySink`` rather than a
``DerivedSink``. Kept separate from ``@derived`` because the output shape, sink,
and runner all differ; merging would deform the frozen daily ``@derived``
contract. See ``docs/core-design/tick.md``.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable, Sequence
from typing import Any

from northstar.core.domain import DatasetKey, Frequency
from northstar.core.errors import SchemaViolationError
from northstar.factors.deps import TickDep
from northstar.registry.hashing import compute_function_content_hash
from northstar.registry.manifest import DepRef, FieldRef, IntradayDerivedManifest

IntradayDerivedFn = Callable[..., Any]


def intraday_derived(
    *,
    name: str,
    version: str,
    inputs: Sequence[TickDep],
    fields: tuple[str, ...],
    out_frequency: str = "1m",
    deterministic: bool = True,
    notes: str = "",
) -> Callable[[IntradayDerivedFn], IntradayDerivedManifest]:
    """Decorate a tick-aggregation function into an ``IntradayDerivedManifest``.

    The output namespace ``name`` must be 3-segment (``entity.freq.dataset``)
    and its frequency must match ``out_frequency``.
    """
    if not fields:
        raise SchemaViolationError(f"intraday_derived {name!r}: fields must be non-empty")
    if not inputs:
        raise SchemaViolationError(f"intraday_derived {name!r}: inputs must be non-empty")
    output_key = DatasetKey(name)
    if output_key.field_name is not None:
        raise SchemaViolationError(
            f"intraday_derived name must be namespace-level (3 segments), got {name}"
        )
    out_freq = Frequency.from_value(out_frequency)
    if not out_freq.is_intraday or out_freq is Frequency.TICK:
        raise SchemaViolationError(
            f"intraday_derived {name!r}: out_frequency must be a bar frequency, got {out_frequency}"
        )
    if output_key.frequency is not out_freq:
        raise SchemaViolationError(
            f"intraday_derived {name!r}: name frequency {output_key.frequency.value} "
            f"!= out_frequency {out_frequency}"
        )

    def decorate(fn: IntradayDerivedFn) -> IntradayDerivedManifest:
        sig = inspect.signature(fn)
        param_names = [p.name for p in sig.parameters.values() if p.kind != p.VAR_KEYWORD]
        for dep in inputs:
            if dep.binding_name() not in param_names:
                raise SchemaViolationError(
                    f"intraday_derived {name!r}: input {dep.binding_name()!r} not in signature"
                )
        if deterministic:
            src = inspect.getsource(fn)
            if "parallel=True" in src:
                raise SchemaViolationError(
                    f"intraday_derived {name!r}: deterministic=True forbids parallel=True kernels"
                )
        deps = tuple(
            DepRef(
                kind="tick",
                key=dep.key.name,
                version="0.0",  # raw tick is unversioned; pinned to 0.0 sentinel
                binding=dep.binding_name(),
            )
            for dep in inputs
        )
        content_hash = compute_function_content_hash(
            fn,
            version=version,
            dep_signatures=tuple(d.signature() for d in deps),
            extra=(
                f"deterministic={deterministic}",
                f"fields={','.join(fields)}",
                f"out_frequency={out_frequency}",
            ),
        )
        outputs_schema = tuple(
            FieldRef(key=output_key, field=f, dtype="float64") for f in fields
        )
        return IntradayDerivedManifest(
            kind="intraday_derived",
            name=name,
            version=version,
            content_hash=content_hash,
            deps=deps,
            inputs_schema=(),
            outputs_schema=outputs_schema,
            deterministic=deterministic,
            notes=notes,
            compute=fn,
            fields=tuple(fields),
            out_frequency=out_frequency,
        )

    return decorate
