from __future__ import annotations

import asyncio
import json
import time
import uuid
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple
from urllib.parse import urlparse
from xml.sax.saxutils import escape as xml_escape

from app.agent.contracts import ChatMessage, DocSpec, SlidePlan
from app.config import Settings


@dataclass
class DocumentResult:
    token: str
    url: str
    revision: int
    title: str


@dataclass
class PresentationResult:
    presentation_id: str
    url: str
    revision: int
    title: str


@dataclass
class SlideResult:
    slide_id: str
    revision: int


class FeishuApiError(RuntimeError):
    def __init__(self, operation: str, payload: Dict[str, Any], status_code: Optional[int] = None) -> None:
        code = payload.get("code")
        msg = payload.get("msg") or payload.get("message") or payload.get("error")
        detail = f"Feishu API {operation} failed"
        if status_code is not None:
            detail += f" status={status_code}"
        if code is not None:
            detail += f" code={code}"
        if msg:
            detail += f" msg={msg}"
        super().__init__(detail)
        self.operation = operation
        self.payload = payload
        self.status_code = status_code


def parse_feishu_message_text(content: Any) -> str:
    """Normalize Feishu IM content JSON into compact text for the agent."""
    if content is None:
        return ""
    if not isinstance(content, str):
        return str(content)
    raw = content.strip()
    if not raw:
        return ""
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return raw
    return _collect_text(parsed).strip() or raw


def _collect_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return " ".join(filter(None, (_collect_text(item) for item in value)))
    if isinstance(value, dict):
        if isinstance(value.get("text"), str):
            return value["text"]
        if isinstance(value.get("content"), str):
            return value["content"]
        parts: List[str] = []
        for key in ("title", "content", "elements", "tag", "href"):
            if key in value:
                parts.append(_collect_text(value[key]))
        return " ".join(filter(None, parts))
    return str(value)


class FeishuGateway:
    async def list_message_context(
        self, chat_id: str, message_id: str, limit: int = 20
    ) -> List[ChatMessage]:
        raise NotImplementedError

    async def send_message(self, chat_id: str, text: str) -> Dict[str, str]:
        raise NotImplementedError

    async def send_auth_prompt(self, chat_id: str, auth_url: str) -> Dict[str, str]:
        raise NotImplementedError

    async def upsert_document(
        self,
        user_open_id: str,
        doc_spec: DocSpec,
        existing_token: Optional[str] = None,
    ) -> DocumentResult:
        raise NotImplementedError

    async def create_presentation(
        self, user_open_id: str, title: str
    ) -> PresentationResult:
        raise NotImplementedError

    async def create_slide(
        self, presentation_id: str, page_number: int
    ) -> SlideResult:
        raise NotImplementedError

    async def apply_slide_plan(
        self, presentation_id: str, slide_id: str, slide_plan: SlidePlan
    ) -> Dict[str, object]:
        raise NotImplementedError

    async def update_slide(
        self, presentation_id: str, slide_id: str, slide_plan: SlidePlan
    ) -> Dict[str, object]:
        raise NotImplementedError

    async def grant_chat_view_access(
        self, token: str, token_type: str, chat_id: str
    ) -> Dict[str, object]:
        raise NotImplementedError


class MockFeishuGateway(FeishuGateway):
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._doc_counter = _Counter()
        self._presentation_counter = _Counter()
        self._slide_counter = _Counter()

    async def list_message_context(
        self, chat_id: str, message_id: str, limit: int = 20
    ) -> List[ChatMessage]:
        base = [
            ChatMessage(
                message_id=f"{message_id}-0",
                chat_id=chat_id,
                sender_open_id="ou_user_a",
                text="大家把这个需求整理成比赛演示方案，最好能自动生成文档和PPT。",
                timestamp_ms=1,
            ),
            ChatMessage(
                message_id=f"{message_id}-1",
                chat_id=chat_id,
                sender_open_id="ou_user_b",
                text="需要覆盖飞书 IM、文档、汇报材料，并强调多端协同。",
                timestamp_ms=2,
            ),
            ChatMessage(
                message_id=f"{message_id}-2",
                chat_id=chat_id,
                sender_open_id="ou_user_c",
                text="中午吃什么？",
                timestamp_ms=3,
            ),
            ChatMessage(
                message_id=f"{message_id}-3",
                chat_id=chat_id,
                sender_open_id="ou_user_a",
                text="这里有个参考链接 https://example.com/reference 也一起纳入。",
                timestamp_ms=4,
            ),
            ChatMessage(
                message_id=message_id,
                chat_id=chat_id,
                sender_open_id="ou_trigger",
                text="请 @Agent-Pilot 帮我直接生成初版文档和 6 页 PPT。",
                mentions=[self.settings.feishu_bot_name],
                timestamp_ms=5,
            ),
        ]
        return base[:limit]

    async def send_message(self, chat_id: str, text: str) -> Dict[str, str]:
        return {"chat_id": chat_id, "message": text}

    async def send_auth_prompt(self, chat_id: str, auth_url: str) -> Dict[str, str]:
        return {"chat_id": chat_id, "auth_url": auth_url}

    async def upsert_document(
        self,
        user_open_id: str,
        doc_spec: DocSpec,
        existing_token: Optional[str] = None,
    ) -> DocumentResult:
        token = existing_token or f"doc_mock_{self._doc_counter.next()}"
        return DocumentResult(
            token=token,
            url=f"{self.settings.base_url}/mock/docs/{token}",
            revision=1,
            title=doc_spec.title,
        )

    async def create_presentation(
        self, user_open_id: str, title: str
    ) -> PresentationResult:
        presentation_id = f"slides_mock_{self._presentation_counter.next()}"
        return PresentationResult(
            presentation_id=presentation_id,
            url=f"{self.settings.base_url}/mock/slides/{presentation_id}",
            revision=1,
            title=title,
        )

    async def create_slide(
        self, presentation_id: str, page_number: int
    ) -> SlideResult:
        slide_id = f"{presentation_id}_slide_{self._slide_counter.next()}"
        return SlideResult(slide_id=slide_id, revision=page_number)

    async def apply_slide_plan(
        self, presentation_id: str, slide_id: str, slide_plan: SlidePlan
    ) -> Dict[str, object]:
        return {
            "presentation_id": presentation_id,
            "slide_id": slide_id,
            "page_number": slide_plan.page_number,
            "applied_ops": self._slide_ops(slide_plan),
        }

    async def update_slide(
        self, presentation_id: str, slide_id: str, slide_plan: SlidePlan
    ) -> Dict[str, object]:
        return {
            "presentation_id": presentation_id,
            "slide_id": slide_id,
            "page_number": slide_plan.page_number,
            "updated_ops": self._slide_ops(slide_plan),
        }

    async def grant_chat_view_access(
        self, token: str, token_type: str, chat_id: str
    ) -> Dict[str, object]:
        return {"token": token, "token_type": token_type, "chat_id": chat_id}

    @staticmethod
    def _slide_ops(slide_plan: SlidePlan) -> List[Dict[str, object]]:
        return [
            {"op": "upsert_title", "text": slide_plan.title, "layout": slide_plan.layout},
            {"op": "upsert_bullets", "items": slide_plan.bullets},
            {"op": "upsert_emphasis", "text": slide_plan.emphasis},
            {"op": "upsert_notes", "items": slide_plan.notes},
        ]


class LiveFeishuGateway(FeishuGateway):
    """Bot-first gateway backed by the official lark-oapi SDK."""

    def __init__(self, settings: Settings) -> None:
        if not settings.feishu_app_id or not settings.feishu_app_secret:
            raise RuntimeError("FEISHU_APP_ID and FEISHU_APP_SECRET are required when APP_MOCK_MODE=false.")
        if _looks_like_tenant_web_domain(settings.feishu_api_base_url):
            raise RuntimeError(
                "FEISHU_API_BASE_URL must be https://open.feishu.cn. "
                "Put your tenant document domain, for example https://bytedance.larkoffice.com, "
                "in FEISHU_WEB_BASE_URL."
            )

        self.settings = settings
        import lark_oapi as lark
        from lark_oapi.core.enum import LogLevel

        self._lark = lark
        self._sdk_client = (
            lark.Client.builder()
            .app_id(settings.feishu_app_id)
            .app_secret(settings.feishu_app_secret)
            .domain(settings.feishu_api_base_url.rstrip("/"))
            .timeout(30)
            .log_level(LogLevel.INFO)
            .build()
        )

    async def close(self) -> None:
        return None

    async def list_message_context(
        self, chat_id: str, message_id: str, limit: int = 20
    ) -> List[ChatMessage]:
        return await asyncio.to_thread(self._list_message_context_sync, chat_id, message_id, limit)

    async def send_message(self, chat_id: str, text: str) -> Dict[str, str]:
        return await asyncio.to_thread(self._send_message_sync, chat_id, text)

    async def send_auth_prompt(self, chat_id: str, auth_url: str) -> Dict[str, str]:
        return await self.send_message(chat_id, f"请先完成授权：{auth_url}")

    async def upsert_document(
        self,
        user_open_id: str,
        doc_spec: DocSpec,
        existing_token: Optional[str] = None,
    ) -> DocumentResult:
        return await asyncio.to_thread(self._upsert_document_sync, doc_spec, existing_token)

    async def create_presentation(
        self, user_open_id: str, title: str
    ) -> PresentationResult:
        return await asyncio.to_thread(self._create_presentation_sync, title)

    async def create_slide(
        self, presentation_id: str, page_number: int
    ) -> SlideResult:
        return await asyncio.to_thread(self._create_slide_sync, presentation_id, page_number)

    async def apply_slide_plan(
        self, presentation_id: str, slide_id: str, slide_plan: SlidePlan
    ) -> Dict[str, object]:
        return await asyncio.to_thread(
            self._patch_slide_sync,
            "apply_slide_plan",
            presentation_id,
            slide_id,
            slide_plan,
            False,
        )

    async def update_slide(
        self, presentation_id: str, slide_id: str, slide_plan: SlidePlan
    ) -> Dict[str, object]:
        return await asyncio.to_thread(
            self._patch_slide_sync,
            "update_slide",
            presentation_id,
            slide_id,
            slide_plan,
            True,
        )

    async def grant_chat_view_access(
        self, token: str, token_type: str, chat_id: str
    ) -> Dict[str, object]:
        return await asyncio.to_thread(self._grant_chat_view_access_sync, token, token_type, chat_id)

    def _list_message_context_sync(
        self, chat_id: str, message_id: str, limit: int
    ) -> List[ChatMessage]:
        now = int(time.time())
        payload = self._request_json(
            "list_message_context",
            "GET",
            "/open-apis/im/v1/messages",
            queries=[
                ("container_id_type", "chat"),
                ("container_id", chat_id),
                ("start_time", str(now - 3 * 24 * 60 * 60)),
                ("end_time", str(now + 60)),
                ("sort_type", "ByCreateTimeAsc"),
                ("page_size", str(max(1, min(limit, 50)))),
            ],
        )
        items = payload.get("data", {}).get("items") or []
        messages = [self._chat_message_from_item(item, chat_id) for item in items]
        messages = [item for item in messages if item.text or item.message_id == message_id]
        return messages[-limit:]

    def _send_message_sync(self, chat_id: str, text: str) -> Dict[str, str]:
        payload = self._request_json(
            "send_message",
            "POST",
            "/open-apis/im/v1/messages",
            queries=[("receive_id_type", "chat_id")],
            body={
                "receive_id": chat_id,
                "msg_type": "text",
                "content": json.dumps({"text": text}, ensure_ascii=False),
                "uuid": str(uuid.uuid4()),
            },
        )
        data = payload.get("data", {})
        return {
            "chat_id": chat_id,
            "message_id": str(data.get("message_id") or ""),
        }

    def _upsert_document_sync(
        self, doc_spec: DocSpec, existing_token: Optional[str] = None
    ) -> DocumentResult:
        if existing_token:
            self._append_doc_blocks(existing_token, doc_spec, revision=-1)
            return DocumentResult(
                token=existing_token,
                url=self._doc_url(existing_token),
                revision=-1,
                title=doc_spec.title,
            )

        payload = self._request_json(
            "create_document",
            "POST",
            "/open-apis/docx/v1/documents",
            body={"title": doc_spec.title},
        )
        document = payload.get("data", {}).get("document") or {}
        document_id = str(document.get("document_id") or "")
        if not document_id:
            raise FeishuApiError("create_document", {"code": "missing_document_id", "msg": payload})
        revision = int(document.get("revision_id") or 0)
        self._append_doc_blocks(document_id, doc_spec, revision=revision)
        return DocumentResult(
            token=document_id,
            url=self._doc_url(document_id),
            revision=revision,
            title=str(document.get("title") or doc_spec.title),
        )

    def _append_doc_blocks(self, document_id: str, doc_spec: DocSpec, revision: int) -> None:
        blocks = self._doc_blocks(doc_spec)
        if not blocks:
            return
        queries: List[Tuple[str, str]] = [("client_token", str(uuid.uuid4()))]
        if revision >= 0:
            queries.append(("document_revision_id", str(revision)))
        self._request_json(
            "append_document_blocks",
            "POST",
            "/open-apis/docx/v1/documents/:document_id/blocks/:block_id/children",
            paths={"document_id": document_id, "block_id": document_id},
            queries=queries,
            body={"children": blocks, "index": 0},
        )

    def _create_presentation_sync(self, title: str) -> PresentationResult:
        payload = self._request_json(
            "create_presentation",
            "POST",
            self.settings.feishu_slides_create_uri,
            body={"xml_presentation": {"content": self._presentation_xml(title)}},
        )

        data = payload.get("data", {})
        presentation = data.get("xml_presentation") or data.get("presentation") or {}
        presentation_id = str(
            data.get("xml_presentation_id")
            or data.get("presentation_id")
            or presentation.get("xml_presentation_id")
            or presentation.get("presentation_id")
            or presentation.get("id")
            or ""
        )
        if not presentation_id:
            raise FeishuApiError("create_presentation", {"code": "missing_xml_presentation_id", "msg": payload})
        revision = int(data.get("revision_id") or presentation.get("revision_id") or 0)
        return PresentationResult(
            presentation_id=presentation_id,
            url=str(data.get("url") or self._slides_url(presentation_id)),
            revision=revision,
            title=str(data.get("title") or presentation.get("title") or title),
        )

    def _create_slide_sync(self, presentation_id: str, page_number: int) -> SlideResult:
        payload = self._request_json(
            "create_slide",
            "POST",
            self.settings.feishu_slides_slide_create_uri,
            paths={"xml_presentation_id": presentation_id},
            queries=[("revision_id", "-1")],
            body={"slide": {"content": self._blank_slide_xml(page_number)}},
        )
        data = payload.get("data", {})
        slide_id = str(data.get("slide_id") or "")
        if not slide_id:
            raise FeishuApiError("create_slide", {"code": "missing_slide_id", "msg": payload})
        return SlideResult(slide_id=slide_id, revision=int(data.get("revision_id") or page_number))

    def _patch_slide_sync(
        self,
        operation: str,
        presentation_id: str,
        slide_id: str,
        slide_plan: SlidePlan,
        replace_existing: bool,
    ) -> Dict[str, object]:
        parts = self._slide_parts(slide_plan, replace_existing=replace_existing)
        try:
            payload = self._request_json(
                operation,
                "POST",
                self.settings.feishu_slides_slide_replace_uri,
                paths={"xml_presentation_id": presentation_id},
                queries=[("slide_id", slide_id), ("revision_id", "-1")],
                body={
                    "comment": f"Agent-Pilot {operation} page {slide_plan.page_number}",
                    "parts": parts,
                },
            )
        except FeishuApiError:
            if not replace_existing:
                raise
            parts = self._slide_parts(slide_plan, replace_existing=False)
            payload = self._request_json(
                f"{operation}_fallback_insert",
                "POST",
                self.settings.feishu_slides_slide_replace_uri,
                paths={"xml_presentation_id": presentation_id},
                queries=[("slide_id", slide_id), ("revision_id", "-1")],
                body={
                    "comment": f"Agent-Pilot fallback insert page {slide_plan.page_number}",
                    "parts": parts,
                },
            )
        return {
            "presentation_id": presentation_id,
            "slide_id": slide_id,
            "page_number": slide_plan.page_number,
            "parts_count": len(parts),
            "revision_id": payload.get("data", {}).get("revision_id"),
        }

    def _grant_chat_view_access_sync(self, token: str, token_type: str, chat_id: str) -> Dict[str, object]:
        payload = self._request_json(
            "grant_chat_view_access",
            "POST",
            "/open-apis/drive/v1/permissions/:token/members",
            paths={"token": token},
            queries=[("type", token_type), ("need_notification", "false")],
            body={
                "member_type": "openchat",
                "member_id": chat_id,
                "perm": "view",
                "type": "chat",
            },
        )
        return {"token": token, "token_type": token_type, "chat_id": chat_id, "data": payload.get("data", {})}

    def _request_json(
        self,
        operation: str,
        method: str,
        uri: str,
        *,
        paths: Optional[Dict[str, str]] = None,
        queries: Optional[List[Tuple[str, str]]] = None,
        body: Optional[Dict[str, Any]] = None,
        token_types: Optional[Set[Any]] = None,
    ) -> Dict[str, Any]:
        from lark_oapi.core.enum import AccessTokenType, HttpMethod
        from lark_oapi.core.model import BaseRequest

        http_method = getattr(HttpMethod, method.upper())
        request = (
            BaseRequest.builder()
            .http_method(http_method)
            .uri(uri)
            .token_types(token_types or {AccessTokenType.TENANT})
            .paths(paths or {})
            .queries(queries or [])
            .headers({"Content-Type": "application/json; charset=utf-8"})
            .body(body)
            .build()
        )
        response = self._sdk_client.request(request)
        payload = self._parse_sdk_response(response)
        status_code = getattr(getattr(response, "raw", None), "status_code", None)
        code = payload.get("code")
        ok_by_code = code is None or code == 0
        ok_by_status = status_code is None or 200 <= status_code < 300
        if not ok_by_code or not ok_by_status:
            raise FeishuApiError(operation, payload, status_code=status_code)
        return payload

    @staticmethod
    def _parse_sdk_response(response: Any) -> Dict[str, Any]:
        raw = getattr(response, "raw", None)
        content = getattr(raw, "content", None)
        if content:
            try:
                return json.loads(content.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return {"code": getattr(response, "code", None), "msg": str(content)}
        return {"code": getattr(response, "code", None), "msg": getattr(response, "msg", None)}

    def _chat_message_from_item(self, item: Dict[str, Any], fallback_chat_id: str) -> ChatMessage:
        sender = item.get("sender") or {}
        body = item.get("body") or {}
        mentions = item.get("mentions") or []
        return ChatMessage(
            message_id=str(item.get("message_id") or ""),
            chat_id=str(item.get("chat_id") or fallback_chat_id),
            sender_open_id=str(sender.get("id") or sender.get("open_id") or ""),
            text=parse_feishu_message_text(body.get("content") or item.get("content") or ""),
            mentions=[str(mention.get("name") or "") for mention in mentions if mention.get("name")],
            thread_id=item.get("thread_id"),
            parent_message_id=item.get("parent_id"),
            timestamp_ms=int(item.get("create_time") or 0),
        )

    @staticmethod
    def _doc_blocks(doc_spec: DocSpec) -> List[Dict[str, Any]]:
        blocks: List[Dict[str, Any]] = []
        for section in doc_spec.sections:
            blocks.append(_doc_text_block(4, "heading2", section.title))
            if section.summary:
                blocks.append(_doc_text_block(2, "text", section.summary))
            for bullet in section.bullets:
                blocks.append(_doc_text_block(12, "bullet", bullet))
        return blocks

    @staticmethod
    def _blank_slide_xml(page_number: int) -> str:
        tone = "linear-gradient(135deg,rgba(248,250,252,1) 0%,rgba(226,232,240,1) 100%)"
        return (
            '<slide xmlns="http://www.larkoffice.com/sml/2.0">'
            "<style><fill><fillColor color=\"%s\"/></fill></style>"
            "<data></data>"
            "</slide>"
        ) % tone

    @staticmethod
    def _presentation_xml(title: str) -> str:
        return (
            '<presentation xmlns="http://www.larkoffice.com/sml/2.0" width="960" height="540">'
            f"<title>{_xml_text(title)}</title>"
            "</presentation>"
        )

    def _slide_parts(self, slide_plan: SlidePlan, *, replace_existing: bool) -> List[Dict[str, str]]:
        page = max(1, min(99, int(slide_plan.page_number)))
        title_id = f"t{page:02d}"
        bullet_id = f"b{page:02d}"
        emphasis_id = f"e{page:02d}"
        notes_id = f"n{page:02d}"
        hint_id = f"h{page:02d}"

        title, bullets, emphasis, notes, hint = self._layout_blocks(
            slide_plan,
            title_id=title_id,
            bullet_id=bullet_id,
            emphasis_id=emphasis_id,
            notes_id=notes_id,
            hint_id=hint_id,
        )
        xml_blocks: List[Tuple[str, str]] = [
            (title_id, title),
            (bullet_id, bullets),
            (emphasis_id, emphasis),
            (notes_id, notes),
        ]
        if hint:
            xml_blocks.append((hint_id, hint))

        if replace_existing:
            return [
                {"action": "block_replace", "block_id": block_id, "replacement": xml}
                for block_id, xml in xml_blocks
            ]
        return [{"action": "block_insert", "insertion": xml} for _, xml in xml_blocks]

    def _layout_blocks(
        self,
        slide_plan: SlidePlan,
        *,
        title_id: str,
        bullet_id: str,
        emphasis_id: str,
        notes_id: str,
        hint_id: str,
    ) -> Tuple[str, str, str, str, str]:
        layout = (slide_plan.layout or "summary").lower()
        if layout == "cover":
            title = _shape_xml(title_id, slide_plan.title, 90, 140, 780, 120, "title", font_size=42)
            bullets = _shape_xml(bullet_id, " / ".join(slide_plan.bullets[:3]), 140, 280, 680, 90, "body", font_size=22)
            emphasis = _shape_xml(emphasis_id, slide_plan.emphasis, 180, 390, 600, 70, "headline", font_size=24, fill=True)
        elif layout in {"two-column", "process"}:
            title = _shape_xml(title_id, slide_plan.title, 70, 48, 820, 80, "title", font_size=34)
            bullets = _shape_xml(bullet_id, "", 70, 150, 410, 300, "body", font_size=19, bullets=slide_plan.bullets)
            emphasis = _shape_xml(emphasis_id, slide_plan.emphasis, 520, 165, 340, 210, "headline", font_size=23, fill=True)
        else:
            title = _shape_xml(title_id, slide_plan.title, 70, 55, 820, 78, "title", font_size=34)
            bullets = _shape_xml(bullet_id, "", 85, 160, 760, 260, "body", font_size=20, bullets=slide_plan.bullets)
            emphasis = _shape_xml(emphasis_id, slide_plan.emphasis, 90, 430, 740, 60, "headline", font_size=22, fill=True)

        notes_text = "；".join(slide_plan.notes[:3]) if slide_plan.notes else "讲述时强调业务价值、协作路径和下一步。"
        notes = _shape_xml(notes_id, f"讲稿提示：{notes_text}", 70, 500, 820, 28, "caption", font_size=12)
        hint = ""
        if slide_plan.optional_chart_table_hint:
            hint = _shape_xml(
                hint_id,
                f"图表/表格提示：{slide_plan.optional_chart_table_hint}",
                520,
                385,
                340,
                60,
                "caption",
                font_size=13,
            )
        return title, bullets, emphasis, notes, hint

    def _doc_url(self, document_id: str) -> str:
        return f"{self.settings.feishu_web_base_url.rstrip('/')}/docx/{document_id}"

    def _slides_url(self, presentation_id: str) -> str:
        return f"{self.settings.feishu_web_base_url.rstrip('/')}/slides/{presentation_id}"


class _Counter:
    def __init__(self) -> None:
        self.value = 0

    def next(self) -> int:
        self.value += 1
        return self.value


def _doc_text_block(block_type: int, field: str, text: str) -> Dict[str, Any]:
    return {
        "block_type": block_type,
        field: {"elements": [{"text_run": {"content": text}}]},
    }


def _shape_xml(
    block_id_prefix: str,
    text: str,
    x: int,
    y: int,
    width: int,
    height: int,
    text_type: str,
    *,
    font_size: int,
    bullets: Optional[Sequence[str]] = None,
    fill: bool = False,
) -> str:
    block_id = block_id_prefix
    fill_xml = ""
    border_xml = ""
    if fill:
        fill_xml = '<fill><fillColor color="rgba(30,60,114,0.10)"/></fill>'
        border_xml = '<border color="rgba(30,60,114,0.35)" width="1"/>'
    if bullets:
        content = "<ul>" + "".join(f"<li><p>{_xml_text(item)}</p></li>" for item in bullets[:6]) + "</ul>"
    else:
        content = f"<p>{_xml_text(text)}</p>"
    return (
        f'<shape id="{block_id}" type="text" topLeftX="{x}" topLeftY="{y}" '
        f'width="{width}" height="{height}">'
        f"{fill_xml}{border_xml}"
        f'<content textType="{text_type}" fontSize="{font_size}" color="rgb(15,23,42)">'
        f"{content}"
        "</content>"
        "</shape>"
    )


def _xml_text(value: Any) -> str:
    return xml_escape(str(value or ""), {'"': "&quot;"})


def _looks_like_tenant_web_domain(value: str) -> bool:
    host = urlparse(value).netloc.lower()
    if not host:
        return False
    return host != "open.feishu.cn" and (
        host.endswith(".larkoffice.com") or host.endswith(".feishu.cn")
    )


def build_feishu_gateway(settings: Settings) -> FeishuGateway:
    if settings.mock_mode:
        return MockFeishuGateway(settings)
    return LiveFeishuGateway(settings)
