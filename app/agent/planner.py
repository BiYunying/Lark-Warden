from __future__ import annotations

from typing import List, Sequence

from pydantic import BaseModel

from app.agent.context import extract_links, heuristic_relevance
from app.agent.contracts import (
    ChatMessage,
    ContextDigest,
    DeckOutline,
    DeckPageOutline,
    DocSection,
    DocSpec,
    IntentParse,
    MessageRelevance,
    QuestionAnswer,
    RehearsalPack,
    SlidePlan,
)
from app.agent.structured import StructuredCallSpec, StructuredCaller


class AgentPlanner:
    def __init__(self, structured_caller: StructuredCaller) -> None:
        self.structured_caller = structured_caller

    async def judge_relevance(
        self, messages: Sequence[ChatMessage]
    ) -> List[MessageRelevance]:
        system_prompt = "你是办公对话过滤器，只保留与任务、方案、文档、汇报相关的消息。"
        lines = "\n".join(f"- {message.message_id}: {message.text}" for message in messages)
        user_prompt = f"请判断以下消息是否与办公任务相关，并输出 relevance JSON。\n{lines}"
        spec = StructuredCallSpec(
            schema=MessageRelevanceList,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            fallback_factory=lambda: MessageRelevanceList(items=heuristic_relevance(messages)),
        )
        result = await self.structured_caller.structured_call(spec)
        return result.items

    async def infer_intent(self, messages: Sequence[ChatMessage]) -> IntentParse:
        joined = " ".join(message.text for message in messages).strip()
        fallback = self._fallback_intent(joined)
        spec = StructuredCallSpec(
            schema=IntentParse,
            system_prompt="你是办公助手，判断用户想要的交付物和是否需要澄清。",
            user_prompt=f"请基于以下消息判断目标意图。\n{joined}",
            fallback_factory=lambda: fallback,
        )
        return await self.structured_caller.structured_call(spec)

    async def build_context_digest(
        self, messages: Sequence[ChatMessage], intent: IntentParse
    ) -> ContextDigest:
        joined = "\n".join(f"{message.sender_open_id}: {message.text}" for message in messages)
        fallback = self._fallback_context_digest(messages, intent)
        spec = StructuredCallSpec(
            schema=ContextDigest,
            system_prompt="你是一个办公项目总结助手，需要抽取目标、约束、相关链接、未决问题。",
            user_prompt=f"请整理以下消息上下文。\n\n意图: {intent.json()}\n\n消息:\n{joined}",
            fallback_factory=lambda: fallback,
        )
        return await self.structured_caller.structured_call(spec)

    async def build_doc_spec(self, digest: ContextDigest) -> DocSpec:
        fallback = self._fallback_doc_spec(digest)
        spec = StructuredCallSpec(
            schema=DocSpec,
            system_prompt="你是办公文档规划助手，输出 6 节简洁文档结构。",
            user_prompt=f"请基于以下上下文生成文档结构。\n{digest.json()}",
            fallback_factory=lambda: fallback,
        )
        return await self.structured_caller.structured_call(spec)

    async def build_deck_outline(
        self, digest: ContextDigest, doc_spec: DocSpec
    ) -> DeckOutline:
        fallback = self._fallback_deck_outline(digest, doc_spec)
        spec = StructuredCallSpec(
            schema=DeckOutline,
            system_prompt="你是 PPT 结构规划助手，生成 6 页以内的汇报大纲。",
            user_prompt=(
                "请基于上下文和文档结构生成 6 页比赛版汇报 deck outline。\n"
                f"Context: {digest.json()}\nDoc: {doc_spec.json()}"
            ),
            fallback_factory=lambda: fallback,
        )
        return await self.structured_caller.structured_call(spec)

    async def build_slide_plan(
        self, page: DeckPageOutline, digest: ContextDigest, doc_spec: DocSpec
    ) -> SlidePlan:
        fallback = self._fallback_slide_plan(page, digest, doc_spec)
        spec = StructuredCallSpec(
            schema=SlidePlan,
            system_prompt="你是单页 PPT 规划助手，只输出单页内容。",
            user_prompt=(
                "请生成单页 SlidePlan。\n"
                f"Page: {page.json()}\nContext: {digest.json()}\nDoc: {doc_spec.json()}"
            ),
            fallback_factory=lambda: fallback,
            shrink_prompt=lambda _: f"只生成第 {page.page_number} 页 SlidePlan，最多 3 条 bullet。",
        )
        return await self.structured_caller.structured_call(spec)

    async def build_rehearsal_pack(
        self, digest: ContextDigest, outline: DeckOutline, slide_plans: Sequence[SlidePlan]
    ) -> RehearsalPack:
        fallback = self._fallback_rehearsal(digest, outline, slide_plans)
        spec = StructuredCallSpec(
            schema=RehearsalPack,
            system_prompt="你是汇报排练助手，输出 60 秒讲稿、talking points 和 QA。",
            user_prompt=(
                "请生成比赛演示版排练稿。\n"
                f"Context: {digest.json()}\nOutline: {outline.json()}\nSlides: {[plan.dict() for plan in slide_plans]}"
            ),
            fallback_factory=lambda: fallback,
        )
        return await self.structured_caller.structured_call(spec)

    @staticmethod
    def _fallback_intent(joined: str) -> IntentParse:
        requires_clarification = len(joined) < 12
        deliverable = "slides" if "ppt" in joined.lower() or "汇报" in joined else "doc_and_slides"
        question = "你更希望我先生成文档、PPT，还是两者一起推进？" if requires_clarification else None
        return IntentParse(
            objective=joined[:120] or "整理团队需求并生成汇报材料",
            deliverable=deliverable,
            requires_clarification=requires_clarification,
            clarification_question=question,
            priority="high" if "尽快" in joined or "今天" in joined else "normal",
            recommended_title="Agent-Pilot 自动汇报任务",
        )

    @staticmethod
    def _fallback_context_digest(
        messages: Sequence[ChatMessage], intent: IntentParse
    ) -> ContextDigest:
        all_text = " ".join(message.text for message in messages)
        links = []
        stakeholders = []
        supporting_ids = []
        for message in messages:
            links.extend(extract_links(message.text))
            if message.sender_open_id not in stakeholders:
                stakeholders.append(message.sender_open_id)
            supporting_ids.append(message.message_id)
        constraints = []
        if "今天" in all_text:
            constraints.append("需要当天给出初版结果")
        if "比赛" in all_text:
            constraints.append("需要适合比赛演示的链路")
        return ContextDigest(
            title=intent.recommended_title,
            background=all_text[:160] or "团队在 IM 中讨论需求，需要自动生成汇报材料。",
            goal=intent.objective,
            deliverable=intent.deliverable,
            constraints=constraints or ["需要 AI 主驾、GUI 辅助的演示效果"],
            stakeholders=stakeholders,
            referenced_links=links,
            open_questions=[intent.clarification_question] if intent.clarification_question else [],
            supporting_message_ids=supporting_ids,
        )

    @staticmethod
    def _fallback_doc_spec(digest: ContextDigest) -> DocSpec:
        section_titles = [
            ("background", "背景"),
            ("goal", "目标"),
            ("solution", "方案概览"),
            ("workflow", "执行流程"),
            ("risks", "风险与依赖"),
            ("reporting", "汇报口径"),
        ]
        sections = []
        for slug, title in section_titles:
            sections.append(
                DocSection(
                    slug=slug,
                    title=title,
                    summary=f"{title}围绕 {digest.goal} 展开。",
                    bullets=[
                        digest.background[:80] or "基于当前聊天上下文整理",
                        digest.goal[:80],
                        digest.constraints[0] if digest.constraints else "保持链路完整",
                    ],
                )
            )
        return DocSpec(title=f"{digest.title} - 方案文档", sections=sections)

    @staticmethod
    def _fallback_deck_outline(digest: ContextDigest, doc_spec: DocSpec) -> DeckOutline:
        pages = [
            DeckPageOutline(page_number=1, title=digest.title, purpose="封面", layout="cover"),
            DeckPageOutline(page_number=2, title="问题与背景", purpose="解释上下文", layout="summary"),
            DeckPageOutline(page_number=3, title="目标与方案", purpose="明确目标和方案", layout="two-column"),
            DeckPageOutline(page_number=4, title="关键流程", purpose="展示 IM 到交付链路", layout="agenda"),
            DeckPageOutline(page_number=5, title="落地计划与风险", purpose="展示实施与风险", layout="two-column"),
            DeckPageOutline(page_number=6, title="结论与下一步", purpose="完成汇报收束", layout="summary"),
        ]
        return DeckOutline(title=f"{doc_spec.title} - 汇报 Deck", pages=pages)

    @staticmethod
    def _fallback_slide_plan(
        page: DeckPageOutline, digest: ContextDigest, doc_spec: DocSpec
    ) -> SlidePlan:
        section = doc_spec.sections[min(page.page_number - 1, len(doc_spec.sections) - 1)]
        bullets = [section.summary] + section.bullets[:2]
        return SlidePlan(
            page_number=page.page_number,
            title=page.title,
            layout=page.layout,
            bullets=bullets,
            emphasis=digest.goal,
            notes=[
                f"先解释 {page.purpose}",
                "突出 Agent 主驾、GUI 辅助",
                "将内容与飞书多端协同挂钩",
            ],
            optional_chart_table_hint="用结构化文本代替复杂图表",
        )

    @staticmethod
    def _fallback_rehearsal(
        digest: ContextDigest,
        outline: DeckOutline,
        slide_plans: Sequence[SlidePlan],
    ) -> RehearsalPack:
        return RehearsalPack(
            short_script=(
                f"大家好，这次我演示的是 {digest.title}。"
                "我们从飞书 IM 中抓取任务上下文，由 Agent 自动整理成文档和汇报稿，"
                "并在桌面端、移动端和 dashboard 中保持统一状态。"
            ),
            talking_points=[f"第 {plan.page_number} 页：{plan.title}" for plan in slide_plans],
            qa=[
                QuestionAnswer(
                    question="如果群聊里有闲聊怎么办？",
                    answer="系统先做规则过滤，再让模型做 relevance 判断，只保留办公任务相关消息。",
                ),
                QuestionAnswer(
                    question="为什么 PPT 生成更稳定？",
                    answer="我们拆成单页 SlidePlan 并做 schema 校验和自动重试，避免长 JSON 崩溃。",
                ),
                QuestionAnswer(
                    question="跨端同步怎么保证？",
                    answer="所有状态都落在统一的 task_runs 与 run_events 中，桌面端和移动端只消费同一条 run。",
                ),
            ],
        )


class MessageRelevanceList(BaseModel):
    items: List[MessageRelevance]
