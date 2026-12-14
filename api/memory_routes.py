"""Authenticated workspace notebook. Clients supply the scope they last saw for writes."""

from contextlib import contextmanager
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from api.auth import require_api_key
from sessions.memory.extractor import safe_text
from sessions.memory.repository import Conflict, KINDS, Scope

router = APIRouter(prefix="/api/v1/sessions/{session_id}/memory", dependencies=[Depends(require_api_key)])


class ScopedRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    topic: str = Field(max_length=32)


class Binding(ScopedRequest):
    target: str = Field(default="", max_length=32)
    title: str = Field(default="", max_length=80)


class NewNote(ScopedRequest):
    content: str = Field(min_length=1, max_length=600)
    kind: str = "note"


class EditNote(ScopedRequest):
    content: str | None = Field(default=None, min_length=1, max_length=600)
    status: Literal["active", "archived"] | None = None
    pinned: bool | None = None


@contextmanager
def notebook(request, session_id):
    agent = request.app.state.agent
    manager = getattr(agent, "recollections", None)
    if not manager:
        raise HTTPException(503, "记忆服务不可用")
    try:
        if not agent.sessions.get(session_id):
            raise KeyError(session_id)
        yield manager.book
    except KeyError:
        raise HTTPException(404, "会话、课题或记忆不存在") from None
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


def _view(book, scope):
    return {"topic": scope.topic, "topics": book.topics(), "kinds": KINDS,
            "notes": book.entries(scope, include_inactive=True)}


@router.get("")
def read(session_id: str, request: Request):
    with notebook(request, session_id) as book:
        return _view(book, book.scope(session_id))


@router.get("/topic")
def topic_name(session_id: str, request: Request):
    with notebook(request, session_id) as book:
        return {"title": book.title(session_id)}


@router.put("/topic")
def bind(session_id: str, payload: Binding, request: Request):
    with notebook(request, session_id) as book:
        if payload.title and payload.target:
            raise ValueError("请选择已有课题或填写新课题名称")
        if payload.title and not safe_text(payload.title):
            raise ValueError("请勿在课题名称中填写凭据")
        scope = book.bind(Scope(session_id, payload.topic), topic=payload.target, title=payload.title)
        return _view(book, scope)


@router.post("/notes")
def add(session_id: str, payload: NewNote, request: Request):
    with notebook(request, session_id) as book:
        if not safe_text(payload.content):
            raise ValueError("请使用单行文本，勿包含凭据或引用块")
        scope = Scope(session_id, payload.topic)
        request.app.state.agent.recollections.add_manual(scope, payload.kind, payload.content)
        return _view(book, scope)


@router.put("/notes/{note_id}")
def edit(session_id: str, note_id: str, payload: EditNote, request: Request):
    with notebook(request, session_id) as book:
        if payload.content is not None and not safe_text(payload.content):
            raise ValueError("请使用单行文本，勿包含凭据或引用块")
        scope = Scope(session_id, payload.topic)
        book.edit(scope, note_id, content=payload.content, pinned=payload.pinned, status=payload.status)
        return _view(book, scope)


@router.get("/notes/{note_id}")
def history(session_id: str, note_id: str, request: Request):
    with notebook(request, session_id) as book:
        return book.history(book.scope(session_id), note_id)


@router.delete("/notes/{note_id}")
def forget(session_id: str, note_id: str, topic: str, request: Request):
    with notebook(request, session_id) as book:
        scope = Scope(session_id, topic)
        book.forget(scope, note_id)
        return _view(book, scope)
