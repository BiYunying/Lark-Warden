from __future__ import annotations

import asyncio
import logging
import threading
from typing import Any, Dict, List
from urllib.parse import urlparse

from app.config import Settings
from app.integrations.feishu.client import parse_feishu_message_text
from app.worker.service import TaskRunService

logger = logging.getLogger(__name__)


class FeishuLongConnectionListener:
    """Runs the official Feishu/Lark SDK WebSocket client beside FastAPI."""

    def __init__(
        self,
        settings: Settings,
        task_service: TaskRunService,
        main_loop: asyncio.AbstractEventLoop,
    ) -> None:
        self.settings = settings
        self.task_service = task_service
        self.main_loop = main_loop
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None:
            return
        if not self.settings.feishu_app_id or not self.settings.feishu_app_secret:
            logger.warning("Feishu WebSocket listener skipped: missing app id or secret.")
            return
        if _looks_like_tenant_web_domain(self.settings.feishu_api_base_url):
            logger.error(
                "Feishu WebSocket listener skipped: FEISHU_API_BASE_URL must be "
                "https://open.feishu.cn, not your tenant document domain. Put your "
                "tenant domain in FEISHU_WEB_BASE_URL instead."
            )
            return
        self._thread = threading.Thread(
            target=self._run_sdk_client,
            name="feishu-sdk-ws-listener",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        # lark-oapi 1.x exposes start() as a blocking loop without a public stop API.
        # The daemon thread exits with the local dev server process.
        return None

    def _run_sdk_client(self) -> None:
        sdk_loop = asyncio.new_event_loop()
        asyncio.set_event_loop(sdk_loop)

        import lark_oapi as lark
        import lark_oapi.ws.client as ws_client_module
        from lark_oapi.core.enum import LogLevel
        from lark_oapi.event.dispatcher_handler import EventDispatcherHandler

        # The SDK stores a module-level loop. Rebinding it inside this daemon
        # thread keeps the WebSocket loop isolated from FastAPI's event loop.
        ws_client_module.loop = sdk_loop

        handler = (
            EventDispatcherHandler.builder(
                self.settings.feishu_encrypt_key,
                self.settings.feishu_verification_token,
            )
            .register_p2_im_message_receive_v1(self._on_im_message)
            .build()
        )
        client = lark.ws.Client(
            self.settings.feishu_app_id,
            self.settings.feishu_app_secret,
            log_level=LogLevel.INFO,
            event_handler=handler,
            domain=self.settings.feishu_api_base_url.rstrip("/"),
            auto_reconnect=True,
        )
        logger.info("Starting Feishu SDK WebSocket listener.")
        client.start()

    def _on_im_message(self, event: Any) -> None:
        payload = self._sdk_event_to_payload(event)
        future = asyncio.run_coroutine_threadsafe(
            self._process_payload(payload),
            self.main_loop,
        )
        future.add_done_callback(self._log_future_error)

    async def _process_payload(self, payload: Dict[str, Any]) -> None:
        result = await self.task_service.ingest_feishu_event(payload)
        if result is None or result.duplicate:
            return
        await self.task_service.process_run(result.run_id)

    @staticmethod
    def _log_future_error(future: asyncio.Future) -> None:
        try:
            future.result()
        except Exception:
            logger.exception("Feishu event processing failed.")

    def _sdk_event_to_payload(self, sdk_event: Any) -> Dict[str, Any]:
        header = getattr(sdk_event, "header", None)
        event = getattr(sdk_event, "event", None)
        sender = getattr(event, "sender", None)
        message = getattr(event, "message", None)
        sender_id = getattr(sender, "sender_id", None)
        content = getattr(message, "content", "") or ""

        return {
            "header": {
                "event_id": getattr(header, "event_id", None) or getattr(message, "message_id", ""),
                "event_type": getattr(header, "event_type", None) or "im.message.receive_v1",
                "create_time": getattr(header, "create_time", None),
                "tenant_key": getattr(header, "tenant_key", None),
                "app_id": getattr(header, "app_id", None),
            },
            "event": {
                "sender": {
                    "sender_id": {
                        "open_id": getattr(sender_id, "open_id", None),
                        "user_id": getattr(sender_id, "user_id", None),
                        "union_id": getattr(sender_id, "union_id", None),
                    },
                    "sender_type": getattr(sender, "sender_type", None),
                    "tenant_key": getattr(sender, "tenant_key", None),
                },
                "message": {
                    "message_id": getattr(message, "message_id", None),
                    "root_id": getattr(message, "root_id", None),
                    "parent_id": getattr(message, "parent_id", None),
                    "create_time": getattr(message, "create_time", None),
                    "update_time": getattr(message, "update_time", None),
                    "chat_id": getattr(message, "chat_id", None),
                    "thread_id": getattr(message, "thread_id", None),
                    "chat_type": getattr(message, "chat_type", "group"),
                    "message_type": getattr(message, "message_type", None),
                    "content": parse_feishu_message_text(content),
                    "raw_content": content,
                    "mentions": self._mentions(getattr(message, "mentions", None) or []),
                },
            },
        }

    @staticmethod
    def _mentions(items: List[Any]) -> List[Dict[str, Any]]:
        mentions: List[Dict[str, Any]] = []
        for item in items:
            mention_id = getattr(item, "id", None)
            mentions.append(
                {
                    "key": getattr(item, "key", None),
                    "name": getattr(item, "name", None),
                    "id": {
                        "open_id": getattr(mention_id, "open_id", None),
                        "user_id": getattr(mention_id, "user_id", None),
                        "union_id": getattr(mention_id, "union_id", None),
                    },
                    "tenant_key": getattr(item, "tenant_key", None),
                }
            )
        return mentions


def _looks_like_tenant_web_domain(value: str) -> bool:
    host = urlparse(value).netloc.lower()
    if not host:
        return False
    return host != "open.feishu.cn" and (
        host.endswith(".larkoffice.com") or host.endswith(".feishu.cn")
    )
