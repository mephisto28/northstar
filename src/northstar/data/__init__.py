"""Data contract layer: schema registry, request dataclass, loader Protocol."""

from __future__ import annotations

from northstar.data.loader import DataLoader, load_many
from northstar.data.request import DataRequest
from northstar.data.schemas import (
    DatasetSchema,
    FieldSchema,
    SchemaRegistry,
    global_registry,
)
from northstar.data.storage import DataArtifactResolver, StorageArtifact, StoragePaths
from northstar.data.validation import (
    validate_dtype,
    validate_panel_against_schema,
    validate_unique_index,
)
from northstar.data.write_meta import FactorSink, FileHasher, WriteMeta

__all__ = [
    "DataLoader",
    "DataRequest",
    "DataArtifactResolver",
    "DatasetSchema",
    "FactorSink",
    "FieldSchema",
    "FileHasher",
    "SchemaRegistry",
    "StorageArtifact",
    "StoragePaths",
    "WriteMeta",
    "global_registry",
    "load_many",
    "validate_dtype",
    "validate_panel_against_schema",
    "validate_unique_index",
]
