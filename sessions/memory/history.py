"""Session-only visible message search. Store terms in FTS, return original rows."""

from __future__ import annotations

import heapq
import re
import sqlite3

from infra.lexical import tokenize


_BOILERPLATE = re.compile(
    r"我们|之前|上次|继续|接着|刚才|最后|决定的|定的|什么|哪个|为什么|讨论|请问|一下|这个|是什么|怎么|还是|了吗"
)


def terms(text):
    # Avoid making a bigram across punctuation, e.g. between two table cells.
    return [term for part in re.findall(r"[a-zA-Z0-9_-]+|[\u4e00-\u9fff]+", text)
            for term in ([part] if part.isdigit() else tokenize(part))]


def query_terms(text):
    return list(dict.fromkeys(terms(_BOILERPLATE.sub(" ", text))))[:32]


class MessageIndex:
    """Owned by SessionStore. All operations run under its connection lock."""

    def __init__(self, db):
        self.db = db
        self.fts = False
        try:
            db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS agent_session_messages_fts "
                       "USING fts5(thread_id UNINDEXED, role UNINDEXED, content, tokenize='unicode61')")
            db.execute("CREATE TABLE IF NOT EXISTS agent_recall_index (thread_id TEXT PRIMARY KEY)")
            self.fts = True
        except sqlite3.OperationalError:
            pass

    def append(self, row_id, thread_id, role, text):
        if self.fts:
            try:
                self.db.execute(
                    "INSERT INTO agent_session_messages_fts(rowid,thread_id,role,content) VALUES (?,?,?,?)",
                    (row_id, thread_id, role, " ".join(terms(text))))
            except sqlite3.OperationalError:
                self.fts = False
                self.db.execute("DELETE FROM agent_recall_index WHERE thread_id=?", (thread_id,))

    def _upgrade(self, thread_id):
        # Re-index legacy rows on first search, never on application startup.
        if self.db.execute("SELECT 1 FROM agent_recall_index WHERE thread_id=?", (thread_id,)).fetchone():
            return
        with self.db:
            if not self.db.execute("INSERT OR IGNORE INTO agent_recall_index VALUES (?)", (thread_id,)).rowcount:
                return
            self.db.execute("DELETE FROM agent_session_messages_fts WHERE thread_id=?", (thread_id,))
            rows = self.db.execute("SELECT id,thread_id,role,content FROM agent_session_messages WHERE thread_id=?",
                                   (thread_id,))
            self.db.executemany(
                "INSERT INTO agent_session_messages_fts(rowid,thread_id,role,content) VALUES (?,?,?,?)",
                ((r[0], r[1], r[2], " ".join(terms(r[3]))) for r in rows))

    def search(self, thread_id, query, limit):
        words = query_terms(query[:500])
        if not words:
            return []
        limit = max(1, min(10, int(limit)))
        if self.fts:
            try:
                self._upgrade(thread_id)
                expression = " OR ".join(f'"{word}"' for word in words)
                rows = self.db.execute("""
                    SELECT m.id,m.thread_id,m.role,m.content FROM agent_session_messages_fts f
                    JOIN agent_session_messages m ON m.id=f.rowid AND m.thread_id=f.thread_id
                    WHERE f.thread_id=? AND agent_session_messages_fts MATCH ?
                    ORDER BY rank, m.id DESC LIMIT ?
                """, (thread_id, expression, max(limit * 4, 12))).fetchall()
                if rows:
                    return _rank(rows, words, limit)
            except sqlite3.OperationalError:
                self.fts = False
        if self.fts:
            return []
        # No FTS5 on some system builds. Stream the full session with bounded space.
        return _rank(self.db.execute(
            "SELECT id,thread_id,role,content FROM agent_session_messages WHERE thread_id=?", (thread_id,)
        ), words, limit)


def _rank(rows, words, limit):
    def scored():
        for row in rows:
            value = row["content"].casefold()
            hits = sum(word in value for word in words)
            if hits:
                yield hits, row["role"] == "user", row["id"], row
    return [dict(item[-1]) for item in heapq.nlargest(limit, scored())]
