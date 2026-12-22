"""Optional CPU cross-encoder. Scores are relevance signals, not diagnostic confidence."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any


class CrossEncoderReranker:
    def __init__(self, model: str, device: str = "cpu") -> None:
        self.name, self.device = model, device
        self._model: Any = None

    def score(self, query: str, texts: Sequence[str]) -> list[float]:
        if self._model is None:
            from sentence_transformers import CrossEncoder

            self._model = CrossEncoder(self.name, device=self.device)
        return [float(x) for x in self._model.predict([(query, t) for t in texts])]
