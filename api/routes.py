"""Versioned HTTP routes; all agent work stays behind the service boundary."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile
from fastapi.responses import PlainTextResponse, StreamingResponse

from api.auth import require_api_key
from api.observability import render_prometheus_metrics
from api.redis_runs import QueueUnavailableError
from api import schemas
from runs.contract import bounded_timing_metrics, latest_error_details
from api.workspace_uploads import UploadValidationError
from papers.selections import referenced_message


router = APIRouter(prefix="/api/v1")
protected = APIRouter(dependencies=[Depends(require_api_key)])


def _run_elapsed_ms(run: dict, completed_at: str | None = None) -> float | None:
    """Wall time including queueing, computed on the server for naive legacy dates."""
    try:
        start = datetime.fromisoformat(run["created_at"])
        if run["status"] in {"queued", "running", "cancelling"}:
            end = datetime.now(start.tzinfo)
        else:
            end = datetime.fromisoformat(completed_at or run["updated_at"])
        return max(0.0, round((end - start).total_seconds() * 1000, 1))
    except (KeyError, TypeError, ValueError):
        return None


def _session_payload(session: dict) -> dict:
    return {
        "thread_id": session["thread_id"],
        "title": session["title"],
        "preview": session.get("preview", ""),
        "created_at": session["created_at"],
        "updated_at": session["updated_at"],
    }


def _run_response(
    run: dict,
    *,
    kind: str,
    session_id: str | None,
    model: str = "",
    answer: str = "",
    duration_ms: int | float | None = None,
    metrics: dict | None = None,
    error_type: str = "",
    events: list[dict] | None = None,
    completed_at: str | None = None,
    project_id: str | None = None,
    steers: list[dict] | None = None,
) -> dict:
    """Build the stable public representation shared by every run kind."""
    return {
        "run_id": run["run_id"],
        "session_id": session_id,
        "project_id": project_id,
        "kind": kind,
        "status": run["status"],
        "model": model,
        "answer": answer,
        "duration_ms": duration_ms,
        "elapsed_ms": _run_elapsed_ms(run, completed_at),
        "metrics": metrics or {},
        "error_type": error_type,
        "error_details": latest_error_details(events) if run.get("status") in {"failed", "partial_failed"} else {},
        "created_at": run["created_at"],
        "updated_at": run["updated_at"],
        "completed_at": completed_at,
        "events": events or [],
        "steers": steers or [],
    }


def _chat_payload(run: dict, events: list[dict] | None = None) -> dict:
    return _run_response(
        run,
        kind="chat",
        session_id=run["thread_id"],
        model=run.get("model", ""),
        answer=run.get("answer", ""),
        duration_ms=run.get("duration_ms"),
        metrics=run.get("metrics", {}),
        error_type=run.get("error_type", ""),
        events=events,
        completed_at=run.get("completed_at"),
    )


def _research_payload(run: dict, events: list[dict] | None = None) -> dict:
    trace = run.get("trace") or {}
    usage = trace.get("usage") if isinstance(trace, dict) else {}
    safe_metrics = {
        key: value for key, value in (usage or {}).items()
        if key in {"prompt", "completion", "total", "calls"}
        and isinstance(value, (int, float)) and not isinstance(value, bool)
    }
    duration = trace.get("duration_ms") if isinstance(trace, dict) else None
    payload = _run_response(
        run,
        kind="research",
        session_id=run["thread_id"],
        answer=run.get("final_answer", ""),
        duration_ms=duration if isinstance(duration, (int, float)) else None,
        metrics=safe_metrics,
        error_type=str(trace.get("error_type") or "")[:120] if isinstance(trace, dict) else "",
        events=events,
    )
    if run.get("research"):
        payload["research"] = run["research"]
        payload["project_id"] = run["run_id"]
    return payload


@protected.get("/research-projects")
def list_research_projects(request: Request):
    manager = request.app.state.research_run_manager
    projects = manager.projects.list() if manager and hasattr(manager, "projects") else []
    return [{key: project[key] for key in ("project_id", "question", "origin_session_id",
        "execution_state", "goal_version", "updated_at")} for project in projects]


@protected.get("/research-projects/{project_id}")
def get_research_project(project_id: str, request: Request):
    manager = request.app.state.research_run_manager
    project = manager.projects.get(project_id) if manager and hasattr(manager, "projects") else None
    if not project:
        raise HTTPException(404, "research project not found")
    return {**project, "jobs": manager.projects.jobs(project_id), "reports": manager.projects.reports(project_id),
            "activity": manager.projects.activity(project_id)}


@protected.get("/research-projects/{project_id}/reports/{report_id}")
def get_research_report(project_id: str, report_id: str, request: Request):
    manager = request.app.state.research_run_manager
    report = manager.projects.report(project_id, report_id) if manager and hasattr(manager, "projects") else None
    if not report:
        raise HTTPException(404, "research report not found")
    return report


@protected.post("/research-projects/{project_id}/controls")
def control_research_project(project_id: str, payload: schemas.ResearchControlRequest, request: Request):
    manager = request.app.state.research_run_manager
    if not manager or not hasattr(manager, "projects"):
        raise HTTPException(503, "research queue unavailable")
    try:
        return manager.control(project_id, payload.action, message=payload.message, event_id=payload.event_id)
    except KeyError:
        raise HTTPException(404, "research project not found") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    except QueueUnavailableError:
        raise HTTPException(503, "research saved; queue temporarily unavailable") from None


def _daily_payload(run: dict, events: list[dict] | None = None) -> dict:
    result = run.get("result") or {}
    selected = result.get("selected") if isinstance(result, dict) else []
    candidates = run.get("candidates") or []
    error_text = str(run.get("error_text") or "")
    return _run_response(
        run,
        kind="daily",
        session_id=None,
        metrics={
            "candidate_count": len(candidates) if isinstance(candidates, list) else 0,
            "selected_count": len(selected) if isinstance(selected, list) else 0,
        },
        error_type=error_text.split(":", 1)[0][:120] if error_text else "",
        events=events,
    )


def _daily_run_detail_payload(scheduler, run: dict) -> dict:
    """Project a persisted daily result into a workbench document page."""
    run_id = str(run.get("run_id") or "")
    result = run.get("result") if isinstance(run.get("result"), dict) else {}
    critique = run.get("critique") if isinstance(run.get("critique"), dict) else {}
    papers = []
    for candidate in scheduler.get_daily_candidates(str(run["run_id"])):
        title = str(candidate.get("title") or "").strip()
        if not title:
            continue
        curation = candidate.get("curation") if isinstance(candidate.get("curation"), dict) else {}
        raw_sources = candidate.get("sources") or candidate.get("source") or ""
        source = ", ".join(str(item) for item in raw_sources) if isinstance(raw_sources, list) else str(raw_sources)
        raw_tags = curation.get("tags") if isinstance(curation.get("tags"), list) else []
        year = candidate.get("year")
        citations = candidate.get("citation_count")
        papers.append({
            "title": title,
            "url": str(candidate.get("url") or ""),
            "source": source,
            "year": int(year) if isinstance(year, int) and not isinstance(year, bool) else None,
            "citation_count": int(citations) if isinstance(citations, int) and not isinstance(citations, bool) else None,
            "reason": str(curation.get("reason") or "")[:320],
            "tags": [str(tag)[:60] for tag in raw_tags[:8] if str(tag).strip()],
            "selected": bool(candidate.get("selected")),
        })
    warnings = critique.get("warnings") if isinstance(critique.get("warnings"), list) else []
    return {
        "run_id": run["run_id"],
        "kind": run.get("kind", "daily"),
        "status": run.get("status", "queued"),
        "created_at": run.get("created_at", ""),
        "updated_at": run.get("updated_at", ""),
        "brief": str(result.get("brief") or "")[:600],
        "warnings": [str(warning)[:160] for warning in warnings[:4] if str(warning).strip()],
        "papers": papers,
        "events": _daily_timeline_events(scheduler, run_id),
    }


def _daily_timeline_events(scheduler, run_id: str) -> list[dict]:
    return [
        {
            "type": "status",
            "stage": str(event.get("agent") or "orchestrator"),
            "status": str(event.get("status") or "running"),
            **bounded_timing_metrics(event["details"] if isinstance(event.get("details"), dict) else {}),
        }
        for event in scheduler.get_daily_agent_events(run_id)
    ]


def _run_events(request: Request, run_id: str, run: dict) -> list[dict]:
    if run_id.startswith(("chat-", "research-")):
        return request.app.state.agent.sessions.get_run_events(run_id, run["thread_id"])
    return []


def _timeline_events(request: Request, run_id: str, run: dict) -> list[dict]:
    """Only promote allow-listed timing and tool fields into the timeline."""
    if run_id.startswith("daily-"):
        scheduler = getattr(request.app.state, "workspace_scheduler", None)
        return _daily_timeline_events(scheduler, run_id) if scheduler is not None else []
    return [
        {**event, "type": event.get("event_type", "status"),
         **{key: event["metrics"][key] for key in ("at_ms", "duration_ms", "verification_round") if key in event.get("metrics", {})},
         **{key: event["metadata"][key] for key in ("tool", "call_id", "purpose") if key in event.get("metadata", {})}}
        for event in _run_events(request, run_id, run)
    ]


def _manager_for_run(request: Request, run_id: str):
    kind, sep, _ = run_id.partition("-")
    if sep and kind in {"chat", "research", "daily"}:
        manager = getattr(request.app.state, f"{kind}_run_manager")
        if manager is not None:
            return manager
    raise HTTPException(404, "run not found")


def _require_run(request: Request, run_id: str):
    manager = _manager_for_run(request, run_id)
    run = manager.get(run_id)
    if not run:
        raise HTTPException(404, "run not found")
    return manager, run


def _require_session(request: Request, session_id: str) -> None:
    if not request.app.state.agent.sessions.get(session_id):
        raise HTTPException(404, "session not found")


def _steer_payload(steer: dict) -> dict:
    """Return the caller's own steering message, never an operational event payload."""
    return {
        "steer_id": int(steer.get("steer_id") or 0),
        "run_id": str(steer.get("run_id") or ""),
        "status": str(steer.get("status") or "pending"),
        "message": str(steer.get("content") or ""),
        "consumed_stage": str(steer.get("consumed_stage") or ""),
        "created_at": str(steer.get("created_at") or ""),
        "consumed_at": steer.get("consumed_at"),
    }


def _run_payload(request: Request, run: dict, events: list[dict] | None = None) -> dict:
    run_id = str(run.get("run_id") or "")
    payload: dict
    if run_id.startswith("research-"):
        payload = _research_payload(run, events)
    elif run_id.startswith("daily-"):
        payload = _daily_payload(run, events)
    else:
        payload = _chat_payload(run, events)
    thread_id = str(run.get("thread_id") or "")
    if thread_id:
        payload["steers"] = [
            _steer_payload(item)
            for item in request.app.state.agent.sessions.list_run_steers(run_id, thread_id)
        ]
    return payload


@router.get("/health")
def health(request: Request) -> dict[str, str]:
    return {"status": "ok", "model": str(request.app.state.agent.model)}


def _service(request: Request, name: str, label: str):
    service = getattr(request.app.state, name, None)
    if service is None:
        raise HTTPException(503, f"{label} unavailable")
    return service


def _workspace_scheduler(request: Request):
    return _service(request, "workspace_scheduler", "daily keyword service")


def _workspace_settings_payload(request: Request) -> dict:
    paths = _service(request, "workspace_paths", "workspace features")
    cfg = request.app.state.agent.cfg
    stored = paths.read_settings()
    model = str(stored.get("model") or cfg.model).strip() or cfg.model
    return {
        "model": model,
        "rag_enabled": stored.get("rag_enabled") if isinstance(stored.get("rag_enabled"), bool) else cfg.rag_enabled,
        "pdf_max_pages": stored.get("pdf_max_pages") if isinstance(stored.get("pdf_max_pages"), int) and not isinstance(stored.get("pdf_max_pages"), bool) else cfg.pdf_max_pages,
        "daily_search_enabled": stored.get("daily_search_enabled") if isinstance(stored.get("daily_search_enabled"), bool) else cfg.daily_search_enabled,
        "restart_required": True,
    }


@protected.post("/workspace/uploads", response_model=schemas.WorkspaceUploadResponse, status_code=201)
async def upload_workspace_file(
    request: Request,
    file: UploadFile = File(...),
) -> dict:
    """Store one local PDF/image and return an opaque id for a later chat run."""
    try:
        upload = _service(request, "workspace_uploads", "workspace uploads").save(file.filename or "", file.file)
    except UploadValidationError as exc:
        raise HTTPException(422, str(exc)) from exc
    finally:
        await file.close()
    return upload.public_payload()


@protected.get("/workspace/profile", response_model=schemas.ProfileResponse)
def get_workspace_profile(request: Request) -> dict:
    """Expose the persisted user profile without placing it in chat history."""
    profile = getattr(request.app.state.agent, "profile", None)
    if profile is None:
        raise HTTPException(503, "profile service unavailable")
    return {"content": str(profile.read() or "")}


@protected.get("/workspace/papers", response_model=list[schemas.PaperResponse])
def list_workspace_papers(request: Request) -> list[dict]:
    paper_store = getattr(request.app.state.agent, "paper_store", None)
    if paper_store is None:
        return []
    papers = list(paper_store.list_papers())
    relation_store = getattr(request.app.state, "paper_relation_store", None)
    counts = (
        relation_store.counts(paper.get("paper_id", "") for paper in papers)
        if relation_store is not None else {}
    )
    return [
        {**paper, "relation_count": counts.get(str(paper.get("paper_id") or ""), 0)}
        for paper in papers
    ]


@protected.get("/workspace/paper-relations", response_model=list[schemas.PaperRelationResponse])
def list_workspace_paper_relations(request: Request, paper_id: str = "") -> list[dict]:
    """Read the user-confirmed relation index; relation writes stay agent-mediated."""
    return _service(request, "paper_relation_store", "paper relation service").list(paper_id)


def _keyword_payload(item: dict) -> dict:
    return {
        "keyword": item["keyword"], "active": bool(item.get("active", True)),
        "added_at": item["added_at"], "search_status": item.get("search_status", "idle"),
    }


@protected.get("/workspace/daily-keywords", response_model=list[schemas.DailyKeywordResponse])
def list_daily_keywords(request: Request) -> list[dict]:
    return [_keyword_payload(item) for item in _workspace_scheduler(request).list_keywords()]


@protected.post("/workspace/daily-keywords", response_model=schemas.DailyKeywordResponse, status_code=201)
def create_daily_keyword(payload: schemas.DailyKeywordCreateRequest, request: Request) -> dict:
    scheduler = _workspace_scheduler(request)
    keyword = payload.keyword.strip()
    error = scheduler.validate_keyword(keyword)
    if error:
        raise HTTPException(422, error)
    if any(item["keyword"] == keyword for item in scheduler.list_keywords()):
        raise HTTPException(409, "关键词已存在")
    scheduler.add_keyword(keyword)
    return next(_keyword_payload(item) for item in scheduler.list_keywords() if item["keyword"] == keyword)


@protected.delete("/workspace/daily-keywords/{keyword}", status_code=204)
def delete_daily_keyword(keyword: str, request: Request) -> Response:
    scheduler = _workspace_scheduler(request)
    if not any(item["keyword"] == keyword for item in scheduler.list_keywords()):
        raise HTTPException(404, "关键词不存在")
    scheduler.remove_keyword(keyword)
    return Response(status_code=204)


@protected.get("/workspace/daily-digest", response_model=schemas.DailyDigestResponse)
def get_daily_digest(request: Request) -> dict:
    scheduler = _workspace_scheduler(request)
    return {"progress": scheduler.get_progress(), "papers": scheduler.get_today_papers()}


@protected.put("/workspace/daily-papers/status", status_code=204)
def update_daily_paper_status(
    payload: schemas.DailyPaperStatusUpdateRequest,
    request: Request,
) -> Response:
    scheduler = _workspace_scheduler(request)
    if not any(
        item["keyword"] == payload.keyword and item["title"] == payload.title
        for item in scheduler.get_today_papers()
    ):
        raise HTTPException(404, "今日检索结果中未找到该论文")
    scheduler.set_daily_paper_status(payload.keyword, payload.title, payload.status)
    return Response(status_code=204)


@protected.get("/workspace/daily-runs", response_model=list[schemas.RunResponse])
def list_daily_runs(request: Request, limit: int = 20) -> list[dict]:
    scheduler = _workspace_scheduler(request)
    return [_daily_payload(run) for run in scheduler.list_daily_runs(limit=limit)]


@protected.get("/workspace/daily-runs/{run_id}", response_model=schemas.DailyRunDetailResponse)
def get_daily_run_detail(run_id: str, request: Request) -> dict:
    scheduler = _workspace_scheduler(request)
    run = scheduler.get_daily_run(run_id)
    if run is None:
        raise HTTPException(404, "daily run not found")
    return _daily_run_detail_payload(scheduler, run)


@protected.get("/workspace/settings", response_model=schemas.WorkspaceSettingsResponse)
def get_workspace_settings(request: Request) -> dict:
    return _workspace_settings_payload(request)


@protected.put("/workspace/settings", response_model=schemas.WorkspaceSettingsResponse)
def update_workspace_settings(payload: schemas.WorkspaceSettingsUpdateRequest, request: Request) -> dict:
    updates = payload.model_dump(exclude_none=True)
    if "model" in updates:
        updates["model"] = updates["model"].strip()
        if not updates["model"]:
            raise HTTPException(422, "模型不能为空")
    _service(request, "workspace_paths", "workspace features").update_settings(updates)
    return _workspace_settings_payload(request)


@protected.get("/metrics", include_in_schema=False)
def prometheus_metrics(request: Request) -> PlainTextResponse:
    """Expose aggregate operational metrics without any user or model payload."""
    return PlainTextResponse(
        render_prometheus_metrics(request.app),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )


@protected.get("/sessions", response_model=list[schemas.SessionResponse])
def list_sessions(request: Request) -> list[dict]:
    return [_session_payload(item) for item in request.app.state.agent.list_sessions()]


@protected.post("/sessions", response_model=schemas.SessionResponse, status_code=201)
def create_session(payload: schemas.SessionCreateRequest, request: Request) -> dict:
    return _session_payload(request.app.state.agent.create_session(payload.title))


@protected.delete("/sessions/{session_id}", status_code=204)
def delete_session(session_id: str, request: Request) -> Response:
    request.app.state.chat_run_manager.cancel_for_session(session_id)
    research_manager = request.app.state.research_run_manager
    if research_manager:
        research_manager.cancel_for_session(session_id)
    if not request.app.state.agent.delete_session(session_id):
        raise HTTPException(404, "session not found")
    request.app.state.badcase_store.delete_for_session(session_id)
    return Response(status_code=204)


@protected.get("/sessions/{session_id}/messages", response_model=list[schemas.SessionMessageResponse])
def list_session_messages(session_id: str, request: Request) -> list[dict]:
    """Restore only the user-visible turns needed by a stateless web client."""
    _require_session(request, session_id)
    return request.app.state.agent.get_history(session_id)


@protected.get("/sessions/{session_id}/usage", response_model=schemas.SessionUsageResponse)
def get_session_usage(session_id: str, request: Request) -> dict:
    """Return persisted counters without reloading conversation content."""
    _require_session(request, session_id)
    usage = request.app.state.agent.sessions.get_usage(session_id)

    def count(key):
        value = usage.get(key)
        return max(0, int(value)) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0

    return {key: count(key) for key in ("prompt", "completion", "total", "calls", "context_limit")}


@protected.get("/sessions/{session_id}/runs", response_model=list[schemas.RunResponse])
def list_session_runs(session_id: str, request: Request, limit: int = 20) -> list[dict]:
    _require_session(request, session_id)
    chat_runs = request.app.state.chat_run_manager.list_for_session(session_id, limit=limit)
    research_manager = request.app.state.research_run_manager
    research_runs = research_manager.list_for_session(session_id, limit=limit) if research_manager else []
    all_runs = [*chat_runs, *research_runs]
    all_runs.sort(key=lambda item: (str(item.get("updated_at") or ""), str(item.get("created_at") or "")), reverse=True)
    return [_run_payload(request, item) for item in all_runs[:max(1, min(limit, 100))]]


@protected.post("/sessions/{session_id}/chat-runs", response_model=schemas.ChatRunStartResponse, status_code=202)
def create_chat_run(session_id: str, payload: schemas.ChatRunCreateRequest, request: Request) -> dict:
    if not payload.message.strip():
        raise HTTPException(422, "message is blank")
    manager = request.app.state.chat_run_manager
    try:
        run = manager.start(session_id, payload.message)
    except KeyError:
        raise HTTPException(404, "session not found") from None
    except QueueUnavailableError:
        raise HTTPException(503, "chat queue unavailable") from None
    return {
        "run_id": run["run_id"],
        "session_id": session_id,
        "status": run["status"],
        "stream_url": f"/api/v1/runs/{run['run_id']}/events",
    }


@protected.post("/chat", response_model=schemas.RunStartResponse, status_code=202)
def create_chat(payload: schemas.ChatCreateRequest, request: Request) -> dict:
    """Small compatibility-friendly chat facade; ``/runs`` remains canonical."""
    return create_run(
        schemas.RunCreateRequest(kind="chat", session_id=payload.session_id, message=payload.message), request,
    )


@protected.post("/runs", response_model=schemas.RunStartResponse, status_code=202)
def create_run(payload: schemas.RunCreateRequest, request: Request) -> dict:
    """Create any externally runnable task through the one public run contract."""
    try:
        if payload.paper_selections and (payload.kind != "chat" or not (payload.message or "").strip()):
            raise HTTPException(422, "请在普通对话中输入这次引用的问题")
        if payload.kind == "chat":
            if not payload.session_id:
                raise HTTPException(422, "chat requires session_id")
            message = str(payload.message or "").strip()
            if payload.paper_selections:
                library = request.app.state.library_store
                if library is None:
                    raise HTTPException(503, "论文库暂不可用")
                try:
                    message = referenced_message(message, payload.paper_selections, library)
                except KeyError:
                    raise HTTPException(404, "引用的论文已移除，请重新选择") from None
            if payload.upload_id:
                try:
                    message = _service(request, "workspace_uploads", "workspace uploads").agent_message(payload.upload_id, message)
                except KeyError:
                    raise HTTPException(404, "upload not found") from None
            if not message:
                raise HTTPException(422, "chat requires message or upload_id")
            run = request.app.state.chat_run_manager.start(payload.session_id, message)
            session_id = payload.session_id
        elif payload.kind == "research":
            if not payload.session_id or (not payload.resume and not (payload.query or "").strip()):
                raise HTTPException(422, "research requires session_id and query")
            manager = _service(request, "research_run_manager", "research queue")
            run = manager.start(
                payload.session_id, payload.query or "", payload.scope, resume=payload.resume,
            )
            session_id = payload.session_id
        else:
            manager = _service(request, "daily_run_manager", "daily queue")
            run = manager.start(payload.daily_kind or "daily", payload.keyword)
            session_id = None
    except KeyError:
        raise HTTPException(404, "session not found") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    except QueueUnavailableError:
        raise HTTPException(503, "run queue unavailable") from None
    return {
        "run_id": run["run_id"], "kind": payload.kind, "session_id": session_id,
        "project_id": run.get("project_id"),
        "status": run["status"], "stream_url": f"/api/v1/runs/{run['run_id']}/events",
    }


@protected.get("/runs/{run_id}", response_model=schemas.RunResponse)
def get_run(run_id: str, request: Request) -> dict:
    manager, run = _require_run(request, run_id)
    if run.get("research") and hasattr(manager, "projects"):
        run["research"] = {**run["research"], "jobs": manager.projects.jobs(run_id),
                           "activity": manager.projects.activity(run_id)}
    return _run_payload(request, run, _timeline_events(request, run_id, run))


@protected.post("/runs/{run_id}/steers", response_model=schemas.RunSteerResponse, status_code=202)
def create_run_steer(run_id: str, payload: schemas.RunSteerCreateRequest, request: Request) -> dict:
    """Queue a user steering message for the next chat/research model boundary."""
    if not run_id.startswith(("chat-", "research-")):
        raise HTTPException(422, "running guidance is currently available for chat and research runs")
    manager, run = _require_run(request, run_id)
    if run.get("status") not in {"queued", "running", "waiting", "needs_input"}:
        raise HTTPException(409, "only queued or running tasks can receive guidance")
    thread_id = str(run.get("thread_id") or "")
    if not thread_id:
        raise HTTPException(409, "run has no session")
    try:
        steer = request.app.state.agent.sessions.create_run_steer(
            run_id, thread_id, payload.message,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    if run.get("research"):
        manager.control(run_id, "steer", message=payload.message, event_id=f"steer:{steer['steer_id']}")
        request.app.state.agent.sessions.consume_run_steers(run_id, thread_id, stage="research_lead")
        steer["status"] = "consumed"
        steer["consumed_stage"] = "research_lead"
    run_kind = "research" if run_id.startswith("research-") else "chat"
    request.app.state.agent.sessions.add_run_event(
        thread_id, run_id, run_kind, "user", "steer", str(run.get("status") or "running"),
        summary="已收到运行中补充，待下一节点使用", event_type="status",
    )
    broker = getattr(manager, "broker", None)
    if broker is not None:
        try:
            broker.publish(run_id, {
                "type": "status", "status": str(run.get("status") or "running"),
                "stage": "steer_queued", "run_id": run_id,
            })
        except QueueUnavailableError:
            # SQLite has already made the instruction durable.  The worker
            # will read it at its next boundary even if this live update fails.
            pass
    else:
        emit_status = getattr(manager, "emit_status", None)
        if callable(emit_status):
            emit_status(run_id, str(run.get("status") or "running"), stage="steer_queued")
    return _steer_payload(steer)


def _badcase_payload(candidate: dict) -> dict:
    """Return feedback metadata only; the content-free snapshot remains local."""
    return {
        key: candidate.get(key)
        for key in (
            "candidate_id", "run_id", "category", "source", "status", "fingerprint",
            "occurrence_count", "created_at", "updated_at",
        )
    }


@protected.get("/workspace/badcases", response_model=list[schemas.BadcaseCandidateResponse])
def list_badcases(request: Request, limit: int = 50) -> list[dict]:
    """List content-free feedback candidates for the local review workflow."""
    return [
        _badcase_payload(candidate)
        for candidate in request.app.state.badcase_store.list(limit=max(1, min(limit, 100)))
    ]


@protected.post("/runs/{run_id}/badcases", response_model=schemas.BadcaseCandidateResponse)
def create_badcase(
    run_id: str,
    payload: schemas.BadcaseCreateRequest,
    request: Request,
    response: Response,
) -> dict:
    """Mark an existing run for review without copying its input or answer."""
    _, run = _require_run(request, run_id)
    events = _run_events(request, run_id, run)
    candidate, created = request.app.state.badcase_store.create_candidate(
        _run_payload(request, run, events),
        category=payload.category,
        note=payload.note,
    )
    response.status_code = 201 if created else 200
    return _badcase_payload(candidate)


@protected.get("/runs/{run_id}/events")
def stream_run_events(run_id: str, request: Request) -> StreamingResponse:
    manager, _ = _require_run(request, run_id)
    return StreamingResponse(
        manager.stream(run_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@protected.post("/runs/{run_id}/cancel", response_model=schemas.CancelRunResponse)
def cancel_run(run_id: str, request: Request) -> dict:
    try:
        run = _manager_for_run(request, run_id).cancel(run_id)
    except QueueUnavailableError:
        raise HTTPException(503, "run queue unavailable") from None
    if run is None:
        raise HTTPException(409, "run not found")
    return {"run_id": run_id, "status": run["status"]}


router.include_router(protected)
