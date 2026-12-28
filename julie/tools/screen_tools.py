"""Task-scoped screen analysis of one explicitly selected Windows window."""

from __future__ import annotations

import asyncio
import base64
import io
import time
from dataclasses import dataclass
from typing import Any

from PIL import Image

try:
    from brain.model_client import answer_with_vision
    from tools.window_capture import WindowBinding, capture_window
except ImportError:
    from julie.brain.model_client import answer_with_vision
    from julie.tools.window_capture import WindowBinding, capture_window


@dataclass
class CaptureGrant:
    """One use, one bound window, one user-approved request."""

    binding: WindowBinding
    issued_at: float
    used: bool = False

    def consume(self) -> WindowBinding:
        if self.used or time.monotonic() - self.issued_at > 30:
            raise ValueError("Capture approval expired or was already used")
        self.used = True
        return self.binding


_vision_checked_at = 0.0


async def vision_preflight() -> dict[str, Any]:
    """Check hosted image support using generated pixels before window consent."""
    global _vision_checked_at
    if time.monotonic() - _vision_checked_at < 300:
        return {"success": True}
    image = Image.new("RGB", (32, 32), (255, 0, 0))
    result = await answer_with_vision("What is the main color? Reply with one word.", _jpeg(image))
    if result.success and "red" in result.content.lower():
        _vision_checked_at = time.monotonic()
        return {"success": True}
    return {"success": False, "error": result.error or "Gemma vision did not identify the test image"}


def _jpeg(image: Image.Image) -> str:
    if max(image.size) > 1280:
        image = image.copy()
        image.thumbnail((1280, 1280))
    output = io.BytesIO()
    image.save(output, format="JPEG", quality=70)
    return base64.b64encode(output.getvalue()).decode("ascii")


async def analyze_screen(prompt: str, *, grant: CaptureGrant | None = None) -> dict[str, Any]:
    """Require a one-use grant before capture or any cloud image request."""
    if grant is None:
        return {"success": False, "error": "Choose a window and approve sharing it for this task first."}
    try:
        binding = grant.consume()
        image = await asyncio.to_thread(capture_window, binding)
        result = await answer_with_vision(prompt, _jpeg(image))
        return {"success": result.success, "answer": result.content, "error": result.error}
    except Exception:
        # COM and capture backends raise their own exception types. They all
        # fail closed; details may contain private window text or file paths.
        return {"success": False, "error": "Selected window could not be safely captured."}


async def analyze_cursor_context(prompt: str) -> dict[str, Any]:
    return {"success": False, "error": "Cursor analysis requires a selected-window capture grant."}


async def find_text_on_screen(text: str) -> dict[str, Any]:
    return {"success": False, "error": "Text search requires a selected-window capture grant."}


async def verify_action(expected_state: str) -> bool:
    # The executor does not hold a blanket capture grant for follow-up images.
    return False
