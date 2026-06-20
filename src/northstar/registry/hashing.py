"""Content hashing.

``compute_function_content_hash`` builds a stable hash from a function's AST,
its declared inputs, and its version. Comments and docstrings are explicitly
stripped to allow non-semantic edits (per §9 verification: "modify a comment,
content_hash unchanged").
"""

from __future__ import annotations

import ast
import hashlib
import inspect
import textwrap
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any


def sha256_hex(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _strip_docstrings(tree: ast.AST) -> ast.AST:
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Module)):
            body = list(node.body)
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                if isinstance(body[0].value.value, str):
                    node.body = body[1:] or [ast.Pass()]
    return tree


def _normalize_function_name(tree: ast.AST) -> ast.AST:
    """Replace top-level function name with a sentinel so renames don't affect hash.

    Two functions with identical bodies but different names should hash to the
    same value; the name is part of the manifest, not the compute identity.
    """
    if isinstance(tree, ast.Module):
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                node.name = "_compute"
    return tree


def _normalize_ast(source: str) -> str:
    """Return a deterministic textual representation of source (AST-normalized)."""
    tree = ast.parse(textwrap.dedent(source))
    tree = _strip_docstrings(tree)
    tree = _normalize_function_name(tree)
    return ast.dump(tree, annotate_fields=True, include_attributes=False)


def compute_function_content_hash(
    fn: Callable[..., Any],
    *,
    version: str,
    dep_signatures: Iterable[str] = (),
    extra: Iterable[str] = (),
) -> str:
    """Hash a function's normalized AST + version + dep lockset.

    ``dep_signatures`` should be already-canonicalized strings (e.g.
    ``"stock.1d.ofi_impact.expected@1.0:window=20"``) — the manifest layer builds
    them. ``extra`` is for additional knobs like ``deterministic=True``.
    """
    source = inspect.getsource(fn)
    normalized = _normalize_ast(source)
    payload = "\n".join(
        [
            f"version={version}",
            *sorted(dep_signatures),
            *sorted(extra),
            normalized,
        ]
    )
    return sha256_hex(payload.encode("utf-8"))


def file_content_hash(path: Path, *, block_size: int = 1 << 16) -> str:
    """SHA-256 of a file's bytes, with a fixed block size for reproducibility."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(block_size), b""):
            h.update(block)
    return h.hexdigest()
