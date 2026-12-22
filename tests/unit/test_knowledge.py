import textwrap

import pytest

from opspilot.knowledge.chunk import chunk_document
from opspilot.knowledge.documents import DocumentError, load_corpus, parse_document
from opspilot.knowledge.fusion import weighted_rrf
from opspilot.knowledge.lexical import tokenize

DOC = """---
doc_id: runbook-x
revision: 1
status: approved
services: [orders]
valid_from: 2026-10-01T00:00:00Z
valid_until: null
published_at: 2026-10-01T00:00:00Z
owner: o
source: s
---
# Title

## First
Alpha text. Contact jane@example.com

## Second
Beta text.
"""


def test_rrf_absent_rank_and_ties():
    result = dict(weighted_rrf(["A", "B"], ["B", "C"]))
    assert result["B"] > result["A"] and result["C"] > 0
    assert [i for i, _ in weighted_rrf(["B"], ["A"])] == ["A", "B"]  # stable tie order
    assert dict(weighted_rrf(["A", "A"], []))["A"] == pytest.approx(0.5 / 61)


def test_tokenizer_keeps_codes_and_adds_parts():
    toks = tokenize("HTTP_503 from db.pool.wait, POOL_WAIT_TIMEOUT at 1850 ms")
    assert {"http_503", "503", "db.pool.wait", "pool", "pool_wait_timeout", "timeout"} <= set(toks)


def test_chunks_keep_sections_and_stable_ids():
    doc = parse_document(DOC, "x.md")
    a, b = chunk_document(doc)
    assert (a.section, b.section) == ("Title > First", "Title > Second")
    assert "jane@example.com" not in a.text
    assert [c.chunk_id for c in chunk_document(doc)] == [a.chunk_id, b.chunk_id]
    changed = chunk_document(parse_document(DOC.replace("Beta", "Gamma"), "x.md"))
    assert changed[0].chunk_id == a.chunk_id and changed[1].chunk_id != b.chunk_id


def test_long_sections_split_with_overlap():
    body = " ".join(f"w{i}." for i in range(600))
    chunks = chunk_document(parse_document(DOC.replace("Beta text.", body), "x.md"), 100, 20)
    second = [c for c in chunks if c.section.endswith("Second")]
    assert len(second) > 3
    assert set(second[0].text.split()) & set(second[1].text.split())
    assert "w599." in second[-1].text


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("revision: 1", "revision: zero"),
        ("status: approved", "status: trusted"),
        ("valid_from: 2026-10-01T00:00:00Z", "valid_from: 2026-10-01T00:00:00"),
        ("doc_id: runbook-x", "doc_id: ../../etc"),
        ("owner: o", "owner: !!python/object/apply:os.system ['echo hi']"),
        ("valid_until: null", "valid_until: 2026-01-01T00:00:00Z"),
        ("---\ndoc_id", "doc_id"),
    ],
)
def test_bad_front_matter_is_rejected(old, new):
    with pytest.raises(DocumentError):
        parse_document(DOC.replace(old, new, 1), "x.md")


def test_corpus_loads_and_duplicate_revisions_are_refused(tmp_path):
    docs = load_corpus("knowledge")
    assert 15 <= len(docs) <= 40
    (tmp_path / "a.md").write_text(DOC)
    (tmp_path / "b.md").write_text(textwrap.dedent(DOC))
    with pytest.raises(DocumentError, match="duplicate"):
        load_corpus(tmp_path)
