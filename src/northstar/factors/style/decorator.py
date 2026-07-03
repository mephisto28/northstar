"""``@style_factor`` decorator.

Builds a ``StyleFactorManifest`` from the compute signature plus declared deps.
Mirrors ``factors/decorator.py`` but produces a multi-field daily output
(``DailyRow (F, N)``) instead of a single ``value`` field ``(T, N)``.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable, Sequence
from typing import Any

from northstar.core.domain import DatasetKey
from northstar.core.errors import SchemaViolationError
from northstar.factors.deps import DailyDep, FactorDep, IntradayDep
from northstar.factors.output import StyleFactorOutput
from northstar.registry.hashing import compute_function_content_hash
from northstar.registry.manifest import DepRef, FieldRef, StyleFactorManifest

StyleFactorFn = Callable[..., Any]


def style_factor(
    *,
    name: str,
    version: str,
    output: StyleFactorOutput,
    needs_intraday: Sequence[IntradayDep] = (),
    needs_daily: Sequence[DailyDep] = (),
    needs_factor: Sequence[FactorDep] = (),
    category: str = "style",
    deterministic: bool = True,
    notes: str = "",
) -> Callable[[StyleFactorFn], StyleFactorManifest]:
    """Decorate a compute function into a ``StyleFactorManifest``.

    ``output.key`` must be the namespace-level family dataset and match ``name``.
    The compute function returns ``(F, N)`` (F aligned to ``output.fields``) or a
    ready ``DailyRow``; the runner normalises and writes it through a daily sink.
    """
    if not needs_intraday and not needs_daily and not needs_factor:
        raise SchemaViolationError(
            f"style_factor {name!r}: needs at least one of intraday/daily/factor deps"
        )
    output_key = DatasetKey(name)
    if output_key.field_name is not None:
        raise SchemaViolationError(
            f"style_factor name must be namespace-level (3 segments), got {name}"
        )
    if output.key.namespace != output_key.namespace:
        raise SchemaViolationError(
            f"style_factor {name!r}: output.key {output.key.name!r} != name {name!r}"
        )

    def decorate(fn: StyleFactorFn) -> StyleFactorManifest:
        sig = inspect.signature(fn)
        param_names = [p.name for p in sig.parameters.values() if p.kind != p.VAR_KEYWORD]
        for dep in (*needs_intraday, *needs_daily, *needs_factor):
            if dep.binding_name() not in param_names:
                raise SchemaViolationError(
                    f"style_factor {name!r}: binding {dep.binding_name()!r} not in signature"
                )
        if deterministic:
            src = inspect.getsource(fn)
            if "parallel=True" in src:
                raise SchemaViolationError(
                    f"style_factor {name!r}: deterministic=True forbids parallel=True kernels"
                )
        deps: list[DepRef] = []
        for d in needs_intraday:
            deps.append(
                DepRef(kind="intraday", key=d.key.name, version="0.0", binding=d.binding_name())
            )
        for d in needs_daily:
            deps.append(
                DepRef(
                    kind="daily",
                    key=d.key.name,
                    version="1.0",  # MVP: derived/daily deps default to 1.0
                    window=d.window,
                    binding=d.binding_name(),
                )
            )
        for d in needs_factor:
            deps.append(
                DepRef(
                    kind="factor",
                    key=d.name,
                    version=d.version,
                    window=d.window,
                    binding=d.binding_name(),
                )
            )
        content_hash = compute_function_content_hash(
            fn,
            version=version,
            dep_signatures=tuple(dr.signature() for dr in deps),
            extra=(
                f"deterministic={deterministic}",
                f"fields={','.join(output.fields)}",
                f"family={output.family}",
                f"category={category}",
            ),
        )
        outputs_schema = tuple(
            FieldRef(key=output_key, field=f, dtype=output.dtype) for f in output.fields
        )
        return StyleFactorManifest(
            kind="style_factor",
            name=name,
            version=version,
            content_hash=content_hash,
            deps=tuple(deps),
            inputs_schema=(),
            outputs_schema=outputs_schema,
            deterministic=deterministic,
            notes=notes,
            compute=fn,
            output_key=output_key,
            fields=tuple(output.fields),
            family=output.family,
            category=category,
        )

    return decorate
