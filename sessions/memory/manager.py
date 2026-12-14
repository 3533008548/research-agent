"""Application boundary for notebook retrieval, learning, and background summaries."""

import logging

from sessions.recall import render_session_recall
from .consolidation import Consolidator
from .extractor import safe_text, user_text, validate_change
from .repository import Conflict, Scope
from .retrieval import render


log = logging.getLogger(__name__)


class MemoryManager:
    def __init__(self, store, sessions, *, vectors=None):
        self.store, self.sessions = store, sessions
        self.book = store.notebook
        self.vectors = vectors
        self.consolidator = Consolidator(store, sessions)

    def topic(self, session):
        try:
            return self.book.scope(session).topic
        except Exception:
            log.warning("Memory scope unavailable")
            return None

    def delete_session(self, session):
        self.consolidator.forget_session(session)
        self.store.delete_summaries(session)

    def context(self, session, question, *, topic=None, budget=2600):
        """Pin reads to the original scope even if the user moves a running session."""
        try:
            scope = self.book.scope(session) if topic is None else Scope(session, topic)
            if not self.sessions.get(session):
                return ""
            return render(self.book.entries(scope), user_text(question), vectors=self.vectors, budget=budget)
        except Conflict:
            return ""
        except Exception:
            log.warning("Research memory unavailable")
            return ""

    def recall(self, session, question):
        # Offer bounded matches regardless of phrasing. The model can search further.
        try:
            return render_session_recall(self.sessions.search_session_messages(session, user_text(question)))
        except Exception:
            log.warning("Session history unavailable")
            return ""

    def add_manual(self, scope, kind, content):
        return self.book.add(scope, kind, content)

    def act(self, scope, action, fields, *, question, run_id, call_id):
        if not self.sessions.get(scope.session) or not call_id:
            raise ValueError("缺少有效的会话或调用标识")
        change = validate_change(action, fields, question=question, run_id=run_id)
        return self.book.apply(scope, [change], event=f"tool/{run_id}/{call_id}")

    def complete(self, session, topic, question, run_id, messages, usage, *, client, model, timeout):
        """Called only after a successful visible turn. No model work on the critical path."""
        if topic is None:
            return None
        try:
            scope = Scope(session, topic)
            self.consolidator.observe(scope, run_id, question, messages)
            return self.consolidator.schedule(scope, messages, usage, client=client, model=model, timeout=timeout)
        except Exception:
            log.warning("Optional memory update skipped")
            return None

    def research_finished(self, session, topic, run_id, memory, *, version=1):
        """The research lead can hand off progress, never rewrite user decisions."""
        if topic is None or not safe_text(memory):
            return
        try:
            if not self.sessions.get(session):
                return
            self.book.add(Scope(session, topic), "progress", memory, source="research", source_id=run_id,
                          slot="research/" + run_id, event=f"research/{run_id}/{version}")
        except Conflict:
            return
        except Exception:
            log.warning("Research checkpoint could not be added to memory")

    def close(self):
        self.consolidator.close()
