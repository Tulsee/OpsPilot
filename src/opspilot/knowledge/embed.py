"""CPU embeddings with an on-disk cache keyed by model and text hash."""

from __future__ import annotations

import hashlib
import math
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from opspilot.knowledge.lexical import tokenize


class Embedder(Protocol):
    name: str

    @property
    def dimension(self) -> int: ...

    def load(self) -> Any: ...

    def encode(self, texts: Sequence[str]) -> list[list[float]]: ...


class HashEmbedder:
    """Deterministic feature hashing. For tests and offline smoke runs, not semantic search."""

    name, dimension = "hash-256", 256

    def load(self) -> None:
        """Nothing to load."""

    def encode(self, texts: Sequence[str]) -> list[list[float]]:
        out = []
        for text in texts:
            v = [0.0] * self.dimension
            for tok in tokenize(text):
                h = int.from_bytes(hashlib.blake2b(tok.encode(), digest_size=8).digest(), "big")
                v[h % self.dimension] += 1.0
            norm = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / norm for x in v])
        return out


class SentenceTransformerEmbedder:
    def __init__(self, model: str, device: str, cache_dir: Path) -> None:
        self.name, self.device, self.cache_dir = model, device, cache_dir
        self._model: Any = None
        self._dimension: int | None = None

    def load(self) -> Any:
        if self._model is None:
            from sentence_transformers import SentenceTransformer

            try:
                self._model = SentenceTransformer(
                    self.name, device=self.device, local_files_only=True
                )
            except Exception:  # first use: fetch the weights once
                self._model = SentenceTransformer(self.name, device=self.device)
        return self._model

    @property
    def dimension(self) -> int:
        if self._dimension is None:
            self._dimension = len(self.encode(["dimension probe"])[0])
        return self._dimension

    def _path(self, text: str) -> Path:
        return self.cache_dir / f"{hashlib.sha256(f'{self.name}|{text}'.encode()).hexdigest()}.npy"

    def encode(self, texts: Sequence[str]) -> list[list[float]]:
        missing = [t for t in dict.fromkeys(texts) if not self._path(t).exists()]
        if missing:
            model = self.load()
            for t in missing:
                if len(model.tokenizer.encode(t)) > model.max_seq_length:
                    raise ValueError("text exceeds the embedding model input limit")
            vectors = model.encode(
                missing, batch_size=16, normalize_embeddings=True, show_progress_bar=False
            )
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            for t, v in zip(missing, vectors, strict=True):
                np.save(self._path(t), np.asarray(v, dtype=np.float32), allow_pickle=False)
        return [np.load(self._path(t), allow_pickle=False).tolist() for t in texts]
