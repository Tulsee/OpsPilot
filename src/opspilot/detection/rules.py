"""Detector A: transparent thresholds, plus the findings contract shared by every detector."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from opspilot.detection.config import DetectionConfig
from opspilot.detection.features import FeatureRow


@dataclass(frozen=True)
class Finding:
    row: FeatureRow
    signal: str
    metric: str
    value: float | None
    score: float | None
    threshold: float
    severity: str
    family: str  # application | quality
    detector_version: str


class Detector(Protocol):
    version: str

    def detect(self, row: FeatureRow) -> list[Finding]: ...


def enough_data(row: FeatureRow, cfg: DetectionConfig) -> bool:
    return (row.get("coverage") or 0) >= cfg.min_coverage and (
        row.get("request_count") or 0
    ) >= cfg.min_requests


class RuleDetector:
    def __init__(self, cfg: DetectionConfig) -> None:
        self.cfg, self.version = cfg, f"rules-{cfg.version}"

    def detect(self, row: FeatureRow) -> list[Finding]:
        cfg = self.cfg
        freshness = row.get("freshness_seconds")
        if freshness is None or freshness > cfg.max_freshness_seconds:
            limit = cfg.max_freshness_seconds
            return [
                Finding(row, "telemetry_missing", "freshness_seconds", freshness, freshness, limit,
                        "low", "quality", self.version)
            ]  # fmt: skip
        if not enough_data(row, cfg):
            return []
        out = []
        for r in cfg.rules:
            value = row.get(r.feature)
            reference = cfg.healthy_reference.get(row.service, {}).get(r.feature, 0.0)
            threshold = max(r.absolute, r.ratio * reference)
            if value is not None and value > threshold:
                severity = "high" if value > r.high else "medium"
                out.append(
                    Finding(row, r.signal, r.feature, value, value, threshold, severity,
                            "application", self.version)
                )  # fmt: skip
        return out
