from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional
from uuid import uuid4

from sqlalchemy import Column, JSON
from sqlmodel import Field, SQLModel


def utcnow() -> datetime:
    return datetime.utcnow()


class RunStatus(str, Enum):
    pending = "pending"
    in_progress = "in_progress"
    waiting_for_auth = "waiting_for_auth"
    waiting_for_approval = "waiting_for_approval"
    completed = "completed"
    failed = "failed"


class StepStatus(str, Enum):
    pending = "pending"
    running = "running"
    success = "success"
    failed = "failed"
    skipped = "skipped"


class ApprovalStatus(str, Enum):
    pending = "pending"
    approved = "approved"
    rejected = "rejected"


class OAuthAccount(SQLModel, table=True):
    __tablename__ = "oauth_accounts"

    id: str = Field(default_factory=lambda: str(uuid4()), primary_key=True)
    provider: str = Field(default="feishu", index=True)
    user_open_id: str = Field(index=True, nullable=False)
    access_token: str = Field(default="")
    refresh_token: Optional[str] = Field(default=None)
    expires_at: Optional[datetime] = Field(default=None)
    scopes: List[str] = Field(default_factory=list, sa_column=Column(JSON))
    metadata_json: Dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=utcnow, nullable=False)
    updated_at: datetime = Field(default_factory=utcnow, nullable=False)


class TaskRun(SQLModel, table=True):
    __tablename__ = "task_runs"

    id: str = Field(default_factory=lambda: str(uuid4()), primary_key=True)
    source_chat_id: str = Field(index=True, nullable=False)
    source_message_id: str = Field(index=True, nullable=False)
    source_open_id: str = Field(index=True, nullable=False)
    thread_id: Optional[str] = Field(default=None)
    title: str = Field(default="Untitled run")
    trigger_text: str = Field(default="")
    status: RunStatus = Field(default=RunStatus.pending, index=True)
    current_step: str = Field(default="received")
    error_message: Optional[str] = Field(default=None)
    needs_auth: bool = Field(default=False)
    human_edited: bool = Field(default=False)
    metadata_json: Dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=utcnow, nullable=False)
    updated_at: datetime = Field(default_factory=utcnow, nullable=False)


class PlannerStep(SQLModel, table=True):
    __tablename__ = "planner_steps"

    id: str = Field(default_factory=lambda: str(uuid4()), primary_key=True)
    run_id: str = Field(foreign_key="task_runs.id", index=True, nullable=False)
    step_key: str = Field(index=True, nullable=False)
    step_type: str = Field(index=True, nullable=False)
    status: StepStatus = Field(default=StepStatus.pending, index=True)
    retries: int = Field(default=0)
    input_json: Dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    output_json: Dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    error_message: Optional[str] = Field(default=None)
    created_at: datetime = Field(default_factory=utcnow, nullable=False)
    updated_at: datetime = Field(default_factory=utcnow, nullable=False)


class Artifact(SQLModel, table=True):
    __tablename__ = "artifacts"

    id: str = Field(default_factory=lambda: str(uuid4()), primary_key=True)
    run_id: str = Field(foreign_key="task_runs.id", index=True, nullable=False)
    artifact_key: str = Field(index=True, nullable=False)
    artifact_type: str = Field(index=True, nullable=False)
    token: Optional[str] = Field(default=None)
    url: Optional[str] = Field(default=None)
    title: Optional[str] = Field(default=None)
    revision: Optional[int] = Field(default=None)
    metadata_json: Dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=utcnow, nullable=False)
    updated_at: datetime = Field(default_factory=utcnow, nullable=False)


class RunEvent(SQLModel, table=True):
    __tablename__ = "run_events"

    id: str = Field(default_factory=lambda: str(uuid4()), primary_key=True)
    run_id: str = Field(foreign_key="task_runs.id", index=True, nullable=False)
    sequence: int = Field(index=True, nullable=False)
    event_type: str = Field(index=True, nullable=False)
    payload_json: Dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=utcnow, nullable=False)


class Approval(SQLModel, table=True):
    __tablename__ = "approvals"

    id: str = Field(default_factory=lambda: str(uuid4()), primary_key=True)
    run_id: str = Field(foreign_key="task_runs.id", index=True, nullable=False)
    approval_key: str = Field(index=True, nullable=False)
    stage: str = Field(index=True, nullable=False)
    prompt: str = Field(default="")
    details_json: Dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    status: ApprovalStatus = Field(default=ApprovalStatus.pending, index=True)
    created_at: datetime = Field(default_factory=utcnow, nullable=False)
    updated_at: datetime = Field(default_factory=utcnow, nullable=False)


class IdempotencyKey(SQLModel, table=True):
    __tablename__ = "idempotency_keys"

    id: str = Field(primary_key=True)
    scope: str = Field(index=True, nullable=False)
    key: str = Field(index=True, nullable=False)
    run_id: Optional[str] = Field(default=None, foreign_key="task_runs.id")
    payload_hash: Optional[str] = Field(default=None)
    created_at: datetime = Field(default_factory=utcnow, nullable=False)
