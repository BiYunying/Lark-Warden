from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional, Sequence

from app.agent.context import rule_filter_messages
from app.agent.contracts import (
    ChatMessage,
    ContextDigest,
    DeckOutline,
    DocSpec,
    IntentParse,
    MessageRelevance,
    RehearsalPack,
    SlidePlan,
)
from app.agent.planner import AgentPlanner
from app.config import Settings
from app.db.models import ApprovalStatus, RunStatus, TaskRun
from app.db.repository import RunRepository
from app.db.session import Database
from app.integrations.feishu.client import FeishuGateway, parse_feishu_message_text


@dataclass
class EventIngestResult:
    run_id: str
    duplicate: bool = False


class AwaitingUserAuthError(RuntimeError):
    """Raised when the run should pause for user OAuth rather than fail."""


class TaskRunService:
    def __init__(
        self,
        settings: Settings,
        database: Database,
        planner: AgentPlanner,
        feishu_gateway: FeishuGateway,
    ) -> None:
        self.settings = settings
        self.database = database
        self.planner = planner
        self.feishu_gateway = feishu_gateway

    async def ingest_feishu_event(self, event: Dict[str, Any]) -> Optional[EventIngestResult]:
        header = event.get("header", {})
        event_id = header.get("event_id") or event.get("event_id")
        payload = event.get("event", event)
        message = payload.get("message", {})
        sender = payload.get("sender", {})
        trigger_text = parse_feishu_message_text(
            message.get("content") or message.get("raw_content") or ""
        )
        mention_bot = any(
            mention.get("name") == self.settings.feishu_bot_name
            or (
                bool(self.settings.feishu_bot_open_id)
                and self._mention_open_id(mention) == self.settings.feishu_bot_open_id
            )
            for mention in message.get("mentions", [])
        )
        chat_type = message.get("chat_type", "group")
        is_supported = chat_type == "p2p" or mention_bot
        if not is_supported:
            return None

        with self.database.session() as session:
            repo = RunRepository(session)
            if event_id and repo.has_idempotency_key("feishu_event", event_id):
                return EventIngestResult(run_id="", duplicate=True)

            run = repo.create_run(
                source_chat_id=message.get("chat_id", "unknown_chat"),
                source_message_id=message.get("message_id", "unknown_message"),
                source_open_id=sender.get("sender_id", {}).get("open_id", "unknown_user"),
                trigger_text=trigger_text,
                thread_id=message.get("thread_id"),
                title="Agent-Pilot Run",
                metadata_json={"raw_event": event},
            )
            if event_id:
                repo.remember_idempotency("feishu_event", event_id, run_id=run.id)
            repo.add_event(run.id, "event_received", {"chat_type": chat_type})
            repo.commit()
            return EventIngestResult(run_id=run.id)

    async def process_run(self, run_id: str) -> None:
        with self.database.session() as session:
            repo = RunRepository(session)
            run = repo.get_run(run_id)
            if run is None:
                return
            source_chat_id = run.source_chat_id
            source_message_id = run.source_message_id
            source_open_id = run.source_open_id
            trigger_text = run.trigger_text

            repo.set_run_status(run, RunStatus.in_progress, current_step="loading_context")
            repo.add_event(run.id, "run_started", {"trigger_text": run.trigger_text})
            repo.commit()

        try:
            ack_result = await self.feishu_gateway.send_message(
                source_chat_id,
                (
                    "任务已收到，正在生成文档、PPT 和讲稿。\n"
                    f"Dashboard：{self.settings.base_url}/dashboard/runs/{run_id}"
                ),
            )
            with self.database.session() as session:
                repo = RunRepository(session)
                repo.add_event(run_id, "ack_message_sent", ack_result)
                repo.commit()
        except Exception as exc:
            with self.database.session() as session:
                repo = RunRepository(session)
                repo.add_event(run_id, "ack_message_failed", {"error": str(exc)})
                repo.commit()

        try:
            self._set_step(run_id, "loading_context")
            try:
                context_messages = await self.feishu_gateway.list_message_context(
                    source_chat_id, source_message_id
                )
            except Exception as exc:
                with self.database.session() as session:
                    repo = RunRepository(session)
                    repo.add_event(run_id, "context_fetch_failed", {"error": str(exc)})
                    repo.commit()
                context_messages = []
            if not any(message.message_id == source_message_id for message in context_messages):
                context_messages.append(
                    ChatMessage(
                        message_id=source_message_id,
                        chat_id=source_chat_id,
                        sender_open_id=source_open_id,
                        text=trigger_text,
                        timestamp_ms=0,
                    )
                )
            self._set_step(run_id, "filtering_context")
            relevant_messages = await self._filter_context(run_id, context_messages)
            self._set_step(run_id, "parsing_intent")
            intent = await self._capture_intent(run_id, relevant_messages)

            if intent.requires_clarification:
                await self._request_clarification(run_id, source_chat_id, intent)
                return

            self._set_step(run_id, "checking_auth")
            await self._ensure_oauth_or_mock(run_id, source_open_id)
            self._set_step(run_id, "building_context_digest")
            context_digest = await self._capture_context_digest(run_id, relevant_messages, intent)
            self._set_step(run_id, "building_doc_spec")
            doc_spec = await self._build_doc_spec(run_id, context_digest)
            self._set_step(run_id, "upserting_document")
            await self._upsert_document(run_id, source_open_id, doc_spec, source_chat_id)
            self._set_step(run_id, "building_deck_outline")
            outline = await self._build_deck_outline(run_id, context_digest, doc_spec)
            self._set_step(run_id, "building_presentation")
            await self._build_presentation(
                run_id,
                source_open_id,
                source_chat_id,
                context_digest,
                doc_spec,
                outline,
            )
            self._set_step(run_id, "building_rehearsal")
            await self._build_rehearsal(run_id, context_digest, outline)

            with self.database.session() as session:
                repo = RunRepository(session)
                current_run = repo.get_run(run_id)
                if current_run is None:
                    return
                repo.set_run_status(current_run, RunStatus.completed, current_step="completed")
                repo.add_event(run_id, "run_completed", {"status": "completed"})
                repo.commit()

            try:
                send_result = await self.feishu_gateway.send_message(
                    source_chat_id, self._delivery_message(run_id)
                )
                with self.database.session() as session:
                    repo = RunRepository(session)
                    repo.add_event(run_id, "delivery_message_sent", send_result)
                    repo.commit()
            except Exception as exc:
                with self.database.session() as session:
                    repo = RunRepository(session)
                    repo.add_event(run_id, "delivery_message_failed", {"error": str(exc)})
                    repo.commit()
        except AwaitingUserAuthError:
            return
        except Exception as exc:
            with self.database.session() as session:
                repo = RunRepository(session)
                current_run = repo.get_run(run_id)
                if current_run is None:
                    return
                repo.set_run_status(
                    current_run,
                    RunStatus.failed,
                    current_step=current_run.current_step,
                    error_message=str(exc),
                )
                repo.add_event(run_id, "run_failed", {"error": str(exc)})
                repo.commit()
            try:
                send_result = await self.feishu_gateway.send_message(
                    source_chat_id,
                    (
                        "任务执行失败，但我已经记录了失败原因。\n"
                        f"当前步骤：{current_run.current_step if current_run else 'unknown'}\n"
                        f"错误：{str(exc)[:300]}\n"
                        f"Dashboard：{self.settings.base_url}/dashboard/runs/{run_id}"
                    ),
                )
                with self.database.session() as session:
                    repo = RunRepository(session)
                    repo.add_event(run_id, "failure_message_sent", send_result)
                    repo.commit()
            except Exception:
                pass

    async def perform_action(self, run_id: str, action: str, payload: Dict[str, Any]) -> None:
        if action in {"retry_step", "continue_run"}:
            await self.process_run(run_id)
            return
        if action == "approve":
            approval_key = payload.get("approval_key", "clarification")
            with self.database.session() as session:
                repo = RunRepository(session)
                repo.update_approval_status(run_id, approval_key, ApprovalStatus.approved)
                run = repo.get_run(run_id)
                if run is not None:
                    repo.set_run_status(run, RunStatus.in_progress, current_step="approved")
                    repo.add_event(run_id, "approval_updated", {"approval_key": approval_key, "status": "approved"})
                    repo.commit()
            await self.process_run(run_id)
            return
        if action == "regenerate_doc_section":
            await self.regenerate_doc_section(run_id, payload.get("section_slug", "risks"))
            return
        if action == "regenerate_slide":
            await self.regenerate_slide(run_id, int(payload.get("page_number", 1)))
            return
        raise ValueError(f"Unsupported action: {action}")

    async def regenerate_doc_section(self, run_id: str, section_slug: str) -> None:
        with self.database.session() as session:
            repo = RunRepository(session)
            digest_artifact = repo.get_artifact(run_id, "context_digest")
            if digest_artifact is None:
                raise ValueError("Missing context digest")
            digest = ContextDigest.parse_obj(digest_artifact.metadata_json)
            doc_artifact = repo.get_artifact(run_id, "doc_spec")
            if doc_artifact is None:
                raise ValueError("Missing doc spec")
            doc_spec = DocSpec.parse_obj(doc_artifact.metadata_json)
            repo.add_event(run_id, "doc_regeneration_started", {"section_slug": section_slug})
            repo.commit()

        for section in doc_spec.sections:
            if section.slug == section_slug:
                section.summary = f"{section.title} 已根据最新指令重新整理。"
                section.bullets = [
                    f"围绕 {digest.goal} 进一步细化",
                    "突出当前最关键的风险和依赖",
                    "保持与 PPT 主线一致",
                ]

        await self._upsert_document(run_id, "mock_or_user", doc_spec)

        with self.database.session() as session:
            repo = RunRepository(session)
            repo.upsert_artifact(
                run_id,
                "doc_spec",
                "doc_spec",
                metadata_json=doc_spec.dict(),
                title=doc_spec.title,
            )
            repo.add_event(run_id, "doc_regeneration_completed", {"section_slug": section_slug})
            repo.commit()

    async def regenerate_slide(self, run_id: str, page_number: int) -> None:
        with self.database.session() as session:
            repo = RunRepository(session)
            digest_artifact = repo.get_artifact(run_id, "context_digest")
            doc_artifact = repo.get_artifact(run_id, "doc_spec")
            outline_artifact = repo.get_artifact(run_id, "deck_outline")
            presentation_artifact = repo.get_artifact(run_id, "presentation")
            slide_artifact = repo.get_artifact(run_id, f"slide:{page_number}")
            if not all([digest_artifact, doc_artifact, outline_artifact, presentation_artifact, slide_artifact]):
                raise ValueError("Missing artifacts for slide regeneration")
            digest = ContextDigest.parse_obj(digest_artifact.metadata_json)
            doc_spec = DocSpec.parse_obj(doc_artifact.metadata_json)
            outline = DeckOutline.parse_obj(outline_artifact.metadata_json)
            page = next(page for page in outline.pages if page.page_number == page_number)
            repo.add_event(run_id, "slide_regeneration_started", {"page_number": page_number})
            repo.commit()

        slide_plan = await self.planner.build_slide_plan(page, digest, doc_spec)
        await self.feishu_gateway.update_slide(
            presentation_artifact.token or "",
            slide_artifact.token or "",
            slide_plan,
        )

        with self.database.session() as session:
            repo = RunRepository(session)
            repo.upsert_artifact(
                run_id,
                f"slide_plan:{page_number}",
                "slide_plan",
                metadata_json=slide_plan.dict(),
                title=slide_plan.title,
            )
            repo.add_event(run_id, "slide_regeneration_completed", {"page_number": page_number})
            repo.commit()

    def get_run_payload(self, run_id: str) -> Optional[Dict[str, Any]]:
        with self.database.session() as session:
            repo = RunRepository(session)
            run = repo.get_run(run_id)
            if run is None:
                return None
            return {
                "run": self._dump_model(run),
                "steps": [self._dump_model(step) for step in repo.list_steps(run_id)],
                "artifacts": [self._dump_model(artifact) for artifact in repo.list_artifacts(run_id)],
                "approvals": [self._dump_model(approval) for approval in repo.list_approvals(run_id)],
                "events": [self._dump_model(event) for event in repo.list_events(run_id)],
            }

    def list_events_after(self, run_id: str, after_sequence: int) -> List[Dict[str, Any]]:
        with self.database.session() as session:
            repo = RunRepository(session)
            return [self._dump_model(event) for event in repo.list_events_after(run_id, after_sequence)]

    async def _filter_context(self, run_id: str, messages: Sequence[ChatMessage]) -> List[ChatMessage]:
        filtered = rule_filter_messages(messages, bot_name=self.settings.feishu_bot_name)
        relevance = await self.planner.judge_relevance(filtered)
        relevant_ids = {item.message_id for item in relevance if item.relevant}
        relevant_messages = [message for message in filtered if message.message_id in relevant_ids]

        with self.database.session() as session:
            repo = RunRepository(session)
            step = repo.create_step(run_id, "message_relevance", "message_relevance", {
                "candidate_messages": [message.dict() for message in filtered]
            })
            repo.finish_step(step, {"relevance": [item.dict() for item in relevance]})
            repo.add_event(
                run_id,
                "context_filtered",
                {"candidate_count": len(filtered), "relevant_count": len(relevant_messages)},
            )
            repo.commit()
        return relevant_messages

    async def _capture_intent(
        self, run_id: str, messages: Sequence[ChatMessage]
    ) -> IntentParse:
        with self.database.session() as session:
            repo = RunRepository(session)
            step = repo.create_step(
                run_id,
                "intent_parse",
                "intent_parse",
                {"messages": [message.dict() for message in messages]},
            )
            repo.commit()
        try:
            intent = await self.planner.infer_intent(messages)
        except Exception as exc:
            with self.database.session() as session:
                repo = RunRepository(session)
                step = repo.list_steps(run_id)[-1]
                repo.fail_step(step, str(exc))
                repo.commit()
            raise

        with self.database.session() as session:
            repo = RunRepository(session)
            step = repo.list_steps(run_id)[-1]
            repo.finish_step(step, intent.dict())
            repo.upsert_artifact(run_id, "intent_parse", "intent_parse", metadata_json=intent.dict())
            repo.add_event(run_id, "intent_captured", intent.dict())
            repo.commit()
        return intent

    async def _capture_context_digest(
        self,
        run_id: str,
        messages: Sequence[ChatMessage],
        intent: IntentParse,
    ) -> ContextDigest:
        with self.database.session() as session:
            repo = RunRepository(session)
            step = repo.create_step(
                run_id,
                "context_digest",
                "context_digest",
                {"messages": [message.dict() for message in messages], "intent": intent.dict()},
            )
            repo.commit()
        digest = await self.planner.build_context_digest(messages, intent)
        with self.database.session() as session:
            repo = RunRepository(session)
            step = repo.list_steps(run_id)[-1]
            repo.finish_step(step, digest.dict())
            repo.upsert_artifact(run_id, "context_digest", "context_digest", metadata_json=digest.dict())
            run = repo.get_run(run_id)
            if run is not None:
                run.title = digest.title
                session.add(run)
            repo.add_event(run_id, "context_digest_ready", {"title": digest.title})
            repo.commit()
        return digest

    async def _build_doc_spec(self, run_id: str, digest: ContextDigest) -> DocSpec:
        with self.database.session() as session:
            repo = RunRepository(session)
            step = repo.create_step(run_id, "doc_spec", "doc_spec", {"digest": digest.dict()})
            repo.commit()
        doc_spec = await self.planner.build_doc_spec(digest)
        with self.database.session() as session:
            repo = RunRepository(session)
            step = repo.list_steps(run_id)[-1]
            repo.finish_step(step, doc_spec.dict())
            repo.upsert_artifact(
                run_id, "doc_spec", "doc_spec", metadata_json=doc_spec.dict(), title=doc_spec.title
            )
            repo.add_event(run_id, "doc_spec_ready", {"title": doc_spec.title})
            repo.commit()
        return doc_spec

    async def _build_deck_outline(
        self, run_id: str, digest: ContextDigest, doc_spec: DocSpec
    ) -> DeckOutline:
        with self.database.session() as session:
            repo = RunRepository(session)
            step = repo.create_step(
                run_id,
                "deck_outline",
                "deck_outline",
                {"digest": digest.dict(), "doc_spec": doc_spec.dict()},
            )
            repo.commit()
        outline = await self.planner.build_deck_outline(digest, doc_spec)
        with self.database.session() as session:
            repo = RunRepository(session)
            step = repo.list_steps(run_id)[-1]
            repo.finish_step(step, outline.dict())
            repo.upsert_artifact(
                run_id, "deck_outline", "deck_outline", metadata_json=outline.dict(), title=outline.title
            )
            repo.add_event(run_id, "deck_outline_ready", {"page_count": len(outline.pages)})
            repo.commit()
        return outline

    async def _build_presentation(
        self,
        run_id: str,
        user_open_id: str,
        source_chat_id: str,
        digest: ContextDigest,
        doc_spec: DocSpec,
        outline: DeckOutline,
    ) -> None:
        with self.database.session() as session:
            repo = RunRepository(session)
            repo.add_event(run_id, "presentation_creation_started", {"title": outline.title})
            repo.commit()

        presentation = await self.feishu_gateway.create_presentation(user_open_id, outline.title)

        with self.database.session() as session:
            repo = RunRepository(session)
            repo.upsert_artifact(
                run_id,
                "presentation",
                "presentation",
                token=presentation.presentation_id,
                url=presentation.url,
                title=presentation.title,
                revision=presentation.revision,
                metadata_json={"url": presentation.url},
            )
            repo.commit()

        await self._grant_chat_access(
            run_id,
            presentation.presentation_id,
            "slides",
            source_chat_id,
        )

        for page in outline.pages:
            slide = await self.feishu_gateway.create_slide(presentation.presentation_id, page.page_number)
            slide_plan = await self.planner.build_slide_plan(page, digest, doc_spec)
            await self.feishu_gateway.apply_slide_plan(
                presentation.presentation_id,
                slide.slide_id,
                slide_plan,
            )
            with self.database.session() as session:
                repo = RunRepository(session)
                repo.upsert_artifact(
                    run_id,
                    f"slide:{page.page_number}",
                    "slide",
                    token=slide.slide_id,
                    revision=slide.revision,
                    title=slide_plan.title,
                    metadata_json={"page_number": page.page_number},
                )
                repo.upsert_artifact(
                    run_id,
                    f"slide_plan:{page.page_number}",
                    "slide_plan",
                    title=slide_plan.title,
                    metadata_json=slide_plan.dict(),
                )
                repo.add_event(
                    run_id,
                    "slide_plan_applied",
                    {"page_number": page.page_number, "slide_id": slide.slide_id},
                )
                repo.commit()

    async def _build_rehearsal(
        self, run_id: str, digest: ContextDigest, outline: DeckOutline
    ) -> RehearsalPack:
        with self.database.session() as session:
            repo = RunRepository(session)
            slide_plan_artifacts = [
                artifact for artifact in repo.list_artifacts(run_id) if artifact.artifact_type == "slide_plan"
            ]
        slide_plans = [
            SlidePlan.parse_obj(artifact.metadata_json)
            for artifact in sorted(slide_plan_artifacts, key=lambda item: item.artifact_key)
        ]
        rehearsal = await self.planner.build_rehearsal_pack(digest, outline, slide_plans)
        with self.database.session() as session:
            repo = RunRepository(session)
            repo.upsert_artifact(
                run_id,
                "rehearsal",
                "rehearsal",
                title="Rehearsal Pack",
                metadata_json=rehearsal.dict(),
            )
            repo.add_event(run_id, "rehearsal_ready", rehearsal.dict())
            repo.commit()
        return rehearsal

    async def _upsert_document(
        self,
        run_id: str,
        user_open_id: str,
        doc_spec: DocSpec,
        source_chat_id: Optional[str] = None,
    ) -> None:
        result = await self.feishu_gateway.upsert_document(user_open_id, doc_spec)
        with self.database.session() as session:
            repo = RunRepository(session)
            repo.upsert_artifact(
                run_id,
                "document",
                "document",
                token=result.token,
                url=result.url,
                title=result.title,
                revision=result.revision,
                metadata_json={"url": result.url},
            )
            repo.add_event(run_id, "document_upserted", {"token": result.token, "title": result.title})
            repo.commit()
        if source_chat_id:
            await self._grant_chat_access(run_id, result.token, "docx", source_chat_id)

    async def _ensure_oauth_or_mock(self, run_id: str, source_open_id: str) -> None:
        with self.database.session() as session:
            repo = RunRepository(session)
            account = repo.get_oauth_account(source_open_id)
            if account is None and not self.settings.mock_mode and self.settings.feishu_bot_first:
                repo.add_event(
                    run_id,
                    "bot_identity_selected",
                    {"user_open_id": source_open_id, "mode": "bot_first"},
                )
                repo.commit()
                return
            if account is None and self.settings.mock_mode and self.settings.allow_mock_user_auth:
                repo.upsert_oauth_account(
                    source_open_id,
                    access_token="mock-user-token",
                    scopes=["mock:all"],
                    metadata_json={"source": "mock"},
                )
                repo.add_event(run_id, "mock_oauth_seeded", {"user_open_id": source_open_id})
                repo.commit()
                return
            if account is None and self.settings.require_user_auth:
                run = repo.get_run(run_id)
                if run is None:
                    raise AwaitingUserAuthError("Run not found while awaiting auth")
                repo.set_run_status(run, RunStatus.waiting_for_auth, "awaiting_user_auth", needs_auth=True)
                repo.upsert_approval(
                    run_id,
                    "auth",
                    "oauth",
                    "需要先完成飞书用户授权才能创建文档和 PPT。",
                )
                repo.add_event(run_id, "awaiting_auth", {"user_open_id": source_open_id})
                repo.commit()
                raise AwaitingUserAuthError("Missing user OAuth account")

    async def _request_clarification(
        self, run_id: str, chat_id: str, intent: IntentParse
    ) -> None:
        with self.database.session() as session:
            repo = RunRepository(session)
            run = repo.get_run(run_id)
            if run is None:
                return
            repo.set_run_status(run, RunStatus.waiting_for_approval, "clarification_requested")
            repo.upsert_approval(
                run_id,
                "clarification",
                "clarification",
                intent.clarification_question or "请补充任务细节。",
                details_json=intent.dict(),
            )
            repo.add_event(
                run_id,
                "clarification_requested",
                {"question": intent.clarification_question or "请补充任务细节。"},
            )
            repo.commit()
        await self.feishu_gateway.send_message(
            chat_id, intent.clarification_question or "请补充任务细节。"
        )

    def _set_step(self, run_id: str, current_step: str) -> None:
        with self.database.session() as session:
            repo = RunRepository(session)
            run = repo.get_run(run_id)
            if run is None:
                return
            repo.set_run_status(run, run.status, current_step=current_step)
            repo.commit()

    @staticmethod
    def _dump_model(model: Any) -> Dict[str, Any]:
        if hasattr(model, "model_dump"):
            return model.model_dump()
        return model.dict()

    def _delivery_message(self, run_id: str) -> str:
        payload = self.get_run_payload(run_id) or {}
        artifacts = payload.get("artifacts", [])
        by_key = {artifact.get("artifact_key"): artifact for artifact in artifacts}
        lines = [
            "任务已完成，我已经生成初版交付物。",
            f"Dashboard：{self.settings.base_url}/dashboard/runs/{run_id}",
        ]
        document = by_key.get("document")
        presentation = by_key.get("presentation")
        rehearsal = by_key.get("rehearsal")
        if document and document.get("url"):
            lines.append(f"文档：{document['url']}")
        if presentation and presentation.get("url"):
            lines.append(f"演示稿：{presentation['url']}")
        if rehearsal:
            lines.append("排练摘要已同步到 Dashboard。")
        return "\n".join(lines)

    async def _grant_chat_access(
        self,
        run_id: str,
        token: str,
        token_type: str,
        chat_id: str,
    ) -> None:
        try:
            await self.feishu_gateway.grant_chat_view_access(token, token_type, chat_id)
        except Exception as exc:
            with self.database.session() as session:
                repo = RunRepository(session)
                repo.add_event(
                    run_id,
                    "artifact_permission_grant_failed",
                    {"token_type": token_type, "error": str(exc)},
                )
                repo.commit()
            return
        with self.database.session() as session:
            repo = RunRepository(session)
            repo.add_event(
                run_id,
                "artifact_permission_granted",
                {"token_type": token_type, "chat_id": chat_id},
            )
            repo.commit()

    @staticmethod
    def _mention_open_id(mention: Dict[str, Any]) -> str:
        mention_id = mention.get("id")
        if isinstance(mention_id, dict):
            return str(mention_id.get("open_id") or "")
        return str(mention_id or "")
