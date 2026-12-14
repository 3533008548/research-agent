"""BM25 over a filtered corpus. Scans only retain postings for the query terms."""

from __future__ import annotations

from typing import Any, Callable, Iterable, Iterator

# Preserve the historical tokenization API and public scoring constants.
from infra.lexical import BM25_B, BM25_K1, BM25_SCALE, add_document, bm25_scores, tokenize

# Keys copied onto every lexical candidate.  Kept explicit rather than dumping
# the metadata dict, so retrieval results have the same shape regardless of what
# the store happens to store.
_ENTRY_FIELDS = (
    ("section", "未标注"),
    ("title", "Unknown"),
    ("paper_id", ""),
    ("chunk_index", 0),
    ("char_start", 0),
    ("char_end", 0),
    ("page", -1),
    ("element_id", ""),
    ("element_kind", "text"),
)


def query_terms(query_text: str) -> list[str]:
    """Deduplicated retrieval terms for a query, order preserved.

    Deduplication matters for scoring: a repeated term would otherwise be
    counted twice in the score sum, so the same query text would rank
    differently depending on how often it repeated a word.
    """
    return list(dict.fromkeys(tokenize(query_text)))


def _entry_from(document: str, metadata: dict | None) -> dict:
    meta = metadata or {}
    entry = {"text": document or "", "retrieval": "keyword"}
    for key, default in _ENTRY_FIELDS:
        entry[key] = meta.get(key, default)
    # page_end falls back to page rather than to -1, because a single-page chunk
    # is the common case and callers render "p.N" from it directly.
    entry["page_end"] = meta.get("page_end", meta.get("page", -1))
    return entry


def build_index(
    documents: Iterable[tuple[str, dict | None]],
    *,
    tokenize_fn: Callable[[str], list[str]] = tokenize,
) -> dict:
    """Build reusable term postings for the entire collection."""
    return _build_index(documents, tokenize_fn)


def _build_index(documents, tokenize_fn, query_terms=None):
    entries: list[dict] = []
    lengths: list[int] = []
    postings: dict[str, dict[int, int]] = {}
    for document, metadata in documents:
        add_document(lengths, postings, tokenize_fn(document or ""), query_terms)
        entries.append(_entry_from(document, metadata))
    return {"entries": entries, "lengths": lengths, "postings": postings}


def allowed_positions(
    entries: list[dict],
    paper_ids: Iterable[str] | None,
    section: str | None,
) -> set[int]:
    """Positions matching the scope.  An empty scope means "everything".

    Returning a set of positions (rather than filtering a list) keeps the
    membership test in the scoring loop O(1).
    """
    if not paper_ids and not section:
        return set(range(len(entries)))
    wanted = set(paper_ids or ())
    return {
        position
        for position, entry in enumerate(entries)
        if (not wanted or entry["paper_id"] in wanted)
        and (not section or entry["section"] == section)
    }


def score_index(
    index: dict,
    terms: list[str],
    top_k: int,
    paper_ids: Iterable[str] | None = None,
    section: str | None = None,
) -> list[dict]:
    """Score only the chunks the query terms actually occur in."""
    allowed = allowed_positions(index["entries"], paper_ids, section)
    return _rank(index, terms, top_k, allowed)


def _rank(index, terms, top_k, allowed):
    entries, lengths, postings = index["entries"], index["lengths"], index["postings"]
    # A scan historically broke exact ties in document order. Indexed queries
    # use first-hit order, which can differ for multi-term searches.
    scan = allowed is None
    if scan:
        allowed = range(len(entries))
    if not allowed:
        return []

    scores = bm25_scores(lengths, postings, terms, allowed)
    positions = range(len(entries)) if scan else scores
    ranked = [(pos, round(scores[pos], 6)) for pos in positions if pos in scores]
    ranked = [item for item in ranked if item[1] > 0]
    ranked.sort(key=lambda item: (-item[1], entries[item[0]]["title"], entries[item[0]]["chunk_index"]))
    return [dict(entries[pos], keyword_score=score) for pos, score in ranked[:top_k]]


def scan_score(
    documents: Iterable[tuple[str, dict | None]],
    terms: list[str],
    top_k: int,
    paper_ids: Iterable[str] | None = None,
    section: str | None = None,
    *,
    tokenize_fn: Callable[[str], list[str]] = tokenize,
) -> list[dict]:
    """Filter before tokenizing and discard unrelated terms after each document."""
    wanted = set(paper_ids or ())
    selected = (
        (document, meta) for document, meta in documents
        if (not wanted or (meta or {}).get("paper_id") in wanted)
        and (not section or (meta or {}).get("section") == section)
    )
    index = _build_index(selected, tokenize_fn, set(terms))
    return _rank(index, terms, top_k, None)


def iter_documents(collection: Any) -> Iterator[tuple[str, dict | None]]:
    """Read ``(document, metadata)`` pairs out of a Chroma collection.

    This is the *only* place the lexical module touches the vector store, and
    it is a thin adapter kept here rather than in the caller so that every path
    into BM25 gets the same document shape.
    """
    raw = collection.get(include=["documents", "metadatas"])
    return iter(zip(raw.get("documents") or [], raw.get("metadatas") or []))