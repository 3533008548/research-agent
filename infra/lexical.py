"""Text-only tokenization and BM25 scoring shared by independent local indexes."""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Iterable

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


def tokenize(text: str) -> list[str]:
    """Split text into the token stream the local BM25 index uses.

    Latin script goes through a regex; CJK has no word delimiters, so adjacent
    character bigrams approximate words without pulling in a segmenter.
    """
    latin_terms = _LATIN_TOKEN.findall(text.lower())
    cjk = "".join(_CJK_CHAR.findall(text))
    return latin_terms + [cjk[i:i + 2] for i in range(max(len(cjk) - 1, 0))]


def add_document(lengths: list[int], postings: dict[str, dict[int, int]],
                 tokens: list[str], wanted: set[str] | None = None) -> None:
    position = len(lengths)
    lengths.append(len(tokens))
    for term, count in Counter(tokens).items():
        if wanted is None or term in wanted:
            postings.setdefault(term, {})[position] = count


def bm25_scores(lengths: list[int], postings: dict[str, dict[int, int]], terms: list[str],
                allowed: set[int] | range) -> dict[int, float]:
    if not allowed:
        return {}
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
            len(hits) if len(allowed) == len(lengths) else len(hits.keys() & allowed)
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
    return scores


def rank_texts(documents: Iterable[list[str]], terms: list[str], limit: int) -> list[int]:
    """Rank pre-tokenized text, breaking ties in input order."""
    if not terms:
        return []
    lengths, postings, wanted = [], {}, set(terms)
    for tokens in documents:
        add_document(lengths, postings, tokens, wanted)
    scores = bm25_scores(lengths, postings, terms, range(len(lengths)))
    return sorted(scores, key=lambda i: (-scores[i], i))[:limit]
