"""Gemma API payload and failure behavior without external calls."""

import asyncio
import json
import unittest

import httpx

from brain.model_client import GemmaClient, build_payload, answer_with_vision


class GemmaClientTests(unittest.TestCase):
    def test_image_payload_contains_inline_jpeg(self):
        payload = build_payload([
            {"role": "system", "content": "Describe the image."},
            {"role": "user", "content": [
                {"type": "text", "text": "What is visible?"},
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,YWJj"}},
            ]},
        ], 100, 0)
        self.assertEqual(payload["systemInstruction"]["parts"], [{"text": "Describe the image."}])
        self.assertEqual(payload["contents"][0]["parts"][1]["inlineData"],
                         {"mimeType": "image/jpeg", "data": "YWJj"})

    def test_unconfigured_key_returns_failure_without_request(self):
        client = GemmaClient(api_key="")
        result = asyncio.run(client.chat([{"role": "user", "content": "hello"}]))
        self.assertFalse(result.success)
        self.assertIn("GEMINI_API_KEY", result.error)

    def test_vision_http_error_does_not_fall_back_to_another_model(self):
        seen = []

        def respond(request):
            seen.append(str(request.url))
            self.assertEqual(request.headers["x-goog-api-key"], "test-key")
            body = json.loads(request.content)
            self.assertEqual(body["contents"][0]["parts"][1]["inlineData"]["data"], "YWJj")
            return httpx.Response(400, json={"error": {"message": "image unavailable"}})

        client = GemmaClient(api_key="test-key", transport=httpx.MockTransport(respond))
        result = asyncio.run(answer_with_vision("what is shown?", "YWJj", client))
        self.assertFalse(result.success)
        self.assertEqual(result.error, "Gemma API returned HTTP 400")
        self.assertEqual(len(seen), 1)
        self.assertIn("gemma-4-26b-a4b-it", seen[0])

    def test_text_response_and_usage(self):
        def respond(request):
            return httpx.Response(200, json={
                "candidates": [{"content": {"parts": [{"text": "ready"}]}}],
                "usageMetadata": {"promptTokenCount": 8, "candidatesTokenCount": 1},
            })

        client = GemmaClient(api_key="test-key", transport=httpx.MockTransport(respond))
        result = asyncio.run(client.chat([{"role": "user", "content": "hello"}]))
        self.assertTrue(result.success)
        self.assertEqual((result.content, result.tokens_in, result.tokens_out), ("ready", 8, 1))


if __name__ == "__main__":
    unittest.main()
