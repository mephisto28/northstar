"""``@factor`` decorator.

Builds a ``FactorManifest`` from the function signature plus declared deps.
The factor's compute function is stashed on ``manifest.compute`` so the runner
can call it later through ``ContextBuilder.build(...).bind(...)``.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable, Sequence
from typing import Any

from northstar.core.errors import SchemaViolationError
from northstar.factors.deps import DailyDep, FactorDep, IntradayDep
from northstar.factors.output import FactorOutput
from northstar.registry.hashing import compute_function_content_hash
from northstar.registry.manifest import DepRef, FactorManifest, FieldRef

FactorFn = Callable[..., Any]


def factor(
    *,
    name: str,
    version: str,
    output: FactorOutput,
    needs_intraday: Sequence[IntradayDep] = (),
    needs_daily: Sequence[DailyDep] = (),
    needs_factor: Sequence[FactorDep] = (),
    deterministic: bool = True,
    notes: str = "",
) -> Callable[[FactorFn], FactorManifest]:
    if not needs_intraday and not needs_daily and not needs_factor:
        raise SchemaViolationError(
            f"factor {name!r}: needs at least one of intraday/daily/factor deps"
        )

    def decorate(fn: FactorFn) -> FactorManifest:
        sig = inspect.signature(fn)
        param_names = [p.name for p in sig.parameters.values() if p.kind != p.VAR_KEYWORD]
        for dep in (*needs_intraday, *needs_daily, *needs_factor):
            if dep.binding_name() not in param_names:
                raise SchemaViolationError(
                    f"factor {name!r}: binding {dep.binding_name()!r} not in signature"
                )
        if deterministic:
            src = inspect.getsource(fn)
            if "parallel=True" in src:
                raise SchemaViolationError(
                    f"factor {name!r}: deterministic=True forbids parallel=True kernels"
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
                    version="1.0",  # MVP: derived deps default to 1.0
                    window=d.window,
                    binding=d.binding_name(),
                )
            )
        for d in needs_factor:
            deps.append(
                DepRef(kind="factor", key=d.name, version=d.version, window=d.window, binding=d.binding_name())
            )
        content_hash = compute_function_content_hash(
            fn,
            version=version,
            dep_signatures=tuple(dr.signature() for dr in deps),
            extra=(f"deterministic={deterministic}", f"output={output.key.name}|{output.shape}"),
        )
        return FactorManifest(
            kind="factor",
            name=name,
            version=version,
            content_hash=content_hash,
            deps=tuple(deps),
            inputs_schema=(),
            outputs_schema=(FieldRef(key=output.key, field="value", dtype=output.dtype),),
            deterministic=deterministic,
            notes=notes,
            compute=fn,
            output_key=output.key,
            output_shape=output.shape,
        )

    return decorate
