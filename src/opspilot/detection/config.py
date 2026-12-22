from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import Field

from opspilot.schemas.common import StrictModel


class Rule(StrictModel):
    signal: str
    feature: str
    absolute: float
    ratio: float
    high: float


class RobustFeature(StrictModel):
    feature: str
    min_scale: float = Field(gt=0)


class RobustConfig(StrictModel):
    z_threshold: float
    features: dict[str, RobustFeature]


class ForestConfig(StrictModel):
    n_estimators: int
    dev_quantile: float = Field(gt=0, lt=1)
    features: list[str]


class DetectionConfig(StrictModel):
    version: str
    window_seconds: int
    lateness_seconds: int
    min_requests: int
    min_coverage: float
    persistence_windows: int = Field(ge=1)
    recovery_windows: int = Field(ge=1)
    correlation_gap_seconds: int
    reopen_gap_seconds: int
    max_freshness_seconds: float
    rules: list[Rule]
    healthy_reference: dict[str, dict[str, float]]
    robust: RobustConfig
    isolation_forest: ForestConfig


@lru_cache(maxsize=4)
def load_detection_config(path: str | Path) -> DetectionConfig:
    return DetectionConfig.model_validate(yaml.safe_load(Path(path).read_text(encoding="utf-8")))
