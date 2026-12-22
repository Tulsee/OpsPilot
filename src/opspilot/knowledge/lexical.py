"""BM25 over the eligible subset. IDF therefore reflects eligible documents only."""

from __future__ import annotations

import re
from collections.abc import Mapping

from rank_bm25 import BM25Plus

_TOKEN = re.compile(r"[a-z0-9]+(?:[_.\-/][a-z0-9]+)*")
_STOP = frozenset(
    "a an and are as at be by for from has have in is it its of on or that the this to was were "
    "with not no can may".split()
)


def _stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if len(word) > len(suffix) + 3 and word.endswith(suffix) and word.isalpha():
            return word[: -len(suffix)]
    return word


def tokenize(text: str) -> list[str]:
    """Lowercase, keep exact technical identifiers, and also index their useful parts."""
    out: list[str] = []
    for token in _TOKEN.findall(text.lower()):
        parts = re.split(r"[_.\-/]", token)
        for t in [token, *parts] if len(parts) > 1 else [token]:
            if t not in _STOP and len(t) > 1:
                out.append(t)
                if (stem := _stem(t)) != t:
                    out.append(stem)
    return out


def bm25_rank(query: str, texts: Mapping[str, str], limit: int) -> list[tuple[str, float]]:
    wanted = set(tokenize(query))
    if not texts or not wanted:
        return []
    ids = sorted(texts)
    corpus = [tokenize(texts[i]) for i in ids]
    scores = BM25Plus(corpus).get_scores(list(wanted))
    hits = [
        (i, float(s)) for i, s, toks in zip(ids, scores, corpus, strict=True) if wanted & set(toks)
    ]
    return sorted(hits, key=lambda x: (-x[1], x[0]))[:limit]
