"""Streaming readers for replay files. Nothing loads a whole file into memory."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Protocol

import pyarrow.parquet as pq

MAX_LINE_BYTES = 64 * 1024


class BadRecord(ValueError):
    """Carries a reason code only, never the original content."""


class Adapter(Protocol):
    def records(self) -> Iterator[dict[str, Any] | BadRecord]: ...


class JsonlAdapter:
    def __init__(self, path: Path) -> None:
        self.path = path

    def records(self) -> Iterator[dict[str, Any] | BadRecord]:
        with self.path.open("rb") as f:
            while line := f.readline(MAX_LINE_BYTES + 1):
                if len(line) > MAX_LINE_BYTES:
                    while line and not line.endswith(b"\n"):
                        line = f.readline(MAX_LINE_BYTES)
                    yield BadRecord("line_too_long")
                    continue
                if not line.strip():
                    continue
                try:
                    doc = json.loads(line)
                except ValueError:
                    yield BadRecord("invalid_json")
                    continue
                yield doc if isinstance(doc, dict) else BadRecord("not_an_object")


class ParquetAdapter:
    def __init__(self, path: Path) -> None:
        self.path = path

    def records(self) -> Iterator[dict[str, Any] | BadRecord]:
        with pq.ParquetFile(self.path) as file:
            for batch in file.iter_batches(batch_size=2000):
                for row in batch.to_pylist():
                    if isinstance(row.get("labels"), str):
                        try:
                            row["labels"] = json.loads(row["labels"])
                        except ValueError:
                            yield BadRecord("invalid_labels")
                            continue
                    if row.get("bucket_le") != row.get("bucket_le"):  # NaN means "not a bucket"
                        row["bucket_le"] = None
                    yield row


def open_adapter(path: Path) -> Adapter:
    return ParquetAdapter(path) if path.suffix == ".parquet" else JsonlAdapter(path)
