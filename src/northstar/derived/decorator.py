"""``@derived`` decorator.

The decorator parses the function signature against the declared ``inputs``,
builds a ``DerivedManifest`` with a content hash, and returns the manifest. The
original function is stashed on ``manifest.compute`` so the runner can call it.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable, Sequence
from typing import Any

from northstar.core.domain import DatasetKey
from northstar.core.errors import SchemaViolationError
from northstar.factors.deps import IntradayDep
from northstar.registry.hashing import compute_function_content_hash
from northstar.registry.manifest import DepRef, DerivedManifest, FieldRef

DerivedFn = Callable[..., Any]


def derived(
    *,
    name: str,
    version: str,
    inputs: Sequence[IntradayDep],
    fields: tuple[str, ...],
    deterministic: bool = True,
    notes: str = "",
) -> Callable[[DerivedFn], DerivedManifest]:
    """Decorate a compute function into a ``DerivedManifest``.

    Notes
    -----
    * ``inputs`` currently must be ``IntradayDep`` (no second-order derived).
    * ``fields`` lists the output fields; they're matched against the
      registered schema at runner setup time.
    * ``deterministic=True`` triggers an AST check banning numba ``parallel=True``
      decorations (basic substring scan; not perfect, but cheap and effective).
    """
    if not fields:
        raise SchemaViolationError(f"derived {name!r}: fields must be non-empty")
    output_key = DatasetKey(name)
    if output_key.field_name is not None:
        raise SchemaViolationError(
            f"derived name must be namespace-level (3 segments), got {name}"
        )

    def decorate(fn: DerivedFn) -> DerivedManifest:
        sig = inspect.signature(fn)
        # Validate positional bindings: each input's binding name must appear as
        # a positional-or-keyword parameter.
        param_names = [p.name for p in sig.parameters.values() if p.kind != p.VAR_KEYWORD]
        for dep in inputs:
            if dep.binding_name() not in param_names:
                raise SchemaViolationError(
                    f"derived {name!r}: input {dep.binding_name()!r} not in signature"
                )
        if deterministic:
            src = inspect.getsource(fn)
            if "parallel=True" in src:
                raise SchemaViolationError(
                    f"derived {name!r}: deterministic=True forbids parallel=True kernels"
                )
        deps = tuple(
            DepRef(
                kind="intraday",
                key=dep.key.name,
                version="0.0",  # raw inputs are unversioned; pinned to 0.0 sentinel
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
            ),
        )
        outputs_schema = tuple(
            FieldRef(key=output_key, field=f, dtype="float64") for f in fields
        )
        return DerivedManifest(
            kind="derived",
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
        )

    return decorate
