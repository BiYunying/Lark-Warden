import unittest

from app.agent.context import extract_links, heuristic_relevance, rule_filter_messages
from app.agent.contracts import ChatMessage


class ContextFilterTests(unittest.TestCase):
    def test_extract_links(self) -> None:
        self.assertEqual(
            extract_links("see https://example.com and https://open.feishu.cn/document"),
            ["https://example.com", "https://open.feishu.cn/document"],
        )

    def test_rule_filter_messages_removes_noise(self) -> None:
        messages = [
            ChatMessage(
                message_id="1",
                chat_id="chat",
                sender_open_id="u1",
                text="中午吃什么",
            ),
            ChatMessage(
                message_id="2",
                chat_id="chat",
                sender_open_id="u2",
                text="请整理需求文档并生成 PPT 汇报",
            ),
        ]
        filtered = rule_filter_messages(messages)
        self.assertEqual([message.message_id for message in filtered], ["2"])

    def test_heuristic_relevance_marks_task_message(self) -> None:
        messages = [
            ChatMessage(
                message_id="1",
                chat_id="chat",
                sender_open_id="u1",
                text="请生成汇报材料",
            )
        ]
        result = heuristic_relevance(messages)
        self.assertTrue(result[0].relevant)


if __name__ == "__main__":
    unittest.main()
