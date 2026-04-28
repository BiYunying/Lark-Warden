from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlmodel import Session, select

from app.db.models import (
    Approval,
    ApprovalStatus,
    Artifact,
    IdempotencyKey,
    OAuthAccount,
    PlannerStep,
    RunEvent,
    RunStatus,
    StepStatus,
    TaskRun,
)


class RunRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def commit(self) -> None:
        self.session.commit()

    def get_run(self, run_id: str) -> Optional[TaskRun]:
        return self.session.get(TaskRun, run_id)

    def get_oauth_account(self, user_open_id: str) -> Optional[OAuthAccount]:
        statement = select(OAuthAccount).where(OAuthAccount.user_open_id == user_open_id)
        return self.session.exec(statement).first()

    def upsert_oauth_account(
        self,
        user_open_id: str,
        access_token: str,
        refresh_token: Optional[str] = None,
        scopes: Optional[List[str]] = None,
        metadata_json: Optional[Dict[str, Any]] = None,
    ) -> OAuthAccount:
        account = self.get_oauth_account(user_open_id)
        if account is None:
            account = OAuthAccount(
                user_open_id=user_open_id,
                access_token=access_token,
                refresh_token=refresh_token,
                scopes=scopes or [],
                metadata_json=metadata_json or {},
            )
            self.session.add(account)
        else:
            account.access_token = access_token
            account.refresh_token = refresh_token
            account.scopes = scopes or account.scopes
            account.metadata_json = metadata_json or account.metadata_json
            account.updated_at = datetime.utcnow()
            self.session.add(account)
        self.session.flush()
        return account

    def has_idempotency_key(self, scope: str, key: str) -> bool:
        record = self.session.get(IdempotencyKey, f"{scope}:{key}")
        return record is not None

    def remember_idempotency(
        self,
        scope: str,
        key: str,
        run_id: Optional[str] = None,
        payload_hash: Optional[str] = None,
    ) -> IdempotencyKey:
        record = IdempotencyKey(
            id=f"{scope}:{key}",
            scope=scope,
            key=key,
            run_id=run_id,
            payload_hash=payload_hash,
        )
        self.session.add(record)
        self.session.flush()
        return record

    def create_run(
        self,
        source_chat_id: str,
        source_message_id: str,
        source_open_id: str,
        trigger_text: str,
        thread_id: Optional[str] = None,
        title: str = "Untitled run",
        metadata_json: Optional[Dict[str, Any]] = None,
    ) -> TaskRun:
        run = TaskRun(
            source_chat_id=source_chat_id,
            source_message_id=source_message_id,
            source_open_id=source_open_id,
            trigger_text=trigger_text,
            thread_id=thread_id,
            title=title,
            metadata_json=metadata_json or {},
        )
        self.session.add(run)
        self.session.flush()
        return run

    def set_run_status(
        self,
        run: TaskRun,
        status: RunStatus,
        current_step: Optional[str] = None,
        error_message: Optional[str] = None,
        needs_auth: Optional[bool] = None,
        human_edited: Optional[bool] = None,
    ) -> TaskRun:
        run.status = status
        if current_step is not None:
            run.current_step = current_step
        run.error_message = error_message
        if needs_auth is not None:
            run.needs_auth = needs_auth
        if human_edited is not None:
            run.human_edited = human_edited
        run.updated_at = datetime.utcnow()
        self.session.add(run)
        self.session.flush()
        return run

    def create_step(
        self,
        run_id: str,
        step_key: str,
        step_type: str,
        input_json: Optional[Dict[str, Any]] = None,
    ) -> PlannerStep:
        step = PlannerStep(
            run_id=run_id,
            step_key=step_key,
            step_type=step_type,
            status=StepStatus.running,
            input_json=input_json or {},
        )
        self.session.add(step)
        self.session.flush()
        return step

    def finish_step(
        self, step: PlannerStep, output_json: Optional[Dict[str, Any]] = None
    ) -> PlannerStep:
        step.status = StepStatus.success
        step.output_json = output_json or {}
        step.error_message = None
        step.updated_at = datetime.utcnow()
        self.session.add(step)
        self.session.flush()
        return step

    def fail_step(self, step: PlannerStep, error_message: str) -> PlannerStep:
        step.status = StepStatus.failed
        step.retries += 1
        step.error_message = error_message
        step.updated_at = datetime.utcnow()
        self.session.add(step)
        self.session.flush()
        return step

    def add_event(
        self, run_id: str, event_type: str, payload_json: Optional[Dict[str, Any]] = None
    ) -> RunEvent:
        statement = (
            select(RunEvent).where(RunEvent.run_id == run_id).order_by(RunEvent.sequence.desc())
        )
        last_event = self.session.exec(statement).first()
        sequence = 1 if last_event is None else last_event.sequence + 1
        event = RunEvent(
            run_id=run_id,
            sequence=sequence,
            event_type=event_type,
            payload_json=payload_json or {},
        )
        self.session.add(event)
        self.session.flush()
        return event

    def list_events_after(self, run_id: str, after_sequence: int) -> List[RunEvent]:
        statement = (
            select(RunEvent)
            .where(RunEvent.run_id == run_id, RunEvent.sequence > after_sequence)
            .order_by(RunEvent.sequence)
        )
        return list(self.session.exec(statement))

    def list_events(self, run_id: str) -> List[RunEvent]:
        statement = (
            select(RunEvent).where(RunEvent.run_id == run_id).order_by(RunEvent.sequence)
        )
        return list(self.session.exec(statement))

    def upsert_artifact(
        self,
        run_id: str,
        artifact_key: str,
        artifact_type: str,
        token: Optional[str] = None,
        url: Optional[str] = None,
        title: Optional[str] = None,
        revision: Optional[int] = None,
        metadata_json: Optional[Dict[str, Any]] = None,
    ) -> Artifact:
        statement = select(Artifact).where(
            Artifact.run_id == run_id, Artifact.artifact_key == artifact_key
        )
        artifact = self.session.exec(statement).first()
        if artifact is None:
            artifact = Artifact(
                run_id=run_id,
                artifact_key=artifact_key,
                artifact_type=artifact_type,
                token=token,
                url=url,
                title=title,
                revision=revision,
                metadata_json=metadata_json or {},
            )
        else:
            artifact.artifact_type = artifact_type
            artifact.token = token or artifact.token
            artifact.url = url or artifact.url
            artifact.title = title or artifact.title
            artifact.revision = revision if revision is not None else artifact.revision
            artifact.metadata_json = metadata_json or artifact.metadata_json
            artifact.updated_at = datetime.utcnow()
        self.session.add(artifact)
        self.session.flush()
        return artifact

    def get_artifact(self, run_id: str, artifact_key: str) -> Optional[Artifact]:
        statement = select(Artifact).where(
            Artifact.run_id == run_id, Artifact.artifact_key == artifact_key
        )
        return self.session.exec(statement).first()

    def list_artifacts(self, run_id: str) -> List[Artifact]:
        statement = select(Artifact).where(Artifact.run_id == run_id).order_by(Artifact.created_at)
        return list(self.session.exec(statement))

    def upsert_approval(
        self,
        run_id: str,
        approval_key: str,
        stage: str,
        prompt: str,
        details_json: Optional[Dict[str, Any]] = None,
        status: ApprovalStatus = ApprovalStatus.pending,
    ) -> Approval:
        statement = select(Approval).where(
            Approval.run_id == run_id, Approval.approval_key == approval_key
        )
        approval = self.session.exec(statement).first()
        if approval is None:
            approval = Approval(
                run_id=run_id,
                approval_key=approval_key,
                stage=stage,
                prompt=prompt,
                details_json=details_json or {},
                status=status,
            )
        else:
            approval.stage = stage
            approval.prompt = prompt
            approval.details_json = details_json or approval.details_json
            approval.status = status
            approval.updated_at = datetime.utcnow()
        self.session.add(approval)
        self.session.flush()
        return approval

    def update_approval_status(
        self, run_id: str, approval_key: str, status: ApprovalStatus
    ) -> Optional[Approval]:
        statement = select(Approval).where(
            Approval.run_id == run_id, Approval.approval_key == approval_key
        )
        approval = self.session.exec(statement).first()
        if approval is None:
            return None
        approval.status = status
        approval.updated_at = datetime.utcnow()
        self.session.add(approval)
        self.session.flush()
        return approval

    def list_approvals(self, run_id: str) -> List[Approval]:
        statement = select(Approval).where(Approval.run_id == run_id).order_by(Approval.created_at)
        return list(self.session.exec(statement))

    def list_steps(self, run_id: str) -> List[PlannerStep]:
        statement = select(PlannerStep).where(PlannerStep.run_id == run_id).order_by(PlannerStep.created_at)
        return list(self.session.exec(statement))
