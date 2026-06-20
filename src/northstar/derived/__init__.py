"""Derived job framework: ``@derived`` decorator, manifest, runner, sink."""

from __future__ import annotations

from northstar.derived.decorator import derived
from northstar.derived.runner import DerivedRunner, DerivedStepResult
from northstar.derived.sink import DerivedSink, InMemoryDerivedSink

__all__ = [
    "DerivedRunner",
    "DerivedSink",
    "DerivedStepResult",
    "InMemoryDerivedSink",
    "derived",
]
