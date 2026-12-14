"""Versioned research notes on the existing memory.db connection."""

from __future__ import annotations

import hashlib
import sqlite3
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone

KINDS = {
    "decision": "研究决策", "constraint": "实验约束", "hypothesis": "待验证假设",
    "gap": "待解决问题", "progress": "研究进度", "procedure": "工作流程", "note": "笔记",
}


def _id():
    return uuid.uuid4().hex


def _now():
    return datetime.now(timezone.utc).isoformat()


def _clean(text, limit=600):
    value = " ".join(str(text or "").split())
    if not value or len(value) > limit:
        raise ValueError(f"内容长度应为 1 至 {limit} 个字符")
    return value


@dataclass(frozen=True)
class Scope:
    session: str
    topic: str = ""

    @property
    def owner(self):
        return "topic/" + self.topic if self.topic else "session/" + self.session


class Conflict(ValueError):
    """A concurrent edit invalidated the caller's snapshot."""


class Notebook:
    """A revision is immutable. Only the head of a chain is ever retrieved."""

    def __init__(self, connection: sqlite3.Connection, lock):
        self.db, self.lock = connection, lock
        with self.lock:
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS memory_topics (
                    id TEXT PRIMARY KEY, title TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS memory_bindings (
                    session TEXT PRIMARY KEY, topic TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS memory_notes (
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, slot TEXT NOT NULL,
                    kind TEXT NOT NULL, content TEXT NOT NULL, status TEXT NOT NULL,
                    pinned INTEGER NOT NULL, source TEXT NOT NULL, source_id TEXT NOT NULL,
                    supersedes TEXT NOT NULL, created_at TEXT NOT NULL);
                CREATE UNIQUE INDEX IF NOT EXISTS memory_head
                    ON memory_notes(owner,slot) WHERE status != 'superseded';
                CREATE INDEX IF NOT EXISTS memory_scope
                    ON memory_notes(owner,status,pinned,created_at);
                CREATE TABLE IF NOT EXISTS memory_revisions (
                    owner TEXT PRIMARY KEY, stamp TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS memory_seen (
                    event TEXT PRIMARY KEY, session TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS summary_jobs (
                    session TEXT PRIMARY KEY, ticket TEXT NOT NULL);
            """)

    @contextmanager
    def _write(self):
        with self.lock, self.db:
            # Serialize read-modify-write across the API and worker connections.
            self.db.execute("BEGIN IMMEDIATE")
            yield

    def scope(self, session: str) -> Scope:
        if not session:
            raise ValueError("缺少会话")
        with self.lock:
            row = self.db.execute("SELECT topic FROM memory_bindings WHERE session=?", (session,)).fetchone()
            return Scope(session, row[0] if row else "")

    def _check(self, scope):
        if self.scope(scope.session) != scope:
            raise Conflict("课题已变更，请刷新")

    def bind(self, scope: Scope, *, topic="", title=""):
        with self._write():
            self._check(scope)
            if title:
                title = _clean(title, 80)
                if self.db.execute("SELECT 1 FROM memory_topics WHERE title=?", (title,)).fetchone():
                    raise Conflict("课题名称已存在，请直接选择")
                topic = _id()
                self.db.execute("INSERT INTO memory_topics VALUES (?,?,?)", (topic, title, _now()))
            if topic and not self.db.execute("SELECT 1 FROM memory_topics WHERE id=?", (topic,)).fetchone():
                raise KeyError(topic)
            self.db.execute("DELETE FROM memory_bindings WHERE session=?", (scope.session,))
            if topic:
                self.db.execute("INSERT INTO memory_bindings VALUES (?,?)", (scope.session, topic))
            return Scope(scope.session, topic)

    def title(self, session):
        with self.lock:
            row = self.db.execute(
                "SELECT t.title FROM memory_topics t JOIN memory_bindings b ON t.id=b.topic WHERE b.session=?",
                (session,)).fetchone()
            return row[0] if row else ""

    def topics(self):
        with self.lock:
            return [dict(row) for row in self.db.execute(
                "SELECT id,title FROM memory_topics ORDER BY created_at DESC")]

    def entries(self, scope: Scope, *, include_inactive=False):
        with self.lock:
            self._check(scope)
            status = "status!='superseded'" if include_inactive else "status='active'"
            return [dict(row) for row in self.db.execute(
                f"SELECT * FROM memory_notes WHERE owner=? AND {status} "
                "ORDER BY pinned DESC,created_at DESC", (scope.owner,))]

    def _head(self, scope, note_id):
        row = self.db.execute(
            "SELECT * FROM memory_notes WHERE owner=? AND id=?", (scope.owner, note_id)
        ).fetchone()
        if not row:
            raise KeyError(note_id)
        if row["status"] == "superseded":
            raise Conflict("记忆有更新版本，请刷新后再操作")
        return row

    def history(self, scope: Scope, note_id):
        with self.lock:
            self._check(scope)
            head = self._head(scope, note_id)
            return [dict(row) for row in self.db.execute(
                "SELECT * FROM memory_notes WHERE owner=? AND slot=? ORDER BY rowid DESC",
                (scope.owner, head["slot"]))]

    def _insert(self, scope, slot, kind, content, status, pinned, source, source_id, old=None):
        if kind not in KINDS or status not in {"active", "candidate", "archived"}:
            raise ValueError("记忆类别或状态无效")
        content = _clean(content)
        if old:
            if (old["kind"], old["content"], old["status"], old["pinned"]) == (kind, content, status, pinned):
                return dict(old)
            self.db.execute("UPDATE memory_notes SET status='superseded' WHERE id=?", (old["id"],))
        note_id = _id()
        self.db.execute(
            "INSERT INTO memory_notes VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (note_id, scope.owner, slot, kind, content, status, int(pinned), source,
             source_id, old["id"] if old else "", _now()))
        self._touch(scope)
        return dict(self._head(scope, note_id))

    def add(self, scope, kind, content, *, slot="", source="manual", source_id="",
            event="", status="active", pinned=False):
        content = _clean(content)
        slot = slot or kind + "/" + hashlib.sha256(content.casefold().encode()).hexdigest()
        with self._write():
            self._check(scope)
            if event and not self.db.execute(
                "INSERT OR IGNORE INTO memory_seen VALUES (?,?)", (event, scope.session)
            ).rowcount:
                return None
            old = self.db.execute(
                "SELECT * FROM memory_notes WHERE owner=? AND slot=? AND status!='superseded'",
                (scope.owner, slot)).fetchone()
            if old:
                if status == "candidate" or (source == "research" and old["source"] != "research"):
                    return None
                if source == "manual" and old["content"] != content:
                    raise Conflict("已有同一条目的修订版，请编辑现有记忆")
                pinned = old["pinned"]
            return self._insert(scope, slot, kind, content, status, pinned, source, source_id, old)

    def apply(self, scope, changes, *, event, expected=None):
        """Commit a model plan once or roll back all of it on a stale revision."""
        with self._write():
            self._check(scope)
            if not self.db.execute("INSERT OR IGNORE INTO memory_seen VALUES (?,?)",
                                   (event, scope.session)).rowcount:
                return []
            if expected is not None and expected != self.revision(scope):
                raise Conflict("整理期间记忆已变动")
            saved = []
            for change in changes:
                if change.action == "save":
                    duplicate = self.db.execute(
                        "SELECT id FROM memory_notes WHERE owner=? AND status!='superseded' "
                        "AND content=? COLLATE NOCASE", (scope.owner, change.content)
                    ).fetchone()
                    if duplicate:
                        continue
                    saved.append(self._insert(scope, _id(), change.kind, change.content, "active",
                                              False, "model", change.run_id))
                elif change.action in ("update", "archive"):
                    old = self._head(scope, change.target)
                    if old["status"] != "active":
                        raise Conflict("记忆已归档或尚未启用")
                    archived = change.action == "archive"
                    saved.append(self._insert(
                        scope, old["slot"], old["kind"] if archived else change.kind,
                        old["content"] if archived else change.content,
                        "archived" if archived else "active", old["pinned"], "model", change.run_id, old))
                else:
                    raise ValueError("无效的记忆操作")
            return saved

    def _touch(self, scope):
        # A fresh stamp also detects add-then-delete races with an empty notebook.
        self.db.execute("INSERT OR REPLACE INTO memory_revisions VALUES (?,?)", (scope.owner, _id()))

    def revision(self, scope):
        with self.lock:
            self._check(scope)
            row = self.db.execute("SELECT stamp FROM memory_revisions WHERE owner=?", (scope.owner,)).fetchone()
            return row[0] if row else ""

    def edit(self, scope, note_id, *, content=None, status=None, pinned=None, source="manual", source_id=""):
        with self._write():
            self._check(scope)
            old = self._head(scope, note_id)
            return self._insert(scope, old["slot"], old["kind"], old["content"] if content is None else content,
                                old["status"] if status is None else status,
                                old["pinned"] if pinned is None else pinned, source, source_id, old)

    def forget(self, scope, note_id):
        with self._write():
            self._check(scope)
            head = self._head(scope, note_id)
            self.db.execute("DELETE FROM memory_notes WHERE owner=? AND slot=?", (scope.owner, head["slot"]))
            self._touch(scope)

    def clear_session(self, session):
        """In the caller's deletion transaction. Shared notebook entries belong to the topic."""
        self.db.execute("DELETE FROM memory_notes WHERE owner=?", (Scope(session).owner,))
        self.db.execute("DELETE FROM memory_revisions WHERE owner=?", (Scope(session).owner,))
        self.db.execute("DELETE FROM memory_bindings WHERE session=?", (session,))
        self.db.execute("DELETE FROM memory_seen WHERE session=?", (session,))
        self.db.execute("DELETE FROM summary_jobs WHERE session=?", (session,))
