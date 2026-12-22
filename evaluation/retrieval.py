"""R1-R4 retrieval comparison at document level (chunks are deduplicated to their document)."""

from __future__ import annotations

import argparse
import json
import statistics
import tempfile
import time
from pathlib import Path
from typing import Any

import yaml

from evaluation.metrics import ndcg_at_k, percentile, recall_at_k, reciprocal_rank
from opspilot.knowledge.config import load_retrieval_config
from opspilot.knowledge.embed import SentenceTransformerEmbedder
from opspilot.knowledge.index import KnowledgeIndex, Mode
from opspilot.knowledge.rerank import CrossEncoderReranker
from opspilot.settings import Settings
from opspilot.storage.db import create_db_engine, migrate

QUERY_FILE = Path(__file__).parent / "retrieval_queries.yaml"
VARIANTS: dict[str, tuple[Mode, bool]] = {
    "R1_bm25": ("bm25", False),
    "R2_dense": ("dense", False),
    "R3_hybrid": ("hybrid", False),
    "R4_hybrid_rerank": ("hybrid", True),
}


def evaluate(split: str, out: Path, rerank: bool = True) -> dict[str, Any]:
    doc = yaml.safe_load(QUERY_FILE.read_text(encoding="utf-8"))
    queries = [q for q in doc["queries"] if q["split"] == split]
    st = Settings()
    cfg = load_retrieval_config(st.config_dir / "retrieval.yaml")
    rows, summary = [], {}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        url = f"sqlite:///{Path(tmp).as_posix()}/k.db"
        migrate(url)
        engine = create_db_engine(url)
        embedder = SentenceTransformerEmbedder(
            st.embedding_model, st.embedding_device, st.index_dir / "embeddings"
        )
        index = KnowledgeIndex(engine, Path(tmp) / "index", embedder, cfg)
        index.build(st.knowledge_dir)
        embedder.encode([q["text"] for q in queries])  # latency below excludes model loading
        reranker = CrossEncoderReranker(cfg.rerank_model)
        if rerank:
            reranker.score("warm up", ["text"])
        for name, (mode, use_rerank) in VARIANTS.items():
            if use_rerank and not rerank:
                continue
            index.reranker = reranker if use_rerank else None
            for q in queries:
                t = time.perf_counter()
                hits = index.search(q["text"], q["services"], doc["as_of"], mode, top_k=20).hits
                ms = (time.perf_counter() - t) * 1000
                ranked = list(dict.fromkeys(h.doc_id for h in hits))
                row = {
                    "variant": name,
                    "query": q["id"],
                    "kind": q["kind"],
                    "ranked": ranked[:10],
                    "ms": round(ms, 1),
                }
                if q["relevant"]:
                    row |= {
                        "recall5": recall_at_k(ranked, q["relevant"], 5),
                        "mrr10": reciprocal_rank(ranked, q["relevant"], 10),
                        "ndcg10": ndcg_at_k(ranked, q["relevant"], 10),
                    }
                rows.append(row)
            mine = [r for r in rows if r["variant"] == name]
            scored = [r for r in mine if "recall5" in r]
            summary[name] = {
                "queries": len(scored),
                **{
                    k: round(statistics.mean(r[k] for r in scored), 3)
                    for k in ("recall5", "mrr10", "ndcg10")
                },
                **{
                    f"recall5_{kind}": round(
                        statistics.mean(r["recall5"] for r in scored if r["kind"] == kind), 3
                    )
                    for kind in ("code", "paraphrase")
                },
                "p50_ms": round(percentile([r["ms"] for r in mine], 50), 1),
                "p95_ms": round(percentile([r["ms"] for r in mine], 95), 1),
                "no_answer_queries": len(mine) - len(scored),
            }
        index.close()
        engine.dispose()
    out.mkdir(parents=True, exist_ok=True)
    (out / f"retrieval_{split}.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    with (out / f"retrieval_ranks_{split}.jsonl").open("w", encoding="utf-8") as f:
        f.writelines(json.dumps(r) + "\n" for r in rows)
    return summary


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--split", choices=["dev", "test"], default="dev")
    p.add_argument("--out", type=Path, default=Path("artifacts/experiments/retrieval"))
    p.add_argument("--no-rerank", action="store_true")
    a = p.parse_args()
    for name, row in evaluate(a.split, a.out, not a.no_rerank).items():
        print(name, row)
