import json
from unittest.mock import AsyncMock

import pytest
from openai.types.chat import ChatCompletionMessage

from app.modules.ai.client import AIClient
from app.modules.assistant.agent import NO_REPLY, AssistantAgent
from app.modules.assistant.tools import TOOLS, Tool, ToolContext
from tests.fakes import FakeMailer
from tests.unit.conftest import make_user


async def test_unexpected_tool_failure_propagates(
    session: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Programming errors must not be disguised as recoverable model mistakes."""
    user = make_user()
    ai = AsyncMock(spec=AIClient)
    mailer = FakeMailer()
    agent = AssistantAgent(session, ai, mailer)
    context = ToolContext(session, user, ai, mailer)
    original = TOOLS["get_contact"]
    handler = AsyncMock(side_effect=RuntimeError("unexpected storage failure"))
    monkeypatch.setitem(
        TOOLS,
        original.name,
        Tool(original.name, original.description, original.params, handler),
    )
    arguments = json.dumps({"contact_id": str(user.id)})

    with pytest.raises(RuntimeError, match="unexpected storage failure"):
        await agent._run_tool(context, "get_contact", arguments)

    handler.assert_awaited_once()
    session.rollback.assert_not_awaited()


@pytest.mark.parametrize(
    "content",
    [None, "", "  \n", '{"reply": ""}', '{"reply": "  "}', "{}", '```json\n{"reply": ""}\n```'],
)
async def test_a_blank_model_answer_is_replaced_with_a_refusal_notice(
    session: AsyncMock, content: str | None
) -> None:
    """A model that declines can answer with nothing; the user must still see a reply."""
    ai = AsyncMock(spec=AIClient)
    ai.chat.return_value = ChatCompletionMessage(role="assistant", content=content)

    result = await AssistantAgent(session, ai, FakeMailer()).reply(
        [{"role": "user", "content": "do something harmful"}], user=make_user(), context=None
    )

    assert result.reply == NO_REPLY


async def test_the_model_refusal_text_is_shown(session: AsyncMock) -> None:
    ai = AsyncMock(spec=AIClient)
    ai.chat.return_value = ChatCompletionMessage(
        role="assistant", content=None, refusal="I can't help with that."
    )

    result = await AssistantAgent(session, ai, FakeMailer()).reply(
        [{"role": "user", "content": "do something harmful"}], user=make_user(), context=None
    )

    assert result.reply == "I can't help with that."
