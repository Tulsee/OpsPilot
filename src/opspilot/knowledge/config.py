from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import Field

from opspilot.schemas.common import StrictModel


class ChunkConfig(StrictModel):
    max_tokens: int = Field(ge=50, le=230)
    overlap_tokens: int = Field(ge=0, le=60)


class RetrievalConfig(StrictModel):
    version: str
    chunk: ChunkConfig
    candidates: int = Field(ge=1, le=100)
    rrf_k: int = Field(ge=1)
    dense_weight: float = Field(ge=0)
    sparse_weight: float = Field(ge=0)
    rerank: bool
    rerank_model: str
    rerank_candidates: int = Field(ge=1, le=20)
    top_k: int = Field(ge=1, le=10)


@lru_cache(maxsize=4)
def load_retrieval_config(path: str | Path) -> RetrievalConfig:
    return RetrievalConfig.model_validate(yaml.safe_load(Path(path).read_text(encoding="utf-8")))
