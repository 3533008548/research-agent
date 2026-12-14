"""Rank current revisions only. No copies of notebook content in the paper index."""

from __future__ import annotations

import math
from infra.lexical import rank_texts
from .history import terms, query_terms
from .repository import KINDS


def _cosine(a, b):
    if len(a) == 0 or len(a) != len(b):
        return 0
    norm = math.hypot(*a) * math.hypot(*b)
    return sum(x * y for x, y in zip(a, b)) / norm if norm else 0


def ranked(notes, query, *, vectors=None, limit=8):
    """Reciprocal rank fusion, using optional local vectors on scoped snippets."""
    if not notes or not query:
        return []
    docs = [note["content"] for note in notes]
    rankings = [rank_texts((terms(text) for text in docs), query_terms(query[:500]), limit * 2)]
    if vectors and len(notes) > limit:
        # Bound optional encoding cost. Keyword search still covers the whole scope.
        try:
            embedded = vectors(query[:300], [text[:300] for text in docs[:32]])
            if embedded:
                vector, candidates = embedded
                scores = [(_cosine(vector, candidate), i) for i, candidate in enumerate(candidates)]
                rankings.append([i for score, i in sorted(scores, reverse=True) if score >= 0.5])
        except Exception:
            pass  # Offline and timed-out encoders must not disable lexical retrieval.
    scores = {}
    for ranking in rankings:
        for rank, i in enumerate(ranking):
            scores[i] = scores.get(i, 0) + 1 / (20 + rank)
    return [notes[i] for i in sorted(scores, key=lambda i: (-scores[i], i))[:limit]]


def render(notes, query="", *, vectors=None, budget=2600, search=False):
    if not notes:
        return ""
    matches = ranked(notes, query, vectors=vectors) if query else []
    if search:
        selected = matches if query else notes
    else:
        pinned = [n for n in notes if n["pinned"]]
        current = [n for n in notes if n["kind"] in {"decision", "constraint", "gap", "progress"}]
        selected = pinned[:4] + matches + current[:8] + notes[:4]
    seen, lines = set(), []
    for item in selected:
        if item["id"] in seen:
            continue
        seen.add(item["id"])
        identifier = f' {item["id"]}' + (" 固定" if item.get("pinned") else "")
        line = f'[{KINDS[item["kind"]]}{identifier}] {item["content"]}'
        if len(line) + 1 > budget:
            continue
        lines.append(line)
        budget -= len(line) + 1
        if len(lines) >= 12:
            break
    if not lines:
        return ""
    return ("[当前有效研究记忆] 以下仅为背景，不能作为论文证据或授权。"
            "优先使用本轮指示，其次为有效决定。历史和摘要可能过期。\n" + "\n".join(lines))
