"""BM25 over a filtered corpus. Scans only retain postings for the query terms."""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any, Callable, Iterable, Iterator

# BM25 parameters. k1 controls term-frequency saturation, b controls length
# normalisation strength, and scale only affects the output magnitude.
BM25_K1 = 1.5
BM25_B = 0.75
BM25_SCALE = 2.5

# Latin words are matched with a hyphen/underscore tail so identifiers such as
# "cross_entropy" survive as one term.  CJK has no spaces, so it is handled as
# character bigrams below instead of word tokens.
_LATIN_TOKEN = re.compile(r"[a-zA-Z][a-zA-Z0-9_-]{1,}")
_CJK_CHAR = re.compile(r"[一-鿿]")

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


def tokenize(text: str) -> list[str]:
    """Split text into the token stream the local BM25 index uses.

    Latin script goes through a regex; CJK has no word delimiters, so adjacent
    character bigrams approximate words without pulling in a segmenter.
    """
    latin_terms = _LATIN_TOKEN.findall(text.lower())
    cjk = "".join(_CJK_CHAR.findall(text))
    return latin_terms + [cjk[i:i + 2] for i in range(max(len(cjk) - 1, 0))]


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
        tokens = tokenize_fn(document or "")
        position = len(entries)
        lengths.append(len(tokens))
        entries.append(_entry_from(document, metadata))
        for term, count in Counter(tokens).items():
            if query_terms is None or term in query_terms:
                postings.setdefault(term, {})[position] = count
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

    # BM25 statistics are scoped to the candidate set, not the whole corpus —
    # this matches the pre-index implementation, so scores are unchanged.
    document_count = len(allowed)
    average_length = sum(lengths[position] for position in allowed) / document_count

    scores: dict[int, float] = {}
    for term in terms:
        hits = postings.get(term)
        if not hits:
            continue
        document_frequency = (
            len(hits) if len(allowed) == len(entries) else len(hits.keys() & allowed)
        )
        idf = math.log(
            1 + (document_count - document_frequency + 0.5) / (document_frequency + 0.5)
        )
        for position, frequency in hits.items():
            if position not in allowed:
                continue
            denominator = frequency + BM25_K1 * (
                1 - BM25_B + BM25_B * lengths[position] / average_length
            )
            scores[position] = (
                scores.get(position, 0.0) + idf * frequency * BM25_SCALE / denominator
            )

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