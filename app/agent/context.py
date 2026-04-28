from __future__ import annotations

import re
from typing import Iterable, List, Sequence

from app.agent.contracts import ChatMessage, MessageRelevance

TASK_KEYWORDS = {
    "需求",
    "方案",
    "计划",
    "总结",
    "整理",
    "生成",
    "修改",
    "汇报",
    "评审",
    "排练",
    "交付",
    "发布",
    "风险",
    "负责人",
    "里程碑",
    "deadline",
}

ARTIFACT_KEYWORDS = {
    "文档",
    "ppt",
    "幻灯片",
    "白板",
    "表格",
    "附件",
    "链接",
    "会议纪要",
    "需求文档",
    "汇报材料",
}

NOISE_PATTERNS = (
    r"午饭",
    r"吃什么",
    r"哈哈",
    r"收到$",
    r"ok$",
    r"好的$",
    r"👍+$",
)

LINK_RE = re.compile(r"https?://\S+")


def extract_links(text: str) -> List[str]:
    return LINK_RE.findall(text or "")


def normalize_text(text: str) -> str:
    return (text or "").strip().lower()


def looks_like_noise(text: str) -> bool:
    normalized = normalize_text(text)
    if not normalized:
        return True
    for pattern in NOISE_PATTERNS:
        if re.search(pattern, normalized):
            return True
    return False


def contains_any_keyword(text: str, keywords: Iterable[str]) -> bool:
    normalized = normalize_text(text)
    return any(keyword.lower() in normalized for keyword in keywords)


def score_message(message: ChatMessage, bot_name: str = "agent-pilot") -> int:
    score = 0
    text = normalize_text(message.text)
    if not text:
        return score
    if contains_any_keyword(text, TASK_KEYWORDS):
        score += 3
    if contains_any_keyword(text, ARTIFACT_KEYWORDS):
        score += 3
    if extract_links(text):
        score += 2
    if message.attachments:
        score += 2
    if message.thread_id or message.parent_message_id:
        score += 1
    if "@" in text or bot_name.lower() in text:
        score += 2
    if looks_like_noise(text):
        score -= 3
    return score


def rule_filter_messages(
    messages: Sequence[ChatMessage], limit: int = 20, bot_name: str = "agent-pilot"
) -> List[ChatMessage]:
    scored = sorted(
        (
            (score_message(message, bot_name=bot_name), index, message)
            for index, message in enumerate(messages)
        ),
        key=lambda item: (-item[0], item[1]),
    )
    filtered = [message for score, _, message in scored if score > 0][:limit]
    filtered_ids = {message.message_id for message in filtered}
    chronological = [message for message in messages if message.message_id in filtered_ids]
    return chronological


def heuristic_relevance(messages: Sequence[ChatMessage]) -> List[MessageRelevance]:
    decisions: List[MessageRelevance] = []
    for message in messages:
        score = score_message(message)
        relevant = score > 0
        reason = "matched task keywords or artifacts" if relevant else "filtered as noise"
        decisions.append(
            MessageRelevance(
                message_id=message.message_id,
                relevant=relevant,
                reason=reason,
                topic="office_task" if relevant else "noise",
            )
        )
    return decisions
