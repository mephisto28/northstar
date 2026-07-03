"""Factor framework: declarative decorator + manifest + context-driven runner.

Top-level exports:
* ``@factor`` decorator → ``FactorManifest``.
* ``IntradayDep`` / ``DailyDep`` / ``FactorDep`` (re-exported from ``factors.deps``).
* ``FactorOutput`` (re-exported from ``factors.output``).
"""

from __future__ import annotations

from northstar.factors.decorator import factor
from northstar.factors.deps import DailyDep, FactorDep, IntradayDep
from northstar.factors.output import FactorOutput, StyleFactorOutput
from northstar.factors.style.decorator import style_factor

__all__ = [
    "DailyDep",
    "FactorDep",
    "FactorOutput",
    "IntradayDep",
    "StyleFactorOutput",
    "factor",
    "style_factor",
]
