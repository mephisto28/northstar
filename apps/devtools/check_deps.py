#!/usr/bin/env python
"""Forbid ``import adapters`` anywhere inside ``src/northstar/``.

Per the architecture contract, the business inner core must never depend on
adapters; storage / DB access is injected from ``apps``. This devtool enforces
that with a simple AST scan.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

_HERE = __file__
_PROJECT_ROOT = Path(_HERE).resolve().parents[2]
_SRC_ROOT = _PROJECT_ROOT / "src" / "northstar"


def _violating_files(root: Path) -> list[tuple[Path, int]]:
    out: list[tuple[Path, int]] = []
    for path in root.rglob("*.py"):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "adapters" or alias.name.startswith("adapters."):
                        out.append((path, node.lineno))
            elif isinstance(node, ast.ImportFrom):
                if node.module and (
                    node.module == "adapters" or node.module.startswith("adapters.")
                ):
                    out.append((path, node.lineno))
    return out


def main(argv: list[str] | None = None) -> int:
    violations = _violating_files(_SRC_ROOT)
    if violations:
        print("FAIL: src/northstar must not import from adapters/", file=sys.stderr)
        for p, line in violations:
            print(f"  {p.relative_to(_PROJECT_ROOT)}:{line}", file=sys.stderr)
        return 1
    print("OK: no adapter imports inside src/northstar/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
