import unittest
from unittest.mock import patch, AsyncMock
from core.state_manager import get_current_mode, set_mode, SystemMode
from core.main import handle_user_input

class DictationTestCase(unittest.TestCase):
    def setUp(self):
        set_mode("normal")

    def tearDown(self):
        set_mode("normal")

    def test_enter_dictate_mode(self):
        async def run():
            payload = {"text": "start dictate mode", "source": "test", "session_id": "test_sess"}
            response = await handle_user_input(payload, "test_msg_1")
            self.assertTrue(response["success"])
            self.assertEqual(get_current_mode(), SystemMode.DICTATE)
            self.assertIn("enabled", response["response"])
        import asyncio
        asyncio.run(run())

    def test_exit_dictate_mode(self):
        async def run():
            set_mode("dictate")
            self.assertEqual(get_current_mode(), SystemMode.DICTATE)

            payload = {"text": "stop dictating", "source": "test", "session_id": "test_sess"}
            response = await handle_user_input(payload, "test_msg_2")
            
            self.assertTrue(response["success"])
            self.assertEqual(get_current_mode(), SystemMode.NORMAL)
            self.assertIn("turned off", response["response"])
        import asyncio
        asyncio.run(run())

    @patch("core.main.amplify_prompt")
    @patch("core.main.paste_text_to_cursor")
    def test_dictation_flow(self, mock_paste, mock_amplify):
        async def run():
            # Set mock values
            mock_amplify.return_value.success = True
            mock_amplify.return_value.content = "Polished Prompt Output"
            mock_paste.return_value = True

            set_mode("dictate")

            payload = {"text": "make clean code", "source": "test", "session_id": "test_sess"}
            response = await handle_user_input(payload, "test_msg_3")

            self.assertTrue(response["success"])
            self.assertEqual(response["response"], "")  # Silent response
            mock_amplify.assert_called_once_with("make clean code")
            mock_paste.assert_called_once_with("Polished Prompt Output")
        import asyncio
        asyncio.run(run())

if __name__ == "__main__":
    unittest.main()
