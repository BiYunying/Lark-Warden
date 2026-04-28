import asyncio
import os
import tempfile
import unittest

from app.agent.planner import AgentPlanner
from app.agent.structured import StructuredCaller
from app.config import Settings
from app.db.session import Database
from app.integrations.feishu.client import MockFeishuGateway, parse_feishu_message_text
from app.worker.service import TaskRunService


class TaskRunServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.settings = Settings(
            database_url=f"sqlite:///{os.path.join(self.tempdir.name, 'test.db')}",
            mock_mode=True,
            allow_mock_user_auth=True,
            require_user_auth=True,
        )
        self.database = Database(self.settings.database_url)
        self.database.init()
        self.service = TaskRunService(
            self.settings,
            self.database,
            AgentPlanner(StructuredCaller(self.settings)),
            MockFeishuGateway(self.settings),
        )

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_ingest_and_process_run(self) -> None:
        payload = {
            "header": {"event_id": "evt-1"},
            "event": {
                "sender": {"sender_id": {"open_id": "ou_trigger"}},
                "message": {
                    "chat_id": "chat-1",
                    "message_id": "msg-1",
                    "content": "请 @Agent-Pilot 生成文档和 PPT",
                    "chat_type": "group",
                    "mentions": [{"name": "Agent-Pilot"}],
                },
            },
        }
        result = asyncio.run(self.service.ingest_feishu_event(payload))
        self.assertIsNotNone(result)
        asyncio.run(self.service.process_run(result.run_id))
        run_payload = self.service.get_run_payload(result.run_id)
        self.assertEqual(run_payload["run"]["status"], "completed")
        artifact_keys = {artifact["artifact_key"] for artifact in run_payload["artifacts"]}
        self.assertIn("document", artifact_keys)
        self.assertIn("presentation", artifact_keys)

    def test_ingest_normalizes_feishu_text_json(self) -> None:
        payload = {
            "header": {"event_id": "evt-json"},
            "event": {
                "sender": {"sender_id": {"open_id": "ou_trigger"}},
                "message": {
                    "chat_id": "chat-1",
                    "message_id": "msg-json",
                    "content": '{"text":"请 @Agent-Pilot 生成文档和 PPT"}',
                    "chat_type": "group",
                    "mentions": [{"name": "Agent-Pilot"}],
                },
            },
        }
        result = asyncio.run(self.service.ingest_feishu_event(payload))
        self.assertIsNotNone(result)
        run_payload = self.service.get_run_payload(result.run_id)
        self.assertEqual(run_payload["run"]["trigger_text"], "请 @Agent-Pilot 生成文档和 PPT")

    def test_parse_feishu_message_text(self) -> None:
        self.assertEqual(
            parse_feishu_message_text('{"text":"hello"}'),
            "hello",
        )


if __name__ == "__main__":
    unittest.main()
