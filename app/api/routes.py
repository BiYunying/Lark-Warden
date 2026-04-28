from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, AsyncGenerator, Dict, Optional

from fastapi.encoders import jsonable_encoder
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel

router = APIRouter()

TEMPLATE_DIR = Path(__file__).resolve().parent.parent / "templates"
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


class RunActionRequest(BaseModel):
    action: str
    approval_key: Optional[str] = None
    section_slug: Optional[str] = None
    page_number: Optional[int] = None


@router.get("/")
async def root() -> RedirectResponse:
    return RedirectResponse(url="/docs")


@router.get("/healthz")
async def healthcheck() -> Dict[str, str]:
    return {"status": "ok"}


@router.post("/api/feishu/events")
async def receive_feishu_event(request: Request) -> JSONResponse:
    payload = await request.json()
    if "challenge" in payload:
        return JSONResponse({"challenge": payload["challenge"]})

    service = request.app.state.task_service
    result = await service.ingest_feishu_event(payload)
    if result is None:
        return JSONResponse({"ok": True, "ignored": True})
    if result.duplicate:
        return JSONResponse({"ok": True, "duplicate": True})

    asyncio.create_task(service.process_run(result.run_id))
    return JSONResponse({"ok": True, "run_id": result.run_id})


@router.get("/api/feishu/oauth/callback")
async def oauth_callback(request: Request, code: Optional[str] = None, state: Optional[str] = None) -> JSONResponse:
    if code is None:
        return JSONResponse({"ok": False, "error": "missing_code"}, status_code=400)
    service = request.app.state.task_service
    with service.database.session() as session:
        repo = request.app.state.repository_factory(session)
        repo.upsert_oauth_account(
            user_open_id=state or "oauth-user",
            access_token=f"oauth-token-{code}",
            scopes=["docs", "slides", "im"],
            metadata_json={"code": code},
        )
        repo.commit()
    return JSONResponse({"ok": True, "message": "OAuth account saved."})


@router.get("/api/runs/{run_id}")
async def get_run(run_id: str, request: Request) -> JSONResponse:
    service = request.app.state.task_service
    payload = service.get_run_payload(run_id)
    if payload is None:
        raise HTTPException(status_code=404, detail="Run not found")
    return JSONResponse(jsonable_encoder(payload))


@router.get("/api/runs/{run_id}/stream")
async def stream_run(run_id: str, request: Request) -> StreamingResponse:
    service = request.app.state.task_service

    async def event_generator() -> AsyncGenerator[str, None]:
        last_sequence = 0
        while True:
            if await request.is_disconnected():
                break
            events = service.list_events_after(run_id, last_sequence)
            for event in events:
                last_sequence = max(last_sequence, event["sequence"])
                yield f"event: update\ndata: {json.dumps(jsonable_encoder(event), ensure_ascii=False)}\n\n"
            await asyncio.sleep(1)

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@router.post("/api/runs/{run_id}/actions")
async def run_action(run_id: str, body: RunActionRequest, request: Request) -> JSONResponse:
    service = request.app.state.task_service
    payload = {
        "approval_key": body.approval_key,
        "section_slug": body.section_slug,
        "page_number": body.page_number,
    }
    asyncio.create_task(service.perform_action(run_id, body.action, payload))
    return JSONResponse({"ok": True, "scheduled": True})


@router.get("/dashboard/runs/{run_id}")
async def dashboard_run(run_id: str) -> HTMLResponse:
    template = (TEMPLATE_DIR / "run.html").read_text(encoding="utf-8")
    html = template.replace("__RUN_ID__", run_id)
    return HTMLResponse(html)
