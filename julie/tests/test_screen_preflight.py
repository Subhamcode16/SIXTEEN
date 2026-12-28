import unittest
from unittest.mock import AsyncMock, patch

from julie.brain.model_client import LLMResult
from julie.tools import screen_tools


class VisionPreflightTestCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        screen_tools._vision_checked_at = 0.0

    async def test_failed_probe_never_enables_capture(self):
        with patch.object(screen_tools, "answer_with_vision", new=AsyncMock(
            return_value=LLMResult(False, error="HTTP 503")
        )):
            result = await screen_tools.vision_preflight()
        self.assertFalse(result["success"])
        self.assertEqual(screen_tools._vision_checked_at, 0.0)

    async def test_red_probe_enables_short_lived_capture(self):
        with patch.object(screen_tools, "answer_with_vision", new=AsyncMock(
            return_value=LLMResult(True, content="red")
        )) as request:
            self.assertTrue((await screen_tools.vision_preflight())["success"])
            self.assertTrue((await screen_tools.vision_preflight())["success"])
        request.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
