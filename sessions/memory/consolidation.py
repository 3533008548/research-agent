"""Review recent user turns in the existing, low-priority summary request."""

from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import logging
from threading import Lock
import uuid

from sessions.summary_policy import context_usage_ratio, maybe_store_conversation_summary, summary_due
from .extractor import source_text, validate_change
from .policy import REVIEW_RULES
from .repository import KINDS, Conflict

log = logging.getLogger(__name__)


class Review:
    """Build a scoped prompt and resolve the model's local turn numbers to server IDs."""

    def __init__(self, turns, notes):
        self.turns = turns
        self.notes = [{k: item[k] for k in ("id", "kind", "content", "pinned")} for item in notes[:24]]
        self.changes = []

    def messages(self):
        data = {"kinds": KINDS, "notes": self.notes,
                "turns": [{"turn": i, "user": text, "assistant": answer}
                          for i, (_, text, answer) in enumerate(self.turns)]}
        return [{"role": "system", "content": REVIEW_RULES},
                {"role": "user", "content": json.dumps(data, ensure_ascii=False)}]

    def parse(self, reply):
        raw = reply.strip()
        if raw.startswith('```'):
            raw = raw.partition("\n")[2].removesuffix('```').strip()
        if not raw.startswith("{"):
            return raw  # Plain-text summaries remain usable, with no write authority.
        data = json.loads(raw)
        summary = data.get("summary")
        if not isinstance(summary, str) or not summary.strip():
            return ""
        operations = data.get("changes")
        if not isinstance(operations, list) or len(operations) > 6:
            return summary
        targets = {note["id"] for note in self.notes}
        validated = []
        for fields in operations:
            if not isinstance(fields, dict):
                return summary
            index = fields.get("turn")
            if type(index) is not int or not 0 <= index < len(self.turns):
                return summary
            run_id, question, _ = self.turns[index]
            try:
                change = validate_change(fields.get("action"), fields, question=question, run_id=run_id)
            except ValueError:
                return summary
            if change.target:
                if change.target not in targets:
                    return summary
                targets.remove(change.target)
            validated.append(change)
        self.changes = validated
        return summary


class Consolidator:
    """Retain a bounded, volatile window. No keyword or candidate approval stage."""

    def __init__(self, store, sessions):
        self.store = store
        self.sessions = sessions
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="memory-summary")
        self._pending = set()
        self._recent = OrderedDict()
        self._lock = Lock()

    def observe(self, scope, run_id, question, messages):
        text = source_text(question)
        if not text or not run_id:
            return
        # Never replay a foreground write as an independent background decision.
        for msg in reversed(messages):
            if msg.get("role") == "user":
                break
            if any(call.get("function", {}).get("name") in {
                "memory_save", "memory_update", "memory_archive", "memory_forget", "update_profile"
            } for call in msg.get("tool_calls") or []):
                return
        if len(text) > 900:
            text = text[:440] + "\n…\n" + text[-440:]
        last = messages[-1] if messages else {}
        answer = source_text(last.get("content"))[:240] if last.get("role") == "assistant" else ""
        revision = self.store.notebook.revision(scope)
        with self._lock:
            turns = self._recent.setdefault(scope, deque(maxlen=12))
            if turns and turns[-1][3] != revision:
                turns.clear()  # Earlier turns predate an intervening edit or deletion.
            if not any(previous[0] == run_id for previous in turns):
                turns.append((run_id, text, answer, revision))
            self._recent.move_to_end(scope)
            if len(self._recent) > 64:
                self._recent.popitem(last=False)

    def schedule(self, scope, messages, usage, *, client, model, timeout):
        ratio = context_usage_ratio(usage)
        if not summary_due(messages, ratio):
            return None
        session = scope.session
        with self._lock:
            if session in self._pending or len(self._pending) >= 8:
                return None
            self._pending.add(session)
            turns = tuple(self._recent.get(scope, ()))
        try:
            ticket = uuid.uuid4().hex
            self.store.reserve_summary(session, ticket)
            future = self._worker.submit(
                self._summarize, scope, turns, messages=messages,
                metadata={"session_id": session}, context_ratio=ratio, memory_store=self.store,
                llm_client=client, model=model, timeout_seconds=min(timeout, 30), ticket=ticket)
        except Exception:
            self._release(session)
            raise
        future.add_done_callback(lambda _: self._release(session))
        return future

    def _summarize(self, scope, turns, **kwargs):
        try:
            book = self.store.notebook
            revision = book.revision(scope)
            eligible = [item[:3] for item in turns if item[3] == revision]
            review = Review(eligible, book.entries(scope)) if eligible else None
            saved = maybe_store_conversation_summary(**kwargs, review=review)
            if not saved or not review or not self.sessions.get(scope.session):
                return saved
            with self._lock:
                recent = self._recent.get(scope, ())
                for item in turns:
                    if item in recent:
                        recent.remove(item)
            if review.changes:
                key = hashlib.sha256(json.dumps([t[0] for t in eligible]).encode()).hexdigest()
                book.apply(scope, review.changes, event="review/" + key, expected=revision)
            return True
        except Conflict:
            return False
        except Exception:
            log.warning("Background memory consolidation skipped")
            return False

    def forget_session(self, session):
        with self._lock:
            for scope in list(self._recent):
                if scope.session == session:
                    del self._recent[scope]

    def _release(self, session):
        with self._lock:
            self._pending.discard(session)

    def close(self):
        self._worker.shutdown(wait=True, cancel_futures=True)
