"""Model boundary. Scope and original user words come from the host, never tool arguments."""

import re
from dataclasses import dataclass

from sessions.memory.extractor import user_text
from sessions.memory.repository import KINDS, Scope
from sessions.memory.retrieval import render
from sessions.recall import render_session_recall

MEMORY_TOOLS = {
    "memory_search": ("记忆检索", 2500),
    "session_search": ("会话原文检索", 2400),
    "project_recall": ("研究记忆", 2800),
    "memory_history": ("记忆版本", 2400),
    "memory_save": ("保存研究记忆", 800),
    "memory_update": ("修正研究记忆", 800),
    "memory_archive": ("归档研究记忆", 800),
    "memory_forget": ("删除研究记忆", 800),
}
CONTEXT_TOOLS = frozenset({*MEMORY_TOOLS, "read_profile", "update_profile"})


def schemas(tool):
    query = {"query": {"type": "string", "description": "具体关键词或研究对象"}}
    identity = {"id": {"type": "string", "description": "通过记忆检索获得的当前版本 ID"}}
    evidence = {"quote": {"type": "string", "description": "逐字引用当前用户消息中支持变更的连续短句，不能取自附件"}}
    note = {
        "kind": {"type": "string", "enum": list(KINDS)},
        "content": {"type": "string", "description": "归纳后的完整单条记忆，可改写，保留条件和不确定性"},
        **evidence,
    }
    return [
        tool("memory_search", "检索当前范围有效研究记忆和本会话摘要，历史线索不能充当证据。", query, required=["query"]),
        tool("session_search", "仅搜索本会话可见消息原文，旧决定可能已失效。", query, required=["query"]),
        tool("project_recall", "查看本会话或所选课题的有效决定、约束、待办及进度。"),
        tool("memory_history", "回顾指定研究记忆的历史变更。", identity, required=["id"]),
        tool("memory_save", "主动保存值得后续复用的新记忆，立即生效。已有同一事项用 memory_update。",
             note, required=list(note)),
        tool("memory_update", "更正、补充或合并同一事项，提供完整新内容，保留原版本。",
             {**identity, **note}, required=["id", *note]),
        tool("memory_archive", "主动归档已失效、已解决或已合并的条目，可在记忆中心恢复。",
             {**identity, **evidence}, required=["id", "quote"]),
        tool("memory_forget", "仅在用户明确要求删除且给出完整内容或 ID 时删除该条记忆的全部版本。"
             "不删除原对话。", identity, required=["id"]),
    ]


@dataclass(frozen=True)
class Turn:
    manager: object
    topic: str
    question: str
    run_id: str
    call_id: str


def handle_memory(name, args, store, session_id, turn=None):
    if not store or not session_id:
        return "❌ 记忆模块未启用或缺少会话。"
    try:
        query = str(args.get("query") or "").strip()[:500]
        if name in {"memory_search", "session_search"} and not query:
            return "❌ 请提供记忆搜索词。"
        if not turn and name != "memory_search":
            return "❌ 缺少当前会话上下文。"
        if turn:
            scope = Scope(session_id, turn.topic)
            book = turn.manager.book
            if not turn.manager.sessions.get(session_id):
                return "❌ 会话已删除。"
            if name == "session_search":
                hits = turn.manager.sessions.search_session_messages(session_id, query)
                return render_session_recall(hits) or "未找到相关会话原文。"
            if name not in {"memory_search", "project_recall"}:
                return _manage(name, args, turn, scope)
            active = render(book.entries(scope), query if name == "memory_search" else "",
                            vectors=turn.manager.vectors, search=True, budget=1800)
            if name == "project_recall":
                return active or "当前范围尚无有效研究记忆。"
        else:
            active = ""
        lines = [active] if active else []
        summaries = store.search_summaries(query, session_id, limit=3)
        triples = store.search_triples(query, limit=5)
        if summaries:
            lines.append("当前会话摘要（可能已过期）")
            lines.extend(item["summary"] for item in summaries)
        if triples:
            lines.append("旧索引线索（未经核验，不能作为论文事实，请回查原文）")
            lines.extend(f'{r["paper_title"]} → {r["relation"]}: {r["value"]}' for r in triples)
        return "\n".join(lines) or "未找到相关记忆。"
    except KeyError:
        return "❌ 当前范围无此条目，请重新检索。"
    except ValueError as exc:
        return f"❌ {exc}"


def _manage(name, args, turn, scope):
    note_id = str(args.get("id") or "")
    book = turn.manager.book
    text = user_text(turn.question)
    if name == "memory_history":
        records = book.history(scope, note_id)
        return "[历史版本，仅供回顾]\n" + "\n".join(
            f'{r["created_at"]} [{r["status"]}] {r["content"]}' for r in records[:8])
    if name == "memory_forget":
        # Permanent erasure is a separate user action. Routine maintenance is reversible.
        old = book.history(scope, note_id)[0]
        target = re.escape(note_id) + "|" + re.escape(old["content"])
        if not re.fullmatch(
            rf"(?:请|请帮我|帮我)?(?:永久)?(?:删除|忘掉|忘记)(?:研究)?(?:记忆)?[：: ]*(?:{target})[。 ]*", text
        ):
            return "❌ 永久删除需要用户明确给出完整条目或 ID。也可以在记忆中心删除。"
        book.forget(scope, note_id)
        return "已删除本条记忆及全部版本。原始对话和独立研究记录仍保留。"
    action = name.removeprefix("memory_")
    records = turn.manager.act(scope, action, args, question=text, run_id=turn.run_id, call_id=turn.call_id)
    if not records:
        return "本次操作已处理或内容已存在，未重复写入。"
    verb = {"save": "已保存", "update": "已修正", "archive": "已归档"}[action]
    return f"{verb}研究记忆。版本 ID {records[0]['id']}"
