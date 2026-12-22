"""Versioned service catalog and declared dependency topology."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import model_validator

from opspilot.schemas.common import ServiceName, StrictModel, UtcDatetime
from opspilot.schemas.telemetry import METRICS


class ServiceEntry(StrictModel):
    id: ServiceName
    owner: str
    criticality: Literal["low", "medium", "high"]
    dependencies: list[ServiceName] = []
    expected_metrics: list[str] = []


class Catalog(StrictModel):
    topology_version: str
    valid_from: UtcDatetime
    environment: ServiceName
    services: list[ServiceEntry]

    @model_validator(mode="after")
    def _check(self) -> Catalog:
        ids = [s.id for s in self.services]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate service id")
        for s in self.services:
            if unknown := set(s.dependencies) - set(ids):
                raise ValueError(f"{s.id}: unknown dependencies {sorted(unknown)}")
            if unknown := set(s.expected_metrics) - set(METRICS):
                raise ValueError(f"{s.id}: unknown metrics {sorted(unknown)}")
        for s in self.services:
            self._depth(s.id, ())
        return self

    def _depth(self, service: str, seen: tuple[str, ...]) -> int:
        if service in seen:
            raise ValueError("dependency cycle")
        ups = [s.id for s in self.services if service in s.dependencies]
        return 1 + max((self._depth(u, (*seen, service)) for u in ups), default=-1)

    @property
    def ids(self) -> list[str]:
        return [s.id for s in self.services]

    def service(self, service_id: str) -> ServiceEntry:
        for s in self.services:
            if s.id == service_id:
                return s
        raise KeyError(service_id)

    def dependencies(self, service_id: str) -> list[str]:
        return list(self.service(service_id).dependencies)

    def dependents(self, service_id: str) -> list[str]:
        self.service(service_id)
        return [s.id for s in self.services if service_id in s.dependencies]

    def neighbours(self, service_id: str) -> set[str]:
        return {*self.dependencies(service_id), *self.dependents(service_id)}

    def downstream_depth(self, service_id: str) -> int:
        """Distance from an entry point; larger means further downstream."""
        self.service(service_id)
        return self._depth(service_id, ())


@lru_cache(maxsize=8)
def load_catalog(path: str | Path) -> Catalog:
    return Catalog.model_validate(yaml.safe_load(Path(path).read_text(encoding="utf-8")))
