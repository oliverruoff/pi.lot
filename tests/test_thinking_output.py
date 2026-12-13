"""Verify thinking is streamed but excluded from completed answers."""
from unittest.mock import AsyncMock

import pytest

from pilot.app import PilotApp
from pilot.config import Config


@pytest.mark.asyncio
async def test_retry_clears_failed_attempt_before_streaming():
    app = PilotApp(Config("test", ".", "", "INFO", "pi", [], "", "."))
    app.replies.current_text = "Error: Upstream idle timeout exceeded"
    app.replies.current_thinking = "Old reasoning"
    app.replies.current_status = ""
    app.replies.update_reply = AsyncMock()
    await app.events._handle_auto_retry_start(
        {"attempt": 1, "maxAttempts": 2, "delayMs": 20000}
    )
    assert app.replies.current_text == ""
    assert app.replies.current_thinking == ""
    assert "retrying 1/2" in app.replies.current_status
    await app.events._handle_message_update(
        {"assistantMessageEvent": {"type": "text_delta", "delta": "Recovered"}}
    )
    assert app.replies.current_text == "Recovered"


@pytest.mark.asyncio
async def test_thinking_is_streamed():
    app = PilotApp(Config("test", ".", "", "INFO", "pi", [], "", "."))
    app.replies.current_text = ""
    app.replies.current_thinking = ""
    app.replies.current_status = "Thinking…"
    app.replies.update_reply = AsyncMock()

    await app.events._handle_message_update(
        {"assistantMessageEvent": {"type": "thinking_delta", "delta": "Internal reasoning"}}
    )
    assert "Internal reasoning" in app.replies._compose_display()


def test_leading_think_block_is_removed_from_completed_answer():
    app = PilotApp(Config("test", ".", "", "INFO", "pi", [], "", "."))
    app.replies.current_text = ""
    app.replies.current_thinking = ""
    app.replies.current_status = ""

    app.events._capture_message(
        {
            "role": "assistant",
            "content": [
                {
                    "type": "text",
                    "text": "<think>Internal reasoning</think>Final answer",
                }
            ],
        }
    )

    assert app.replies.current_text == "Final answer"


@pytest.mark.asyncio
async def test_think_tags_are_hidden_during_streaming():
    app = PilotApp(Config("test", ".", "", "INFO", "pi", [], "", "."))
    app.replies.current_text = ""
    app.replies.current_thinking = ""
    app.replies.current_status = ""
    app.replies.update_reply = AsyncMock()

    # Simulate the model streaming a <think>…</think> block followed by the
    # real answer as text_delta events.
    for delta in ["<think>Internal reasoning</think>", "Hello ", "world"]:
        await app.events._handle_message_update(
            {"assistantMessageEvent": {"type": "text_delta", "delta": delta}}
        )

    display = app.replies._compose_display()
    assert "<think>" not in display
    assert "</think>" not in display
    assert "Hello world" in display
