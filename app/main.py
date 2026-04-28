from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.agent.planner import AgentPlanner
from app.agent.structured import StructuredCaller
from app.api.routes import router
from app.config import get_settings
from app.db.repository import RunRepository
from app.db.session import Database
from app.integrations.feishu.client import build_feishu_gateway
from app.integrations.feishu.listener import FeishuLongConnectionListener
from app.worker.service import TaskRunService


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title=settings.app_name)

    database = Database(settings.database_url)
    database.init()
    structured_caller = StructuredCaller(settings)
    planner = AgentPlanner(structured_caller)
    feishu_gateway = build_feishu_gateway(settings)
    task_service = TaskRunService(settings, database, planner, feishu_gateway)

    app.state.settings = settings
    app.state.database = database
    app.state.structured_caller = structured_caller
    app.state.planner = planner
    app.state.feishu_gateway = feishu_gateway
    app.state.task_service = task_service
    app.state.repository_factory = RunRepository

    app.include_router(router)

    static_dir = Path(__file__).resolve().parent / "static"
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

    @app.on_event("startup")
    async def startup_event() -> None:
        if settings.mock_mode or not settings.feishu_enable_ws_listener:
            return
        listener = FeishuLongConnectionListener(
            settings=settings,
            task_service=task_service,
            main_loop=asyncio.get_running_loop(),
        )
        listener.start()
        app.state.feishu_ws_listener = listener

    @app.on_event("shutdown")
    async def shutdown_event() -> None:
        listener = getattr(app.state, "feishu_ws_listener", None)
        if listener is not None:
            listener.stop()
        await structured_caller.close()
        close = getattr(feishu_gateway, "close", None)
        if close is not None:
            result = close()
            if hasattr(result, "__await__"):
                await result

    return app
