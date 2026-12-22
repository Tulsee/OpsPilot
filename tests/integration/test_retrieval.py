import shutil

import pytest
from sqlalchemy import select

from opspilot.knowledge.config import load_retrieval_config
from opspilot.knowledge.embed import HashEmbedder
from opspilot.knowledge.index import KnowledgeIndex
from opspilot.storage import models as m
from opspilot.storage.db import session_scope
from opspilot.timeutil import parse_iso

AS_OF = parse_iso("2026-12-01T10:00:00Z")
CFG = load_retrieval_config("configs/retrieval.yaml")


@pytest.fixture
def index(engine, tmp_path):
    k = KnowledgeIndex(engine, tmp_path / "index", HashEmbedder(), CFG)
    k.build("knowledge")
    yield k
    k.close()


def docs(result):
    return [h.doc_id for h in result.hits]


def test_exact_code_and_paraphrase_both_find_the_runbook(index):
    exact = index.search("POOL_WAIT_TIMEOUT", ["orders"], AS_OF)
    assert exact.hits[0].doc_id == "runbook-db-pool" and exact.hits[0].revision == 3
    para = index.search("waiting to acquire a storage connection slows requests", ["orders"], AS_OF)
    assert "runbook-db-pool" in docs(para)


@pytest.mark.parametrize("mode", ["bm25", "dense", "hybrid"])
def test_ineligible_documents_never_appear(index, mode):
    cfg = 50
    r = index.search(
        "orders pool restart cache POOL_WAIT_TIMEOUT latency",
        ["orders"],
        AS_OF,
        mode=mode,
        top_k=cfg,
    )
    seen = {(h.doc_id, h.revision) for h in r.hits}
    assert ("runbook-db-pool", 2) not in seen  # superseded
    assert not {d for d, _ in seen} & {
        "runbook-orders-fast-restart",  # expired
        "runbook-cache-layer",  # draft
        "runbook-pool-autotune",  # not yet valid
        "runbook-payment-limits",  # other service
    }
    assert seen


def test_history_uses_the_revision_valid_at_the_cutoff(index):
    r = index.search("POOL_WAIT_TIMEOUT", ["orders"], parse_iso("2026-05-01T00:00:00Z"), top_k=50)
    assert ("runbook-db-pool", 2) in {(h.doc_id, h.revision) for h in r.hits}
    assert ("runbook-db-pool", 3) not in {(h.doc_id, h.revision) for h in r.hits}


def test_unchanged_corpus_is_idempotent_and_changes_make_a_new_version(index, engine, tmp_path):
    first = index.version
    assert index.build("knowledge") == first
    corpus = tmp_path / "k"
    shutil.copytree("knowledge", corpus)
    f = corpus / "runbooks" / "runbook-queueing.md"
    f.write_text(f.read_text().replace("revision: 1", "revision: 2").replace("grows", "increases"))
    second = index.build(corpus)
    assert second != first
    with session_scope(engine) as s:
        rows = {v.version: v.active for v in s.scalars(select(m.IndexVersion))}
    assert rows == {first: False, second: True}


def test_citation_resolves_to_exact_stored_excerpt(index, engine):
    hit = index.search("slow query statement duration", ["orders"], AS_OF).hits[0]
    with session_scope(engine) as s:
        row = s.get(m.DocumentChunk, (hit.chunk_id, index.version))
    assert row.text == hit.text and row.content_hash == hit.content_hash


def test_dense_failure_degrades_to_lexical(index, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("vector store down")

    monkeypatch.setattr(index, "_dense", boom)
    r = index.search("POOL_WAIT_TIMEOUT", ["orders"], AS_OF)
    assert r.degraded == ["dense_unavailable"]
    assert r.hits[0].doc_id == "runbook-db-pool"


def test_no_lexical_match_and_no_vectors_returns_nothing(engine, tmp_path):
    k = KnowledgeIndex(engine, tmp_path / "i2", None, CFG)
    k.build("knowledge")
    r = k.search("zzzz qqqq", ["orders"], AS_OF)
    assert r.hits == [] and "dense_unavailable" in r.degraded


def test_index_reopens_from_disk(index, engine, tmp_path):
    version = index.version
    index.close()
    again = KnowledgeIndex(engine, tmp_path / "index", HashEmbedder(), CFG)
    assert again.version == version
    assert again.search("POOL_WAIT_TIMEOUT", ["orders"], AS_OF).degraded == []
    again.close()
