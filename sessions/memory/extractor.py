"""Validate model-selected changes without inferring intent from a vocabulary."""

from dataclasses import dataclass
import re

from .repository import KINDS


_SECRET = re.compile(
    r"sk-[\w-]{8,}|api[_ -]?key|access[_ -]?token|口令|密码|密钥|私钥|password|bearer\s|://\S+:\S+@",
    re.I,
)


def contains_secret(text):
    return bool(_SECRET.search(str(text or "")))


def user_text(text):
    return str(text or "").split("\n\n📎 [S1 ·", 1)[0].strip()


def safe_text(text):
    return bool(isinstance(text, str) and text.strip() and len(text) <= 600 and
                not contains_secret(text) and len(text.splitlines()) == 1 and
                not text.lstrip().startswith(">") and '```' not in text)


def source_text(text):
    """Only visible words, excluding attached paper quotations and fenced code."""
    text = user_text(text)
    if contains_secret(text):
        return ""
    fence = '```'
    text = re.sub(fence + r".*?(?:" + fence + r"|$)", "", text, flags=re.S)
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith(">")).strip()


@dataclass(frozen=True)
class Change:
    action: str
    run_id: str
    kind: str = ""
    content: str = ""
    target: str = ""


def validate_change(action, fields, *, question, run_id):
    """The host supplies run identity and scope. The model supplies semantics."""
    if not run_id or action not in ("save", "update", "archive"):
        raise ValueError("无效的记忆操作或来源")
    quote = fields.get("quote")
    if not safe_text(quote) or not any(quote.strip() in line for line in source_text(question).splitlines()):
        raise ValueError("quote 必须逐字摘录本轮用户的一段原话，不能引用附件、工具或凭据")
    target = fields.get("id", "")
    if action != "save" and (not isinstance(target, str) or not target):
        raise ValueError("请提供目标记忆的当前版本 ID")
    if action == "archive":
        return Change(action, run_id, target=target)
    kind, content = fields.get("kind"), fields.get("content")
    if not isinstance(kind, str) or kind not in KINDS or not safe_text(content):
        raise ValueError("请提供有效类别和不含凭据的单行记忆")
    return Change(action, run_id, kind, " ".join(content.split()), target if action == "update" else "")
