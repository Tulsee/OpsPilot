"""Composition root: one engine, index, checkpointer and worker per process."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver
from sqlalchemy import func, select

from opspilot.agent.graph import build_graph
from opspilot.agent.llm import OllamaProvider, Provider
from opspilot.agent.model import ModelAgent
from opspilot.agent.steps import InvestigationSteps
from opspilot.catalog import load_catalog
from opspilot.detection.config import load_detection_config
from opspilot.detection.features import FeatureRow
from opspilot.detection.replay import replay_run
from opspilot.detection.rules import RuleDetector
from opspilot.incidents.manager import IncidentManager
from opspilot.ingestion.live import LiveMonitor
from opspilot.ingestion.pipeline import IngestResult, ingest_manifest
from opspilot.ingestion.prometheus import PrometheusClient
from opspilot.ingestion.templates import LogTemplater
from opspilot.jobs.queue import JobQueue
from opspilot.jobs.worker import Worker
from opspilot.knowledge.config import load_retrieval_config
from opspilot.knowledge.embed import Embedder, HashEmbedder, SentenceTransformerEmbedder
from opspilot.knowledge.index import KnowledgeIndex
from opspilot.knowledge.rerank import CrossEncoderReranker
from opspilot.observability import METRICS
from opspilot.operations import require_space
from opspilot.settings import Settings
from opspilot.storage import models as m
from opspilot.storage.db import create_db_engine, migrate, session_scope
from opspilot.telemetry.repository import TelemetryRepository
from opspilot.tools.config import load_agent_config
from opspilot.verification.policy import load_policy


def _embedder(st: Settings) -> Embedder:
    if st.embedding_model == "hash":  # offline smoke runs only, not semantic search
        return HashEmbedder()
    cache = st.index_dir / "embeddings"
    return SentenceTransformerEmbedder(st.embedding_model, st.embedding_device, cache)


class Runtime:
    def __init__(
        self, settings: Settings, embedder: Embedder | None = None, provider: Provider | None = None
    ) -> None:
        st = self.settings = settings
        migrate(st.database_url)
        self.engine = create_db_engine(st.database_url)
        self.catalog = load_catalog(st.config_dir / "services.yaml")
        self.detection = load_detection_config(st.config_dir / "detection.yaml")
        self.agent_config = load_agent_config(st.config_dir / "agent.yaml")
        self.policy = load_policy(st.config_dir / "evidence_policy.yaml")
        retrieval = load_retrieval_config(st.config_dir / "retrieval.yaml")
        self.index = KnowledgeIndex(
            self.engine,
            st.index_dir,
            embedder or _embedder(st),
            retrieval,
            st.qdrant_url,
            CrossEncoderReranker(retrieval.rerank_model) if retrieval.rerank else None,
        )
        self.repo = TelemetryRepository(self.engine)
        self.incidents = IncidentManager(self.engine, self.catalog, self.detection)
        self.queue = JobQueue(self.engine, self.agent_config, st.max_queued_investigations)
        self.steps = InvestigationSteps(
            self.engine, self.catalog, self.index, self.agent_config, self.policy, None,
            max_tool_calls=st.max_tool_calls, max_rounds=st.max_agent_rounds,
            deadline_seconds=st.investigation_timeout_seconds, max_model_calls=st.max_llm_calls,
        )  # fmt: skip
        if st.llm_enabled:
            self.steps.model = ModelAgent(
                provider or OllamaProvider(st.ollama_base_url, st.ollama_model),
                self.agent_config, self.policy, self.steps.spend_model_call,
                self.steps.remaining_seconds, st.llm_context_tokens, st.llm_timeout_seconds,
            )  # fmt: skip
        self.live: LiveMonitor | None = None
        st.checkpoint_db.parent.mkdir(parents=True, exist_ok=True)
        self._checkpoints = sqlite3.connect(str(st.checkpoint_db), check_same_thread=False)
        self.graph = build_graph(self.steps, SqliteSaver(self._checkpoints))
        self.worker = Worker(self.queue, self.graph, self.index, st.knowledge_sources)

    def start_background(self) -> None:
        """Start the investigation worker and, when configured, live monitoring."""
        self.worker.start()
        if self.settings.prometheus_url:
            client = PrometheusClient(self.settings.prometheus_url, self.catalog)
            self.live = LiveMonitor(self.engine, self.catalog, self.detection, client)
            self.live.start()

    def ingest(self, manifest: Path) -> IngestResult:
        require_space(self.settings.data_root)
        templates = self.settings.model_dir / "templates.json"
        templater = LogTemplater.load(templates) if templates.exists() else None
        r = ingest_manifest(self.engine, manifest, self.settings.data_root, self.catalog, templater)
        METRICS.records.inc(r.inserted)
        METRICS.rejected.inc(sum(r.rejected.values()))
        return r

    def replay(self, run_id: str, rows: Sequence[FeatureRow] | None = None) -> list[str]:
        detectors = [RuleDetector(self.detection)]
        touched = replay_run(self.engine, self.catalog, run_id, detectors, self.detection, rows)
        METRICS.windows.inc(self._windows(run_id) // len(self.catalog.ids))
        return touched

    def _windows(self, run_id: str) -> int:
        with session_scope(self.engine) as s:
            q = select(func.count()).select_from(m.FeatureWindow)
            return s.scalar(q.where(m.FeatureWindow.run_id == run_id)) or 0

    def close(self) -> None:
        self.worker.stop()
        if self.live:
            self.live.stop()
        self.index.close()
        self._checkpoints.close()
        self.engine.dispose()
