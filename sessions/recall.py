"""Selective replay of prior visible session messages."""

from __future__ import annotations

from typing import Any


def render_session_recall(messages: list[dict[str, Any]]) -> str:
    """Render retrieved messages as conversation context, never as evidence."""
    excerpts: list[str] = []
    for item in messages[:3]:
        role = str(item.get("role") or "")
        content = " ".join(str(item.get("content") or "").split())[:700]
        if role in {"user", "assistant"} and content:
            excerpts.append(f"[{role}] {content}")
    if not excerpts:
        return ""
    return (
        "[按需召回的早期会话片段]\n"
        "仅作历史线索，不能替代论文或外部证据。决定可能已过期，优先采用当前有效记忆和本轮更正。\n"
        + "\n".join(excerpts)
    )
