from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence


def weighted_rrf(
    dense_ids: Sequence[str],
    sparse_ids: Sequence[str],
    k: int = 60,
    wd: float = 0.5,
    ws: float = 0.5,
) -> list[tuple[str, float]]:
    """Weighted reciprocal rank fusion. Ranks start at 1 and an absent rank adds nothing."""
    scores: dict[str, float] = defaultdict(float)
    for ids, weight in ((dense_ids, wd), (sparse_ids, ws)):
        seen: set[str] = set()
        for rank, chunk_id in enumerate(ids, start=1):
            if chunk_id not in seen:
                scores[chunk_id] += weight / (k + rank)
                seen.add(chunk_id)
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))
