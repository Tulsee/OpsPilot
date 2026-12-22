"""Detector B: per-service median/MAD deviation, upper tail."""

from __future__ import annotations

import statistics
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

from opspilot.detection.config import DetectionConfig
from opspilot.detection.features import FeatureRow
from opspilot.detection.rules import Finding, enough_data


@dataclass(frozen=True)
class Reference:
    median: float
    mad: float


class RobustDetector:
    version = "robust-1"

    def __init__(self, reference: dict[str, dict[str, Reference]], cfg: DetectionConfig) -> None:
        self.reference, self.cfg = reference, cfg

    @classmethod
    def fit(cls, healthy: Sequence[FeatureRow], cfg: DetectionConfig) -> RobustDetector:
        values: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
        for row in healthy:
            for spec in cfg.robust.features.values():
                if (v := row.get(spec.feature)) is not None:
                    values[row.service][spec.feature].append(v)
        reference: dict[str, dict[str, Reference]] = {}
        for service, feats in values.items():
            reference[service] = {}
            for name, xs in feats.items():
                med = statistics.median(xs)
                reference[service][name] = Reference(
                    med, statistics.median(abs(x - med) for x in xs)
                )
        return cls(reference, cfg)

    def z(self, row: FeatureRow, feature: str, min_scale: float) -> float | None:
        value, ref = row.get(feature), self.reference.get(row.service, {}).get(feature)
        if value is None or ref is None:
            return None
        return 0.6745 * (value - ref.median) / max(ref.mad, min_scale)

    def detect(self, row: FeatureRow) -> list[Finding]:
        if not enough_data(row, self.cfg):
            return []
        limit = self.cfg.robust.z_threshold
        out = []
        for signal, spec in self.cfg.robust.features.items():
            z = self.z(row, spec.feature, spec.min_scale)
            if z is not None and z > limit:
                out.append(
                    Finding(row, signal, spec.feature, row.get(spec.feature), round(z, 2), limit,
                            "high" if z > 4 * limit else "medium", "application", self.version)
                )  # fmt: skip
        return out
