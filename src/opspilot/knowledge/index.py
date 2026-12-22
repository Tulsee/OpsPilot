"""Versioned lexical + dense index with metadata filtering before ranking."""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from qdrant_client import QdrantClient
from qdrant_client import models as q
from sqlalchemy import Engine, select, update
from sqlalchemy.dialects.sqlite import insert

from opspilot.knowledge.chunk import Chunk, chunk_document
from opspilot.knowledge.config import RetrievalConfig
from opspilot.knowledge.documents import KnowledgeDocument, load_corpus
from opspilot.knowledge.embed import Embedder
from opspilot.knowledge.fusion import weighted_rrf
from opspilot.knowledge.lexical import bm25_rank
from opspilot.observability import METRICS
from opspilot.storage import models as m
from opspilot.storage.db import now_us, session_scope
from opspilot.timeutil import from_us, iso, to_us

log = logging.getLogger(__name__)
Mode = Literal["bm25", "dense", "rrf", "hybrid"]


@dataclass(frozen=True)
class Hit:
    chunk_id: str
    doc_id: str
    revision: int
    title: str
    section: str
    text: str
    content_hash: str
    source: str
    services: list[str]
    valid_from: str
    valid_until: str | None
    rank: int
    score: float
    sparse_rank: int | None
    dense_rank: int | None
    rerank_score: float | None = None


@dataclass
class SearchResult:
    query: str
    index_version: str | None
    eligible_chunks: int = 0
    hits: list[Hit] = field(default_factory=list)
    degraded: list[str] = field(default_factory=list)
    elapsed_ms: float = 0.0


class KnowledgeIndex:
    """Single owner of the embedded vector store; share one instance per process."""

    def __init__(
        self,
        engine: Engine,
        directory: Path,
        embedder: Embedder | None,
        cfg: RetrievalConfig,
        qdrant_url: str | None = None,
        reranker: Any = None,
    ) -> None:
        self.engine, self.directory, self.embedder, self.cfg = engine, directory, embedder, cfg
        self.qdrant_url, self.reranker = qdrant_url, reranker
        self._client: QdrantClient | None = None
        self._lock = threading.RLock()

    # -- lifecycle ----------------------------------------------------------

    def _store(self) -> QdrantClient:
        if self._client is None:
            if self.qdrant_url:
                self._client = QdrantClient(url=self.qdrant_url, timeout=5)
            else:
                self.directory.mkdir(parents=True, exist_ok=True)
                self._client = QdrantClient(
                    path=str(self.directory / "qdrant"), force_disable_check_same_thread=True
                )
        return self._client

    def close(self) -> None:
        with self._lock:
            if self._client is not None:
                self._client.close()
                self._client = None

    @property
    def version(self) -> str | None:
        with session_scope(self.engine) as s:
            return s.scalar(select(m.IndexVersion.version).where(m.IndexVersion.active))

    def warm_up(self) -> None:
        if self.embedder:
            self.embedder.load()

    # -- build --------------------------------------------------------------

    def build(self, *sources: str | Path) -> str:
        """Build a new version and activate it only after both branches validate."""
        docs = load_corpus(*sources)
        if not docs:
            raise ValueError("no documents found")
        model = self.embedder.name if self.embedder else "none"
        identity = json.dumps(
            [sorted(d.checksum for d in docs), self.cfg.chunk.model_dump(), model], sort_keys=True
        )
        version = "idx-" + hashlib.sha256(identity.encode()).hexdigest()[:16]
        with self._lock:
            with session_scope(self.engine) as s:
                existing = s.get(m.IndexVersion, version)
                if existing and existing.active:
                    return version
            c = self.cfg.chunk
            chunks = [x for d in docs for x in chunk_document(d, c.max_tokens, c.overlap_tokens)]
            if self.embedder:
                self._write_vectors(version, chunks)
            self._activate(version, docs, chunks, model)
        return version

    def _write_vectors(self, version: str, chunks: list[Chunk]) -> None:
        assert self.embedder is not None  # noqa: S101
        vectors = self.embedder.encode([f"{c.section}\n{c.text}" for c in chunks])
        client = self._store()
        if client.collection_exists(version):
            client.delete_collection(version)
        client.create_collection(
            version,
            vectors_config=q.VectorParams(size=len(vectors[0]), distance=q.Distance.COSINE),
        )
        client.upsert(
            version,
            [
                q.PointStruct(id=c.chunk_id, vector=v, payload={"doc_id": c.doc_id})
                for c, v in zip(chunks, vectors, strict=True)
            ],
        )
        if client.count(version).count != len(chunks):
            raise RuntimeError("vector index validation failed")

    def _activate(
        self, version: str, docs: list[KnowledgeDocument], chunks: list[Chunk], model: str
    ) -> None:
        with session_scope(self.engine) as s:
            for d in docs:
                x = d.meta
                values = {
                    "title": d.title, "kind": d.kind, "status": x.status, "services": x.services,
                    "published_us": to_us(x.published_at), "valid_from_us": to_us(x.valid_from),
                    "valid_until_us": to_us(x.valid_until) if x.valid_until else None,
                    "owner": x.owner, "source": x.source, "checksum": d.checksum,
                }  # fmt: skip
                s.execute(
                    insert(m.Document)
                    .values(doc_id=x.doc_id, revision=x.revision, **values)
                    .on_conflict_do_update(index_elements=["doc_id", "revision"], set_=values)
                )
            for c in chunks:
                s.execute(
                    insert(m.DocumentChunk)
                    .values(
                        chunk_id=c.chunk_id, index_version=version, doc_id=c.doc_id,
                        revision=c.revision, section=c.section, text=c.text,
                        content_hash=c.content_hash,
                    )
                    .on_conflict_do_nothing()
                )  # fmt: skip
            s.execute(update(m.IndexVersion).values(active=False))
            s.merge(
                m.IndexVersion(
                    version=version, active=True, created_us=now_us(),
                    manifest={
                        "embedding_model": model, "documents": len(docs), "chunks": len(chunks),
                        "chunk_hashes": {c.chunk_id: c.content_hash for c in chunks},
                    },
                )
            )  # fmt: skip

    # -- search -------------------------------------------------------------

    def _eligible(
        self, version: str, services: Sequence[str], as_of: datetime
    ) -> dict[str, tuple[m.DocumentChunk, m.Document]]:
        """Approved, published, in force at the cutoff, for these services, newest revision."""
        t = to_us(as_of)
        d, c = m.Document, m.DocumentChunk
        with session_scope(self.engine) as s:
            rows = s.execute(
                select(c, d)
                .join(d, (d.doc_id == c.doc_id) & (d.revision == c.revision))
                .where(
                    c.index_version == version, d.status == "approved", d.published_us <= t,
                    d.valid_from_us <= t, (d.valid_until_us.is_(None)) | (d.valid_until_us > t),
                )
            ).all()  # fmt: skip
        wanted = set(services)
        rows = [r for r in rows if not r[1].services or wanted & set(r[1].services)]
        newest: dict[str, int] = {}
        for _, doc in rows:
            newest[doc.doc_id] = max(doc.revision, newest.get(doc.doc_id, 0))
        return {x.chunk_id: (x, doc) for x, doc in rows if doc.revision == newest[doc.doc_id]}

    def _dense(self, version: str, query: str, ids: list[str], limit: int) -> list[str]:
        if self.embedder is None:
            raise RuntimeError("no embedding model configured")
        vector = self.embedder.encode([query[:800]])[0]
        points = (
            self._store()
            .query_points(
                version, query=vector, limit=limit,
                query_filter=q.Filter(must=[q.HasIdCondition(has_id=list(ids))]),
            )
            .points
        )  # fmt: skip
        return [str(p.id) for p in points]

    def search(
        self,
        query: str,
        services: Sequence[str],
        as_of: datetime,
        mode: Mode = "hybrid",
        top_k: int | None = None,
    ) -> SearchResult:
        started = time.perf_counter()
        version = self.version
        result = SearchResult(query, version)
        if version is None:
            result.degraded.append("no_active_index")
            return result
        eligible = self._eligible(version, services, as_of)
        result.eligible_chunks = len(eligible)
        limit = max(self.cfg.candidates, top_k or 0)
        sparse: list[str] = []
        dense: list[str] = []
        if mode != "dense":
            texts = {i: f"{d.title} {c.section} {c.text}" for i, (c, d) in eligible.items()}
            sparse = [i for i, _ in bm25_rank(query, texts, limit)]
        if mode != "bm25" and eligible:
            try:
                with self._lock:
                    dense = self._dense(version, query, list(eligible), limit)
            except Exception as exc:
                log.warning("dense retrieval unavailable: %s", type(exc).__name__)
                result.degraded.append("dense_unavailable")
        equal = mode == "rrf"
        fused = weighted_rrf(
            dense, sparse, self.cfg.rrf_k,
            0.5 if equal else self.cfg.dense_weight, 0.5 if equal else self.cfg.sparse_weight,
        )  # fmt: skip
        rerank: dict[str, float] = {}
        if self.reranker and mode == "hybrid":
            head = [i for i, _ in fused[: self.cfg.rerank_candidates]]
            try:
                with METRICS.rerank_seconds.time():
                    scores = self.reranker.score(query, [eligible[i][0].text for i in head])
                rerank = dict(zip(head, scores, strict=True))
                fused = sorted(
                    fused, key=lambda x: (x[0] not in rerank, -rerank.get(x[0], 0), -x[1], x[0])
                )
            except Exception as exc:
                log.warning("reranker unavailable: %s", type(exc).__name__)
                result.degraded.append("reranker_unavailable")
        for rank, (i, score) in enumerate(fused[: top_k or self.cfg.top_k], start=1):
            c, d = eligible[i]
            result.hits.append(
                Hit(
                    i, c.doc_id, c.revision, d.title, c.section, c.text, c.content_hash, d.source,
                    list(d.services), iso(from_us(d.valid_from_us)),
                    iso(from_us(d.valid_until_us)) if d.valid_until_us else None, rank,
                    round(score, 6), sparse.index(i) + 1 if i in sparse else None,
                    dense.index(i) + 1 if i in dense else None, rerank.get(i),
                )
            )  # fmt: skip
        METRICS.retrieval_seconds.labels(mode).observe(time.perf_counter() - started)
        METRICS.retrieval_candidates.observe(len(eligible))
        result.elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
        return result
