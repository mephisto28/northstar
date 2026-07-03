"""Style factor subpackage.

Style factors reuse the factor dependency machinery (``needs_intraday`` /
``needs_daily`` / ``needs_factor`` resolved by ``ContextBuilder``) but emit a
multi-field daily ``DailyRow (F, N)`` — the same shape a ``@derived`` job
produces — written into a per-family daily table. Grouping them under this
package (and tagging their manifests with ``category="style"``) keeps style
factors separable from ordinary single-field ``@factor`` outputs.
"""

from __future__ import annotations

from northstar.factors.style.decorator import style_factor

__all__ = ["style_factor"]
