from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field


class ChatMessage(BaseModel):
    message_id: str
    chat_id: str
    sender_open_id: str
    text: str
    mentions: List[str] = Field(default_factory=list)
    thread_id: Optional[str] = None
    parent_message_id: Optional[str] = None
    attachments: List[str] = Field(default_factory=list)
    timestamp_ms: int = 0


class MessageRelevance(BaseModel):
    message_id: str
    relevant: bool
    reason: str
    topic: str = "general"


class IntentParse(BaseModel):
    objective: str
    deliverable: str
    requires_clarification: bool = False
    clarification_question: Optional[str] = None
    priority: str = "normal"
    recommended_title: str


class ContextDigest(BaseModel):
    title: str
    background: str
    goal: str
    deliverable: str
    constraints: List[str] = Field(default_factory=list)
    stakeholders: List[str] = Field(default_factory=list)
    referenced_links: List[str] = Field(default_factory=list)
    open_questions: List[str] = Field(default_factory=list)
    supporting_message_ids: List[str] = Field(default_factory=list)


class DocSection(BaseModel):
    slug: str
    title: str
    summary: str
    bullets: List[str] = Field(default_factory=list)


class DocSpec(BaseModel):
    title: str
    sections: List[DocSection]


class DeckPageOutline(BaseModel):
    page_number: int
    title: str
    purpose: str
    layout: str


class DeckOutline(BaseModel):
    title: str
    pages: List[DeckPageOutline]


class SlidePlan(BaseModel):
    page_number: int
    title: str
    layout: str
    bullets: List[str] = Field(default_factory=list)
    emphasis: str = ""
    notes: List[str] = Field(default_factory=list)
    optional_chart_table_hint: Optional[str] = None


class QuestionAnswer(BaseModel):
    question: str
    answer: str


class RehearsalPack(BaseModel):
    short_script: str
    talking_points: List[str] = Field(default_factory=list)
    qa: List[QuestionAnswer] = Field(default_factory=list)
