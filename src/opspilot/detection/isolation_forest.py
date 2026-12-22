"""Detector C: per-service Isolation Forest fitted on healthy training windows only."""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import sklearn
from sklearn.ensemble import IsolationForest
from sklearn.impute import SimpleImputer
from sklearn.pipeline import Pipeline

from opspilot.detection.config import DetectionConfig
from opspilot.detection.features import FEATURE_VERSION, FeatureRow
from opspilot.detection.rules import Finding, enough_data
from opspilot.ingestion.manifest import sha256_file


class IsolationForestDetector:
    version = "iforest-1"

    def __init__(
        self,
        models: dict[str, Pipeline],
        columns: dict[str, list[str]],
        threshold: dict[str, float],
        cfg: DetectionConfig,
        metadata: dict[str, Any],
    ) -> None:
        self.models, self.columns, self.threshold = models, columns, threshold
        self.cfg, self.metadata = cfg, metadata

    @classmethod
    def fit(
        cls,
        healthy_train: Sequence[FeatureRow],
        healthy_dev: Sequence[FeatureRow],
        cfg: DetectionConfig,
        seed: int,
        data_digest: str,
    ) -> IsolationForestDetector:
        spec = cfg.isolation_forest
        by_service: dict[str, list[FeatureRow]] = defaultdict(list)
        dev: dict[str, list[FeatureRow]] = defaultdict(list)
        for source, target in ((healthy_train, by_service), (healthy_dev, dev)):
            for row in source:
                if enough_data(row, cfg):
                    target[row.service].append(row)
        models, columns, threshold = {}, {}, {}
        for service, rows in by_service.items():
            # a stream the service never emits (payments has no pool) is dropped, not imputed
            cols = [c for c in spec.features if any(r.get(c) is not None for r in rows)]
            pipe = Pipeline(
                [
                    ("imputer", SimpleImputer(strategy="median", add_indicator=True)),
                    ("forest", IsolationForest(n_estimators=spec.n_estimators, random_state=seed)),
                ]
            )
            pipe.fit(cls._matrix(rows, cols))
            models[service], columns[service] = pipe, cols
            calibration = dev[service] or rows
            scores = -pipe.score_samples(cls._matrix(calibration, cols))
            threshold[service] = float(np.quantile(scores, spec.dev_quantile))
        metadata = {
            "version": cls.version,
            "feature_version": FEATURE_VERSION,
            "seed": seed,
            "data_digest": data_digest,
            "sklearn": sklearn.__version__,
            "train_windows": {k: len(v) for k, v in by_service.items()},
            "dev_windows": {k: len(v) for k, v in dev.items()},
        }
        return cls(models, columns, threshold, cfg, metadata)

    @staticmethod
    def _matrix(rows: Sequence[FeatureRow], cols: list[str]) -> np.ndarray:
        return np.array(
            [[np.nan if (v := r.get(c)) is None else v for c in cols] for r in rows], dtype=float
        )

    def score(self, row: FeatureRow) -> float:
        """Higher is more anomalous. This is not a probability."""
        model = self.models[row.service]
        return float(-model.score_samples(self._matrix([row], self.columns[row.service]))[0])

    def detect(self, row: FeatureRow) -> list[Finding]:
        if row.service not in self.models or not enough_data(row, self.cfg):
            return []
        score, limit = self.score(row), self.threshold[row.service]
        if score <= limit:
            return []
        return [
            Finding(row, "multivariate_anomaly", "isolation_forest_score", score, score, limit,
                    "medium", "application", self.version)
        ]  # fmt: skip

    def save(self, root: Path) -> Path:
        out = root / self.version
        out.mkdir(parents=True, exist_ok=True)
        joblib.dump({"models": self.models, "columns": self.columns}, out / "model.joblib")
        doc = {
            **self.metadata,
            "threshold": self.threshold,
            "config": self.cfg.model_dump(),
            "sha256": sha256_file(out / "model.joblib"),
        }
        (out / "metadata.json").write_text(json.dumps(doc, indent=2), encoding="utf-8")
        return out

    @classmethod
    def load(cls, path: Path) -> IsolationForestDetector:
        """Load a locally trained artifact. joblib can execute code, so the hash is checked first."""
        doc = json.loads((path / "metadata.json").read_text(encoding="utf-8"))
        if sha256_file(path / "model.joblib") != doc["sha256"]:
            raise ValueError("model artifact hash mismatch")
        if doc["sklearn"] != sklearn.__version__:
            raise ValueError("model was trained with a different scikit-learn version; retrain it")
        blob = joblib.load(path / "model.joblib")
        cfg = DetectionConfig.model_validate(doc["config"])
        return cls(blob["models"], blob["columns"], doc["threshold"], cfg, doc)


class CombinedDetector:
    """D4: union of member findings."""

    def __init__(self, members: Sequence[Any]) -> None:
        self.members = list(members)
        self.version = "+".join(x.version for x in members)

    def detect(self, row: FeatureRow) -> list[Finding]:
        return [f for d in self.members for f in d.detect(row)]
