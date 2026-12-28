import unittest
import aiosqlite

from core.router import ClassifiedIntent, IntentType
from core.tool_executor import execute_intent


class ToolExecutorTestCase(unittest.IsolatedAsyncioTestCase):
    async def test_token_summary_uses_current_result_shape(self):
        async with aiosqlite.connect(":memory:") as db:
            await db.execute("CREATE TABLE token_usage (provider TEXT, tokens_in INT, tokens_out INT, latency_ms INT, timestamp TEXT)")
            await db.execute("CREATE TABLE conversations (role TEXT, tokens_used INT)")
            intent = ClassifiedIntent(
                intent_type=IntentType.INFORMATION,
                confidence=0.95,
                params={"action": "token_summary"},
                raw_input="show token usage",
            )
            result = await execute_intent(intent, db=db)
            self.assertTrue(result["success"])
            self.assertEqual(result["tool"], "get_token_summary")
            self.assertEqual(result["detail"]["total_calls"], 0)

    async def test_launch_application_fails_without_binary(self):
        intent = ClassifiedIntent(
            intent_type=IntentType.SYSTEM_ACTION,
            confidence=0.95,
            params={"action": "open", "target": "nonexistentapp123"},
            raw_input="open nonexistentapp123",
        )
        result = await execute_intent(intent)
        self.assertFalse(result["success"])
        self.assertIn("Could not locate application", result["error"])

    async def test_terminal_command_runs(self):
        intent = ClassifiedIntent(
            intent_type=IntentType.SYSTEM_ACTION,
            confidence=0.95,
            params={"action": "terminal", "target": "echo hello"},
            raw_input="run echo hello in terminal",
        )
        pending = await execute_intent(intent)
        self.assertFalse(pending["success"])
        self.assertTrue(pending["needs_confirmation"])

        result = await execute_intent(intent, confirmed=True)
        self.assertTrue(result["success"])
        self.assertEqual(result["detail"]["stdout"].strip(), "hello")


if __name__ == "__main__":
    unittest.main()
